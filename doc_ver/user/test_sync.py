import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import skipIf
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import LiveServerTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from folio.remote import Remote, STATE, synchronize
from .models import Account, Version
from .repositories import commit, save_repository
from .tests import PASSWORD, document


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DesktopSyncTests(LiveServerTestCase):
    def test_clone_push_pull_conflict_and_metadata(self):
        account = Account.objects.create_user("owner", "owner@example.org", PASSWORD, mobile="+919888888888")
        repo = save_repository(account, {"name":"Annual", "public":False, "description":""})
        original = document("Original")
        commit(account, repo.pk, "Annual/Report.docx", original, "Initial")
        self.client.force_login(account)
        token = self.client.post(reverse("clone", args=[repo.pk])).context["token"]
        api = Remote(self.live_server_url + reverse("sync", args=[repo.pk]), token)
        with TemporaryDirectory() as temp:
            root = Path(temp)
            synchronize(root, api, "Clone")
            path = root / "Annual" / "Report.docx"
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(account.repositories.count(), 1)
            edited = document("Locally edited")
            path.write_bytes(edited)
            self.assertIn("locally modified", synchronize(root, api, "Status"))
            synchronize(root, api, "Push")
            self.assertEqual(bytes(Version.objects.last().data), edited)
            self.assertEqual(len(json.loads((root/STATE).read_text())["versions"]), 2)
            newer = document("Remote revision")
            commit(account, repo.pk, "Annual/Report.docx", newer, "Remote")
            synchronize(root, api, "Pull")
            self.assertEqual(path.read_bytes(), newer)
            path.write_bytes(edited)
            commit(account, repo.pk, "Annual/Report.docx", original, "Remote again")
            self.assertIn("conflict", synchronize(root, api, "Pull"))
            self.assertEqual(path.read_bytes(), edited)
            path.write_bytes(original)
            synchronize(root, api, "Pull")
            path.unlink()
            synchronize(root, api, "Push")
            self.assertEqual(Version.objects.count(), 4)
            self.assertEqual(repo.trackedfile_set.get().status, "Deleted")


class ConcurrentQuotaTests(TransactionTestCase):
    @skipIf(not settings.DATABASES["default"].get("TEST", {}).get("NAME") or
            str(settings.DATABASES["default"]["NAME"]).startswith("file:memory"),
            "Requires file-backed SQLite for production lock semantics (set FOLIO_TEST_DATABASE).")
    def test_simultaneous_commits_cannot_exceed_capacity(self):
        owner = Account.objects.create_user("owner", "owner@example.org", PASSWORD, mobile="+919888888888")
        repo = save_repository(owner, {"name": "Reports", "public": False, "description": ""})
        data = document("Report")
        ready = Barrier(2)

        def upload(name):
            try:
                ready.wait(timeout=10)
                commit(owner, repo.pk, name, data, "Upload")
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()

        with override_settings(REPOSITORY_BYTES=len(data)), ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(upload, ["A.docx", "B.docx"]), [True, False])
        self.assertEqual(Version.objects.count(), 1)
