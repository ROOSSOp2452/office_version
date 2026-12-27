from hashlib import sha256
from io import BytesIO, StringIO
from unittest.mock import patch
from botocore.stub import Stubber
from botocore.response import StreamingBody

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, SimpleTestCase, override_settings, Client
from django.urls import reverse

from . import graph, object_store, repositories
from .models import Account, Collaborator, GraphObject, RepositoryGraph, Version, MergeRequest
from .tests import document, PASSWORD


STORES = {"b2": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
          "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
          "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


@override_settings(OBJECT_STORAGE_PRIMARY=True, GRAPH_STORAGE_ALIAS="b2", STORAGES=STORES,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ObjectStorageTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user("john_doe", "john@example.org", PASSWORD, mobile="+919000000001")
        self.other = Account.objects.create_user("jane_smith", "jane@example.org", PASSWORD, mobile="+919000000002")
        self.repo = repositories.save_repository(self.owner, dict(name="Shared", description="", public=False))
        self.client.force_login(self.owner)
        self.url = reverse("branch_files", args=[self.repo.pk])

    def upload(self, data, branch="main", base=None, path="Report.docx"):
        if base is None:
            base = self.client.get(self.url, {"branch": branch}).json()["head"] or ""
        return self.client.post(self.url, {"branch": branch, "base": base, "path": path,
                                         "document": SimpleUploadedFile(path.rsplit("/", 1)[-1], data)})

    def test_central_storage_metadata_dedup_and_access_isolation(self):
        content = document("Shared content")
        self.assertEqual(self.upload(content).status_code, 201)
        version = Version.objects.get()
        self.assertEqual(bytes(version.data), b"")
        self.assertEqual(version.content, content)
        blob = GraphObject.objects.get()
        self.assertEqual(bytes(blob.data), b"")
        self.assertTrue(blob.storage_name.startswith(f"users/{self.owner.pk}/repositories/"))
        rows = self.client.get(self.url).json()["files"]
        self.assertEqual(rows[0]["checksum"], sha256(content).hexdigest())
        self.assertEqual(rows[0]["uploaded_by"], self.owner.pk)
        self.assertNotIn("storage_name", rows[0])
        self.assertEqual(self.upload(content, path="Copy.docx").status_code, 201)
        self.assertEqual(GraphObject.objects.count(), 1)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"path": "Report.docx", "download": "1"}).status_code, 404)
        Collaborator.objects.create(repository=self.repo, account=self.other, role="read")
        download = self.client.get(self.url, {"path": "Report.docx", "download": "1"})
        self.assertEqual(b"".join(download.streaming_content), content)
        self.assertEqual(self.upload(document("Unauthorized"), base="").status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_branches_conflict_merge_and_deleted_history(self):
        first, second, third = document("Initial"), document("Feature"), document("Main")
        self.assertEqual(self.upload(first).status_code, 201)
        initial = self.client.get(self.url).json()["head"]
        self.assertEqual(self.client.post(self.url, dict(action="create_branch", branch="feature_1", base="")).status_code, 201)
        self.assertEqual(GraphObject.objects.count(), 1)
        self.assertEqual(self.upload(second, "feature_1").status_code, 201)
        self.assertEqual(Version.objects.get().content, first)
        self.assertEqual(self.upload(third).status_code, 201)
        self.assertEqual(self.upload(first, base=initial).status_code, 409)
        review_url = reverse("branch_review", args=[self.repo.pk])
        self.client.post(review_url, dict(action="open", source="feature_1", target="main"))
        review = MergeRequest.objects.get()
        state = RepositoryGraph.objects.get(repository=self.repo)
        from .reviews import merge_plan
        _, conflicts, _ = merge_plan(self.repo, state, review)
        self.assertEqual(len(conflicts), 1)
        self.client.post(review_url, dict(action="merge", review=review.pk, choice0="incoming"))
        review.refresh_from_db()
        self.assertEqual(review.status, "Merged")
        self.assertEqual(Version.objects.latest("pk").content, second)
        current = self.client.get(self.url).json()
        state.refresh_from_db()
        self.assertEqual(len(state.nodes[current["head"]]["parents"]), 2)
        self.assertEqual(self.client.post(self.url, dict(action="delete", branch="main", base=current["head"], path="Report.docx")).status_code, 201)
        self.assertEqual(self.client.get(self.url).json()["files"], [])
        self.assertEqual(GraphObject.objects.count(), 3)
        self.assertEqual(Version.objects.earliest("pk").content, first)

    def test_delete_versus_edit_merge_review_renders_rows_without_losing_bytes(self):
        from django.utils import timezone
        from folio.graph_format import identity, node
        from .models import RepositoryGraph

        original, edited = document("Original review text"), document("Edited review text")
        self.assertEqual(self.upload(original).status_code, 201)
        main_head = self.client.get(self.url).json()["head"]
        self.assertEqual(self.client.post(self.url, {
            "branch": "feature_delete", "action": "create_branch", "source": "main", "base": ""
        }).status_code, 201)

        deletion = node("Delete document", "", timezone.now().isoformat(), [main_head], {})
        deletion_key = identity(deletion)
        state = RepositoryGraph.objects.get(repository=self.repo)
        graph.push(self.owner, self.repo, state, {
            "branch": "feature_delete", "base": main_head, "head": deletion_key,
            "nodes": {deletion_key: deletion}, "objects": {},
        })
        self.assertEqual(self.upload(edited, base=main_head).status_code, 201)

        review_url = reverse("branch_review", args=[self.repo.pk])
        self.assertEqual(self.client.post(review_url, {
            "action": "open", "source": "feature_delete", "target": "main"
        }).status_code, 302)
        review = MergeRequest.objects.get(repository=self.repo)
        response = self.client.get(review_url, {"review": review.pk})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["comparisons"])
        rows = response.context["comparisons"][0]["rows"]
        self.assertTrue(any(before and not after and "Edited review text" in before
                            for _, _, before, after in rows), rows)
        self.assertContains(response, "Edited review text")
        self.assertEqual(object_store.read(GraphObject.objects.get(digest=sha256(original).hexdigest())), original)
        self.assertEqual(object_store.read(GraphObject.objects.get(digest=sha256(edited).hexdigest())), edited)

    def test_failed_storage_does_not_publish_commit(self):
        from .b2_storage import StorageUnavailable
        with patch.object(storages["b2"], "save", side_effect=StorageUnavailable()):
            response = self.upload(document("Will retry"))
        self.assertEqual(response.status_code, 503)
        self.assertFalse(Version.objects.exists())
        self.assertFalse(GraphObject.objects.exists())
        self.assertIsNone(self.client.get(self.url).json()["head"])

    def test_queued_delete_does_not_remove_reused_referenced_object(self):
        from .models import PendingObjectDeletion

        backend = storages["b2"]
        data = document("Still referenced")
        digest = sha256(data).hexdigest()
        name = backend.save(object_store.repository_prefix(self.repo) + "/objects/" + digest, ContentFile(data))
        GraphObject.objects.create(repository=self.repo, digest=digest, data=b"", size=len(data),
                                   storage_alias="b2", storage_name=name)
        task = PendingObjectDeletion.objects.create(storage_alias="b2", storage_name=name)
        object_store.delete_pending(task.pk)
        self.assertTrue(backend.exists(name))
        self.assertFalse(PendingObjectDeletion.objects.filter(pk=task.pk).exists())

    def test_orphan_reconciliation_is_dry_run_and_rechecks_references(self):
        from datetime import timedelta
        from django.core.management import call_command
        from django.utils import timezone
        from types import SimpleNamespace

        backend = storages["b2"]
        data = document("Orphan candidate")
        digest = sha256(data).hexdigest()
        name = object_store.repository_prefix(self.repo) + "/objects/" + digest
        backend.save(name, ContentFile(data))
        old = timezone.now() - timedelta(hours=49)
        inventory = SimpleNamespace(versions=lambda prefix: [(name, name, old)] if name.startswith(prefix) else [],
                                    delete=backend.delete)
        with patch("user.management.commands.cleanup_object_storage.storages", {"b2": inventory}):
            output = StringIO()
            call_command("cleanup_object_storage", orphans=True, min_age_hours=48, stdout=output)
            self.assertIn("Unreferenced old object versions: 1", output.getvalue())
            self.assertTrue(backend.exists(name))
            GraphObject.objects.create(repository=self.repo, digest=digest, data=b"", size=len(data),
                                       storage_alias="b2", storage_name=name)
            call_command("cleanup_object_storage", orphans=True, apply=True,
                         min_age_hours=48, stdout=StringIO())
            self.assertTrue(backend.exists(name))

    def test_database_failure_after_storage_write_is_reconcilable(self):
        from datetime import timedelta
        from django.core.management import call_command
        from django.utils import timezone
        from types import SimpleNamespace

        backend = storages["b2"]
        data = document("Persist failure")
        digest = sha256(data).hexdigest()
        name = object_store.repository_prefix(self.repo) + "/objects/" + digest
        with patch.object(GraphObject.objects, "create", side_effect=RuntimeError("database unavailable")):
            with self.assertRaisesMessage(RuntimeError, "database unavailable"):
                object_store.persist(self.repo, digest, data)
        self.assertTrue(backend.exists(name))
        old = timezone.now() - timedelta(hours=49)
        inventory = SimpleNamespace(versions=lambda prefix: [(name, name, old)] if name.startswith(prefix) else [],
                                    delete=backend.delete)
        with patch("user.management.commands.cleanup_object_storage.storages", {"b2": inventory}):
            output = StringIO()
            call_command("cleanup_object_storage", orphans=True, min_age_hours=48, stdout=output)
            self.assertIn("Unreferenced old object versions: 1", output.getvalue())
            self.assertTrue(backend.exists(name))
            call_command("cleanup_object_storage", orphans=True, apply=True,
                         min_age_hours=48, stdout=StringIO())
            self.assertFalse(backend.exists(name))

    def test_migration_and_username_change_preserve_content(self):
        content = document("Existing")
        with override_settings(OBJECT_STORAGE_PRIMARY=False, GRAPH_STORAGE_ALIAS=""):
            version = repositories.commit(self.owner, self.repo.pk, "Old.docx", content, "Old")
        call_command("migrate_object_storage", apply=True, stdout=StringIO())
        version.refresh_from_db()
        self.assertEqual(bytes(version.data), b"")
        self.assertEqual(version.content, content)
        name = version.blob.storage_name
        call_command("migrate_object_storage", apply=True, stdout=StringIO())
        self.assertEqual(GraphObject.objects.get().storage_name, name)
        with self.captureOnCommitCallbacks(execute=True):
            self.owner.username = "renamed"
            self.owner.save()
        version.refresh_from_db()
        self.assertTrue(version.blob.storage_name.startswith(f"users/{self.owner.pk}/"))
        self.assertEqual(version.content, content)
        self.assertTrue(storages["b2"].exists(name))
        self.assertEqual(version.blob.storage_name, name)

    def test_images_and_repository_deletion_cleanup(self):
        from PIL import Image
        image = BytesIO()
        Image.new("RGB", (10, 10)).save(image, format="PNG")
        self.client.post(reverse("settings"), dict(action="picture", picture=SimpleUploadedFile("photo.png", image.getvalue())))
        self.owner.refresh_from_db()
        self.assertEqual(bytes(self.owner.picture), b"")
        self.assertTrue(self.owner.picture_storage)
        self.assertEqual(self.client.get(reverse("picture")).status_code, 200)
        self.upload(document("Delete"))
        name = GraphObject.objects.get().storage_name
        with self.captureOnCommitCallbacks(execute=True):
            repositories.delete_repository(self.repo)
        self.assertFalse(storages["b2"].exists(name))
        self.assertTrue(self.owner.picture_storage)

    def test_session_writes_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(self.url, dict(action="create_branch", branch="feature", base="")).status_code, 403)

    def test_excel_review_stores_only_reference_and_expires(self):
        from datetime import timedelta
        from django.utils import timezone
        from openpyxl import Workbook
        from .models import PendingUpload
        stream = BytesIO()
        workbook = Workbook()
        workbook.active["A1"] = "Review me"
        workbook.save(stream)
        response = self.client.post(reverse("upload", args=[self.repo.pk]),
                                    {"document": SimpleUploadedFile("Review.xlsx", stream.getvalue())})
        self.assertEqual(response.status_code, 200)
        draft = self.client.session["excel_draft"]
        self.assertNotIn("data", draft)
        upload = PendingUpload.objects.get(pk=draft["upload_id"])
        self.assertEqual(object_store.read_draft(upload.pk, self.repo, self.owner), stream.getvalue())
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            object_store.read_draft(upload.pk, self.repo, self.other)
        name = upload.descriptor["storage_name"]
        PendingUpload.objects.filter(pk=upload.pk).update(expires=timezone.now() - timedelta(seconds=1))
        call_command("cleanup_object_storage", stdout=StringIO())
        self.assertTrue(PendingUpload.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            call_command("cleanup_object_storage", apply=True, stdout=StringIO())
        self.assertFalse(PendingUpload.objects.exists())
        self.assertFalse(storages["b2"].exists(name))

    def test_transfer_rehomes_content_without_sharing_storage_keys(self):
        from types import SimpleNamespace
        from .collaboration import accept_transfer
        content = document("Transfer")
        self.upload(content)
        old_name = GraphObject.objects.get().storage_name
        transfer = SimpleNamespace(repository=self.repo, source_owner_id=self.owner.pk, source_organization_id=None,
                                   invited_by=self.owner, destination_organization=None, destination_account_id=self.other.pk)
        from django.db import transaction
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            accept_transfer(self.other, transfer)
        self.repo.refresh_from_db()
        self.assertEqual(self.repo.owner_id, self.other.pk)
        blob = GraphObject.objects.get()
        self.assertTrue(blob.storage_name.startswith(f"users/{self.other.pk}/"))
        self.assertEqual(object_store.read(blob), content)
        self.assertFalse(storages["b2"].exists(old_name))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_integrity_failure_rolls_back_publication(self):
        backend = storages["b2"]
        with patch.object(backend, "open", return_value=ContentFile(b"corrupt")):
            response = self.upload(document("Verify upload"))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Version.objects.exists())
        self.assertFalse(GraphObject.objects.exists())

    def test_quota_rejected_before_external_write(self):
        backend = storages["b2"]
        with override_settings(REPOSITORY_BYTES=1), patch.object(backend, "save", wraps=backend.save) as save:
            self.assertEqual(self.upload(document("Over quota")).status_code, 400)
            save.assert_not_called()

    def test_permanent_history_delete_preserves_other_file_metadata(self):
        self.upload(document("Remove this"), path="Remove.docx")
        removed = Version.objects.get()
        old_name = removed.blob.storage_name
        remaining = document("Keep this")
        self.upload(remaining, path="Keep.docx")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("version_action", args=[self.repo.pk, removed.pk, "delete"]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(storages["b2"].exists(old_name))
        self.assertEqual(Version.objects.get().content, remaining)
        metadata = self.client.get(self.url).json()["files"]
        self.assertEqual(len(metadata), 1)
        self.assertEqual(metadata[0]["uploaded_by"], self.owner.pk)


class B2AdapterTests(SimpleTestCase):
    def test_private_versioned_write_read_delete_and_no_public_url(self):
        from .b2_storage import B2Storage
        backend = B2Storage("private-bucket", "https://s3.us-west-004.backblazeb2.com", "test-id", "test-secret")
        key = "users/john/1/objects/unique/document"
        from unittest.mock import Mock
        client = Mock()
        client.put_object.return_value = {"VersionId": "version/1"}
        client.get_object.return_value = {"Body": BytesIO(b"hello")}
        with patch.object(type(backend), "private_bucket", new_callable=__import__("unittest.mock", fromlist=["PropertyMock"]).PropertyMock, return_value=True), patch.object(type(backend), "client", new_callable=__import__("unittest.mock", fromlist=["PropertyMock"]).PropertyMock, return_value=client):
            name = backend.save(key, ContentFile(b"hello"))
            with backend.open(name, "rb") as stream:
                self.assertEqual(stream.read(), b"hello")
            backend.delete(name)
            with self.assertRaises(NotImplementedError):
                backend.url(name)
        client.put_object.assert_called_once_with(Bucket="private-bucket", Key=key, Body=b"hello",
                                                  ContentType="application/octet-stream", ServerSideEncryption="AES256")
        client.get_object.assert_called_once_with(Bucket="private-bucket", Key=key, VersionId="version/1")
        client.delete_object.assert_called_once_with(Bucket="private-bucket", Key=key, VersionId="version/1")

    def test_public_bucket_is_rejected(self):
        from django.core.exceptions import ImproperlyConfigured
        from .b2_storage import B2Storage
        backend = B2Storage("bucket", "https://s3.us-west-004.backblazeb2.com", "test-id", "test-secret")
        response = __import__("unittest.mock", fromlist=["Mock"]).Mock()
        response.status_code = 200
        response.json.return_value = {"accountId": "account", "authorizationToken": "token",
            "apiInfo": {"storageApi": {"apiUrl": "https://api001.backblazeb2.com", "allowed": {
                "capabilities": ["deleteFiles"], "buckets": [{"name": "bucket", "bucketId": "id", "bucketType": "allPublic"}]}}}}
        with patch("requests.get", return_value=response):
            with self.assertRaises(ImproperlyConfigured):
                backend.private_bucket


from . import test_sync


@override_settings(OBJECT_STORAGE_PRIMARY=True, GRAPH_STORAGE_ALIAS="b2", STORAGES=STORES)
class PrimaryStorageConcurrencyTests(test_sync.ConcurrentQuotaTests):
    """Exercise the existing concurrent quota contract with external object references."""

    def test_different_users_upload_identical_bytes_to_separate_keys(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.conf import settings
        from django.db import connections
        if not settings.DATABASES["default"].get("TEST", {}).get("NAME"):
            self.skipTest("Requires file-backed SQLite: set FOLIO_TEST_DATABASE.")
        first = Account.objects.create_user("first", "first@example.org", PASSWORD, mobile="+919000000003")
        second = Account.objects.create_user("second", "second@example.org", PASSWORD, mobile="+919000000004")
        repos = [repositories.save_repository(owner, dict(name="Concurrent", description="", public=False)) for owner in (first, second)]
        ready = Barrier(2)
        content = document("Same bytes, separate users")

        def upload(pair):
            owner, repo = pair
            try:
                ready.wait(timeout=10)
                return repositories.commit(owner, repo.pk, "File.docx", content, "Concurrent upload").pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(len(list(pool.map(upload, zip((first, second), repos)))), 2)
        blobs = list(GraphObject.objects.order_by("pk"))
        self.assertEqual(len(blobs), 2)
        self.assertNotEqual(blobs[0].storage_name, blobs[1].storage_name)
        self.assertEqual([object_store.read(blob) for blob in blobs], [content, content])
