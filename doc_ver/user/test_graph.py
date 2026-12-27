import base64
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, parse_qs

from django.test import TestCase, override_settings
from django.urls import reverse
from folio import branches, graph_sync, service, storage
from folio.graph_format import MAX_GRAPH_REQUEST_BYTES
from folio.remote import Remote
from .models import Account
from .repositories import save_repository
from .tests import document, PASSWORD


class GraphIntegration(TestCase):
    def test_graph_request_size_includes_base64_and_json_overhead(self):
        first = b"a" * (10 * 1024**2)
        second = b"b" * (10 * 1024**2)
        payload = {"branch": "main", "objects": {
            sha256(first).hexdigest(): base64.b64encode(first).decode(),
            sha256(second).hexdigest(): base64.b64encode(second).decode(),
        }, "nodes": {}}
        request = graph_sync.encode_graph_request(payload)
        self.assertGreater(len(request), 12 * 1024**2)
        self.assertLessEqual(len(request), MAX_GRAPH_REQUEST_BYTES)
        with self.assertRaisesRegex(ValueError, "34 MiB"):
            graph_sync.encode_graph_request({"padding": "x" * MAX_GRAPH_REQUEST_BYTES})

    def test_nginx_graph_body_limit_is_scoped_and_bounded(self):
        config = (Path(__file__).resolve().parents[2] / "deploy" / "nginx-https.conf").read_text()
        self.assertRegex(config, r"client_max_body_size\s+12m;")
        start = config.index("location ~ ^/api/repositories/[0-9]+/graph/")
        end = config.index("\n    }", start)
        route = config[start:end]
        self.assertRegex(route, r"client_max_body_size\s+35m;")
        self.assertIn("@docver_graph_too_large", route)

    def test_registration_preserves_only_safe_desktop_destination(self):
        from urllib.parse import urlencode
        target = '/desktop/authorize/?challenge=' + 'a' * 43 + '&state=' + 'b' * 40 + '&port=34567'
        values = dict(username='newwriter', email='newwriter@example.org', mobile='+919999999993',
                      password1=PASSWORD, password2=PASSWORD)
        result = self.client.post('/register/?' + urlencode({'next': target}), values)
        self.assertEqual(result.url, '/login/?' + urlencode({'next': target}))
        values.update(username='otherwriter', email='otherwriter@example.org', mobile='+919999999994')
        result = self.client.post('/register/?next=https://untrusted.example/', values)
        self.assertEqual(result.url, '/login/')

    def test_commit_author_round_trip_and_validation(self):
        from django.utils import timezone
        from folio.graph_format import identity, node
        value = node('Authored commit', '', timezone.now().isoformat(), [], {}, 'Writer', 'writer@example.org')
        key = identity(value)
        payload = dict(branch='authors', base=None, head=key, nodes={key: value}, objects={})
        response = self.client.post(self.url, payload, content_type='application/json', headers=self.headers)
        self.assertEqual(response.status_code, 200)
        graph = self.client.get(self.url, headers=self.headers).json()
        self.assertEqual(graph['nodes'][key]['author'], value['author'])
        from .graph import validate_node
        value['author'] = {'name': 123, 'email': ''}
        with self.assertRaises(ValueError):
            validate_node(identity(value), value, {}, {})

    def setUp(self):
        self.account = Account.objects.create_user(
            "writer", "writer@example.org", PASSWORD, mobile="+919888888888"
        )
        self.repo = save_repository(self.account, dict(name="Budget", public=False, description=""))
        self.client.force_login(self.account)
        verifier = "a" * 48
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        auth = self.client.post(
            "/desktop/authorize/?challenge=" + challenge + "&state=" + "b" * 40 + "&port=34567"
        )
        code = parse_qs(urlsplit(auth.url).query)["code"][0]
        fields = dict(grant_type="authorization_code", code=code, verifier=verifier)
        self.credentials = self.client.post("/api/desktop/token/", fields).json()
        self.assertEqual(self.client.post("/api/desktop/token/", fields).status_code, 401)
        self.headers = {"authorization": "Bearer " + self.credentials["access_token"]}
        self.url = reverse("graph", args=[self.repo.pk])

    def test_branch_history_counts_toward_owner_capacity_and_profile(self):
        from django.core.exceptions import ValidationError
        from django.utils import timezone
        from folio.graph_format import identity, node
        from .repositories import commit
        from .copies import copy_repository

        data = document("Branch draft")
        digest = sha256(data).hexdigest()
        change = node("Draft", "", timezone.now().isoformat(), [], {"Draft.docx": digest})
        key = identity(change)
        payload = dict(branch="draft", base=None, head=key, nodes={key: change},
                       objects={digest: base64.b64encode(data).decode()})
        with override_settings(ACCOUNT_BYTES=len(data)-1):
            response = self.client.post(self.url, payload, content_type="application/json", headers=self.headers)
            self.assertEqual(response.status_code, 400)
            self.assertIn("Account storage limit", response.json()["error"])
        with override_settings(ACCOUNT_BYTES=len(data)):
            self.assertEqual(self.client.post(self.url, payload, content_type="application/json", headers=self.headers).status_code, 200)
            self.assertEqual(self.client.get("/profile/").context["storage"]["percent"], 100)
            self.assertEqual(self.client.get("/dashboard/").context["versions"], 1)
            self.assertContains(self.client.get(reverse("storage", args=[self.repo.pk])), "draft.docx")
            with self.assertRaisesMessage(ValidationError, "storage limits"):
                copy_repository(self.account, self.repo.pk, "Copy")
            other = save_repository(self.account, dict(name="Other", public=False, description=""))
            with self.assertRaisesMessage(ValidationError, "Account storage limit"):
                commit(self.account, other.pk, "Draft.docx", data, "Another copy")
            commit(self.account, self.repo.pk, "draft.docx", data, "Promote draft")
            self.assertEqual(self.client.get("/dashboard/").context["storage"]["used"], len(data))
        copied = copy_repository(self.account, self.repo.pk, "Copy")
        self.assertEqual(copied.repositorygraph.refs["draft"], key)
        self.assertEqual(copied.graphobject_set.get(digest=digest).size, len(data))

    def test_archived_file_cleanup_retries_after_storage_failure(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import FileSystemStorage
        from django.core.management import call_command
        from unittest.mock import patch
        from .models import GraphObject, PendingObjectDeletion

        with TemporaryDirectory() as root:
            backend = FileSystemStorage(location=root)
            stored = backend.save("objects/draft", ContentFile(b"draft"))
            obj = GraphObject.objects.create(repository=self.repo, digest=sha256(b"draft").hexdigest(),
                                             size=5, data=b"", storage_alias="archive", storage_name=stored)
            with patch("user.object_store.storages", {"archive": backend}):
                with patch.object(backend, "delete", side_effect=OSError("Storage offline")), self.assertLogs("user.object_store", "ERROR"):
                    with self.captureOnCommitCallbacks(execute=True):
                        obj.delete()
                self.assertTrue(PendingObjectDeletion.objects.exists())
                call_command("purge_expired_accounts")
                self.assertFalse(backend.exists(stored))
                self.assertFalse(PendingObjectDeletion.objects.exists())

    def test_refresh_revoke(self):
        fields = dict(grant_type="refresh_token", refresh_token=self.credentials["refresh_token"])
        rotated = self.client.post("/api/desktop/token/", fields).json()
        self.assertEqual(self.client.get(self.url, headers=self.headers).status_code, 401)
        self.assertEqual(self.client.post("/api/desktop/token/", fields).status_code, 401)
        self.assertTrue(
            self.client.post(
                "/api/desktop/token/", dict(grant_type="revoke", refresh_token=rotated["refresh_token"])
            ).json()["revoked"]
        )

    def test_desktop_receives_callback_with_idle_browser_connection(self):
        from http.client import HTTPConnection
        from socket import create_connection
        from unittest.mock import patch
        from folio import session

        def browser(url):
            consent = urlsplit(url)
            response = self.client.post(consent.path + "?" + consent.query)
            callback = urlsplit(response.url)
            with create_connection((callback.hostname, callback.port), timeout=3):
                connection = HTTPConnection(callback.hostname, callback.port, timeout=3)
                try:
                    connection.request("GET", callback.path + "?" + callback.query)
                    page = connection.getresponse()
                    self.assertEqual(page.status, 200)
                    self.assertIn(b'href="docver://open"', page.read())
                finally:
                    connection.close()
            return True

        def exchange(server, fields):
            return self.client.post("/api/desktop/token/", fields).json()

        with patch.object(session.webbrowser, "open", browser), patch.object(session, "exchange", exchange):
            self.assertEqual(session.login("http://localhost")["username"], self.account.username)

    def test_local_push_clone_fetch_and_pull(self):
        from unittest.mock import patch

        api = Remote(
            "http://localhost" + reverse("sync", args=[self.repo.pk]), self.credentials["access_token"]
        )

        def transfer(suffix="", data=None, mime=None):
            url = reverse("sync", args=[self.repo.pk]) + suffix
            response = (
                self.client.post(url, data, content_type=mime, headers=self.headers)
                if data is not None
                else self.client.get(url, headers=self.headers)
            )
            self.assertEqual(response.status_code, 200, response.content[:500])
            return response.content

        api.request = transfer
        with TemporaryDirectory() as temp, override_settings(DATA=Path(temp) / "store"):
            root = Path(temp) / "local"
            root.mkdir()
            path = root / "Report.docx"
            path.write_bytes(document("First"))
            local = service.initialize(root)
            graph_sync.synchronize(local, api, "Push")
            page = self.client.get(reverse("repository", args=[self.repo.pk]))
            self.assertContains(page, "Report.docx")
            self.assertEqual(page.context["document_count"], 1)
            self.assertGreater(page.context["version_count"], 0)
            from .models import GraphObject, Version
            self.assertTrue(GraphObject.objects.filter(repository=self.repo).exists())
            self.assertEqual(bytes(Version.objects.get(file__repository=self.repo).data), path.read_bytes())
            branches.create(local, "edit")
            branches.checkout(local, "edit")
            path.write_bytes(document("Second"))
            service.record(local, "Edit report", description="Board review")
            graph_sync.synchronize(local, api, "Push")
            branches.checkout(local, "main")
            self.assertEqual(service.scan(local), [])
            left, right, result, conflicts = branches.plan(local, "edit")
            self.assertEqual(conflicts, {})
            branches.merge(local, "edit", (left.pk, right.pk), {})
            graph_sync.synchronize(local, api, "Push")
            dest = Path(temp) / "clone"
            dest.mkdir()
            api.canonical_url = 'http://localhost/writer/Budget.docver'
            api.identity = {'origin': 'http://localhost', 'repository': self.repo.pk, 'identity': str(self.repo.clone_identity)}
            api.default_branch = 'main'
            with patch("folio.cloning.resolve", return_value=api):
                clone = graph_sync.clone(dest, api.url)
            self.assertEqual((dest / path.name).read_bytes(), path.read_bytes())
            self.assertEqual(clone.branch_set.count(), 2)
            self.assertEqual(bytes(Version.objects.filter(file__repository=self.repo).latest("pk").data), path.read_bytes())
            self.assertEqual(len(branches.history(service.current_branch(clone).head)),
                             len(branches.history(service.current_branch(local).head)))
            path.write_bytes(document("Third"))
            service.record(local, "Third edit")
            graph_sync.synchronize(local, api, "Push")
            self.assertIn("1 behind", graph_sync.synchronize(clone, api, "Fetch"))
            self.assertNotEqual((dest / path.name).read_bytes(), path.read_bytes())
            graph_sync.synchronize(clone, api, "Pull")
            self.assertEqual((dest / path.name).read_bytes(), path.read_bytes())

    def test_office_documents_keep_exact_bytes_through_graph_upload_and_download(self):
        from io import BytesIO
        from openpyxl import Workbook
        from pptx import Presentation
        from folio.graph_format import identity, node
        from django.utils import timezone
        from .models import GraphObject

        word = document("Word payload")
        book = Workbook()
        book.active["A1"] = "Excel payload"
        excel = BytesIO()
        book.save(excel)
        book.close()
        deck = Presentation()
        deck.slides.add_slide(deck.slide_layouts[6])
        pptx = BytesIO()
        deck.save(pptx)
        payloads = {"Office/Notes.docx": word, "Office/Budget.xlsx": excel.getvalue(),
                    "Office/Slides.pptx": pptx.getvalue()}
        files = {name: sha256(data).hexdigest() for name, data in payloads.items()}
        value = node("Upload office documents", "", timezone.now().isoformat(), [], files)
        key = identity(value)
        body = {"branch": "main", "base": None, "head": key, "nodes": {key: value},
                "objects": {files[name]: base64.b64encode(data).decode() for name, data in payloads.items()}}

        response = self.client.post(self.url, body, content_type="application/json", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json())
        graph = self.client.get(self.url, headers=self.headers).json()
        self.assertEqual(graph["nodes"][key]["files"], files)
        for name, original in payloads.items():
            digest = files[name]
            stored = GraphObject.objects.get(repository=self.repo, digest=digest)
            from user import object_store
            self.assertEqual(object_store.read(stored), original)
            downloaded = self.client.get(self.url + "?object=" + digest, headers=self.headers)
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(downloaded.content, original)

    def test_conflicting_word_review_merges_selected_paragraphs(self):
        from io import BytesIO
        from docx import Document
        from folio.graph_format import identity, node
        from django.utils import timezone
        from .repositories import commit
        from .models import MergeRequest, Version

        base = document("Original")

        def edit(data, first, second):
            doc = Document(BytesIO(data))
            doc.paragraphs[0].text = first
            if len(doc.paragraphs) == 1:
                doc.add_paragraph(second)
            else:
                doc.paragraphs[1].text = second
            out = BytesIO()
            doc.save(out)
            return out.getvalue()

        base = edit(base, "One", "Two")
        commit(self.account, self.repo.pk, "Review.docx", base, "Baseline")
        initial = self.client.get(self.url, headers=self.headers).json()["refs"]["main"]
        left, right = edit(base, "A1", "A2"), edit(base, "B1", "B2")

        def push(branch, base_ref, data):
            h = sha256(data).hexdigest()
            value = node("Edit " + branch, "", timezone.now().isoformat(), [initial], {"Review.docx": h})
            k = identity(value)
            payload = dict(
                branch=branch,
                base=base_ref,
                head=k,
                nodes={k: value},
                objects={h: base64.b64encode(data).decode()},
            )
            return self.client.post(
                self.url, json.dumps(payload), content_type="application/json", headers=self.headers
            )

        self.assertEqual(push("edit", None, right).status_code, 200)
        self.assertEqual(push("main", initial, left).status_code, 200)
        self.assertEqual(push("main", initial, right).status_code, 409)
        review_url = reverse("branch_review", args=[self.repo.pk])
        self.client.post(review_url, dict(action="open", source="edit", target="main"))
        review = MergeRequest.objects.get(repository=self.repo)
        response = self.client.get(review_url, {"review": review.pk})
        elements = response.context["conflicts"][0]["elements"]
        self.assertEqual(len(elements), 2)
        picks = {
            f"element0-{e['part']}-{e['index']}": side
            for e, side in zip(elements, ("incoming", "current"))
        }
        self.client.post(review_url, dict(action="merge", review=review.pk, choice0="elements", **picks))
        review.refresh_from_db()
        self.assertEqual(review.status, "Merged")
        actual = Document(BytesIO(bytes(Version.objects.last().data)))
        self.assertEqual([p.text for p in actual.paragraphs], ["B1", "A2"])

    def test_publication_retry_and_private_access(self):
        args = dict(
            name="Published",
            description="From desktop",
            publish_key="1b76f64a-6065-4de1-abca-0eb7e981df61",
        )
        url = "/api/desktop/repositories/"
        first = self.client.post(url, args, headers=self.headers)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(self.client.post(url, args, headers=self.headers).json(), first.json())
        self.assertEqual(self.client.post(url, args).status_code, 401)

    def test_permanent_version_delete_releases_graph_object(self):
        from .repositories import commit
        from .models import GraphObject

        version = commit(self.account, self.repo.pk, "Delete.docx", document("Sensitive"), "First")
        self.client.get(self.url, headers=self.headers)
        self.client.post(reverse("version_action", args=[self.repo.pk, version.pk, "delete"]))
        self.assertFalse(
            GraphObject.objects.filter(repository=self.repo, digest=version.content_hash).exists()
        )
        self.assertEqual(
            self.client.get(
                self.url, {"object": version.content_hash}, headers=self.headers
            ).status_code,
            404,
        )
