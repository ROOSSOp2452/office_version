import re
from datetime import timedelta
from io import BytesIO, StringIO
from unittest.mock import patch
from zipfile import ZipFile

from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from docx import Document

from folio.models import Repository, Snapshot, TrackedFile
from .activity import summary
from .copies import copy_repository
from .models import Account, Activity, Collaborator, DeletedAccount, DeletionRequest, Version
from .repositories import bytes_used, commit, owner_versions, save_repository

PASSWORD = "Winding#Quartz72"


def document(text):
    stream = BytesIO()
    doc = Document()
    doc.add_paragraph(text)
    doc.save(stream)
    return stream.getvalue()


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ModuleTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user("owner", "owner@example.org", PASSWORD, mobile="+919999999991")
        self.other = Account.objects.create_user("reader", "reader@example.org", PASSWORD, mobile="+919999999992")
        self.client.force_login(self.owner)
        self.repo = save_repository(self.owner, {"name": "Reports", "description": "", "public": False})
        self.data = document("First draft")

    def route(self, name, *args):
        return reverse(name, args=args)

    def test_register_normalize_uniqueness_and_complexity(self):
        values = dict(username="newname", email="NEW@example.org", mobile="+91 99999 99993",
                      password1=PASSWORD, password2=PASSWORD)
        self.assertRedirects(self.client.post("/register/", values), "/login/")
        account = Account.objects.get(username="newname")
        self.assertEqual(account.mobile, "+919999999993")
        self.assertEqual(account.email, "new@example.org")
        self.assertTrue(account.check_password(PASSWORD))
        self.assertContains(self.client.post("/register/", values), "already registered")
        values.update(username="another", email="another@example.org", mobile="919999999994", password1="short", password2="short")
        self.assertContains(self.client.post("/register/", values), "special character")
        self.assertFalse(Account.objects.filter(username="another").exists())

    def test_identifiers_remember_and_rate_limit(self):
        for identifier in ("Owner", "OWNER@example.org", "+91 99999 99991"):
            self.client.logout()
            self.assertRedirects(self.client.post("/login/", {"identifier": identifier, "password": PASSWORD, "remember": "1"}), "/dashboard/")
            self.assertFalse(self.client.session.get_expire_at_browser_close())
        for _ in range(10):
            self.client.post("/login/", {"identifier": "owner", "password": "bad"})
        self.client.logout()
        self.assertContains(self.client.post("/login/", {"identifier": "owner", "password": PASSWORD}), "Unable to sign in")

    def test_repository_slots_and_owned_copy(self):
        commit(self.owner, self.repo.pk, "Reports/Memo.docx", self.data, "Initial")
        with override_settings(REPOSITORY_LIMIT=1):
            with self.assertRaises(ValidationError):
                copy_repository(self.owner, self.repo.pk, "Second")
            self.repo.public = True
            self.repo.save()
            clone = copy_repository(self.other, self.repo.pk, "Reports")
        self.assertFalse(clone.public)
        self.assertEqual(bytes_used(owner_versions(self.other)), len(self.data))

    def test_repository_organization_filter_is_controlled(self):
        from .collaboration import save_organization

        organization = save_organization(self.owner, {
            "name": "Filter Test", "slug": "filter-test", "email": "filter@example.org"
        })
        valid = self.client.get(self.route("repositories"), {"organization": str(organization.pk)})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(list(valid.context["repos"]), [])
        nonexistent = self.client.get(self.route("repositories"), {"organization": str(organization.pk + 100000)})
        self.assertEqual(nonexistent.status_code, 200)
        self.assertEqual(list(nonexistent.context["repos"]), [])
        self.assertEqual(self.client.get(self.route("repositories"), {"organization": ""}).status_code, 200)
        for value in ("invalid", "-1", "0", str(2**63), "9" * 5000):
            with self.subTest(value=value[:20]):
                self.assertEqual(self.client.get(self.route("repositories"), {"organization": value}).status_code, 400)

    def test_permissions_archive_and_revocation(self):
        v = commit(self.owner, self.repo.pk, "Annual/Memo.docx", self.data, "Initial")
        url = self.route("version_action", self.repo.pk, v.pk, "download")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        membership = Collaborator.objects.create(repository=self.repo, account=self.other, role="read")
        self.assertEqual(b"".join(self.client.get(url).streaming_content), self.data)
        archive = self.client.get(self.route("archive", self.repo.pk))
        self.assertEqual(ZipFile(BytesIO(b"".join(archive.streaming_content))).read("Annual/Memo.docx"), self.data)
        self.assertEqual(self.client.post(self.route("upload", self.repo.pk)).status_code, 403)
        token = self.client.post(self.route("clone", self.repo.pk)).context["token"]
        api = self.route("sync", self.repo.pk)
        headers = {"HTTP_AUTHORIZATION": "Bearer " + token}
        self.assertEqual(Client().get(api, **headers).status_code, 200)
        membership.delete()
        self.assertEqual(Client().get(api, **headers).status_code, 403)

    def test_public_read_and_authenticated_clone(self):
        guest = Client()
        url = self.route("repository", self.repo.pk)
        anonymous = guest.get(url)
        self.assertEqual(anonymous.status_code, 302)
        self.assertTrue(anonymous["Location"].startswith("/login/?next="))
        self.assertIn(self.route("repository", self.repo.pk), anonymous["Location"])
        self.repo.public = True
        self.repo.save()
        # Browser repository pages intentionally require sign-in even for public repos.
        self.assertEqual(guest.get(url).status_code, 302)
        self.assertEqual(self.client.get(url).status_code, 200)
        stranger = Account.objects.create_user("stranger", "stranger@example.org", PASSWORD, mobile="+919999999993")
        private = save_repository(stranger, {"name": "SecretMetadata", "description": "Private details", "public": False})
        denied = self.client.get(self.route("repository", private.pk))
        self.assertEqual(denied.status_code, 404)
        self.assertNotContains(denied, "SecretMetadata", status_code=404)
        self.assertNotContains(denied, "Private details", status_code=404)
        self.assertEqual(guest.get(self.route("clone", self.repo.pk)).status_code, 302)
        self.assertEqual(guest.post(self.route("upload", self.repo.pk)).status_code, 302)

    def test_quota_includes_all_versions_and_releases_deleted_bytes(self):
        first = commit(self.owner, self.repo.pk, "Memo.docx", self.data, "First")
        other = document("Second draft")
        for limit in ("DOCUMENT_BYTES", "REPOSITORY_BYTES", "ACCOUNT_BYTES"):
            with self.subTest(limit=limit), override_settings(**{limit: len(self.data)+len(other)-1}):
                with self.assertRaises(ValidationError):
                    commit(self.owner, self.repo.pk, "memo.docx", other, "Second")
        self.assertEqual(Version.objects.count(), 1)
        self.client.post(self.route("version_action", self.repo.pk, first.pk, "delete"))
        self.assertEqual(bytes_used(owner_versions(self.owner)), 0)

    def test_invalid_content_and_paths(self):
        for name, data in [("../Memo.docx", self.data), ("CON.docx", self.data), ("sheet.xlsx", self.data),
                           ("file.docx", b"broken")]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                commit(self.owner, self.repo.pk, name, data, "Upload")
        self.assertFalse(TrackedFile.objects.exists())

    def test_deactivation_and_explicit_recovery(self):
        previous = Client()
        previous.force_login(self.owner)
        self.client.post("/settings/deactivate/", {"password": PASSWORD})
        self.assertRedirects(previous.get("/dashboard/"), "/login/?next=/dashboard/")
        self.assertRedirects(self.client.post("/login/", {"identifier": "owner", "password": PASSWORD}), "/dashboard/")
        self.client.post("/settings/delete/", {"password": PASSWORD})
        self.assertRedirects(self.client.post("/login/", {"identifier": "owner", "password": PASSWORD}), "/recovery/")
        self.assertRedirects(self.client.get("/repositories/"), "/recovery/")
        self.assertRedirects(self.client.post("/recovery/"), "/dashboard/")
        self.assertTrue(Repository.objects.filter(pk=self.repo.pk).exists())
        self.assertFalse(DeletionRequest.objects.exists())

    def test_purge_idempotent_and_preserves_other_owners(self):
        commit(self.owner, self.repo.pk, "Memo.docx", self.data, "Initial")
        shared = save_repository(self.other, {"name":"Reports", "description":"", "public":True})
        Collaborator.objects.create(repository=shared, account=self.owner, role="write")
        commit(self.owner, shared.pk, "Memo.docx", self.data, "Shared contribution")
        self.client.post("/settings/delete/", {"password": PASSWORD})
        call_command("purge_expired_accounts", stdout=StringIO())
        self.assertTrue(Account.objects.filter(pk=self.owner.pk).exists())
        DeletionRequest.objects.update(expires=timezone.now()-timedelta(seconds=1))
        for _ in range(2):
            call_command("purge_expired_accounts", stdout=StringIO())
        self.assertEqual(DeletedAccount.objects.count(), 1)
        self.assertFalse(Account.objects.filter(pk=self.owner.pk).exists())
        self.assertFalse(Repository.objects.filter(pk=self.repo.pk).exists())
        self.assertEqual(Snapshot.objects.count(), 1)
        self.assertIsNone(Version.objects.get().author_id)

    def test_streak_and_timezone(self):
        now = timezone.now()
        for offset in (1, 1, 2):
            event = Activity.objects.create(actor=self.owner, repository=self.repo, action="Committed new version")
            Activity.objects.filter(pk=event.pk).update(created=now-timedelta(days=offset))
        self.owner.timezone = "Asia/Kolkata"
        self.owner.save()
        result = self.client.get("/activity/").context["activity"]
        self.assertEqual((result["current"], result["longest"], result["total"]), (3, 3, 4))
        self.client.get(self.route("repository", self.repo.pk))
        self.assertEqual(summary(self.owner)["total"], 4)

    def test_contact_requires_password_and_verification(self):
        data = {"action": "contact", "target": "changed@example.org", "field": "email", "password": "wrong"}
        self.client.post("/settings/", data)
        self.assertEqual(len(mail.outbox), 0)
        data["password"] = PASSWORD
        self.client.post("/settings/", data)
        code = re.search(r"\d{6}", mail.outbox[0].body).group()
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, "owner@example.org")
        self.client.post("/settings/", {"action": "verify", "field": "email", "code": code})
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.email, "changed@example.org")

    def test_profile_and_picture(self):
        import base64
        self.assertContains(self.client.get("/profile/"), 'src="/profile/picture/"')
        self.assertRedirects(self.client.get("/profile/picture/"), "/static/user/default-profile.svg",
                             fetch_redirect_response=False)
        response = self.client.post("/settings/", {"action": "profile", "username": "new-owner",
                                    "timezone": "Asia/Kolkata", "bio": "Document editor"})
        self.assertRedirects(response, "/settings/")
        self.assertContains(self.client.get("/profile/"), "Document editor")
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNQOXUGAALQAbtj1n6qAAAAAElFTkSuQmCC")
        response = self.client.post("/settings/", {"action": "picture", "picture": SimpleUploadedFile("avatar.png", png)})
        self.assertRedirects(response, "/settings/")
        self.owner.refresh_from_db()
        picture = self.client.get("/profile/picture/")
        self.assertEqual(picture["Content-Type"], "image/png")
        self.assertEqual(picture.content, bytes(self.owner.picture))
        self.assertIn("no-store", picture["Cache-Control"])
        self.assertContains(self.client.get("/settings/"), '<img class="folio-avatar" src="/profile/picture/"')

        # A second upload must replace the stored image and the served content.
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice
        from PySide6.QtGui import QImage
        replacement = QImage(2, 2, QImage.Format.Format_RGB32)
        replacement.fill(0xFF245B43)
        output = QByteArray()
        buffer = QBuffer(output)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(replacement.save(buffer, "PNG"))
        response = self.client.post("/settings/", {"action": "picture", "picture": SimpleUploadedFile("new-avatar.png", bytes(output))})
        self.assertRedirects(response, "/settings/")
        updated = self.client.get("/profile/picture/")
        self.assertNotEqual(updated.content, picture.content)
        self.owner.refresh_from_db()
        self.assertEqual(updated.content, bytes(self.owner.picture))
        self.assertIn("no-store", updated["Cache-Control"])

    def test_password_change_and_reset(self):
        old = Client()
        old.force_login(self.owner)
        new = "Correct#Typhoon98"
        response = self.client.post("/password/change/", {"old_password": PASSWORD, "new_password1": new, "new_password2": new})
        self.assertRedirects(response, "/settings/")
        self.assertRedirects(old.get("/dashboard/"), "/login/?next=/dashboard/")
        self.client.logout()
        self.client.post("/password/forgot/", {"email": self.owner.email})
        link = re.search(r"http://testserver(/[^\s]+)", mail.outbox[0].body).group(1)
        reset = self.client.get(link).url
        self.assertRedirects(self.client.post(reset, {"new_password1": PASSWORD, "new_password2": PASSWORD}), "/password/reset/done/")
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password(PASSWORD))

    @override_settings(SMS_SENDER="user.sms.deliver")
    def test_mobile_otp_exhaustion_and_success(self):
        data = {"action":"contact", "field":"mobile", "target":"+91 99999 88888", "password":PASSWORD}
        with patch("user.sms.deliver") as send:
            self.client.post("/settings/", data)
            code = send.call_args.args[1]
            for _ in range(5):
                self.client.post("/settings/", {"action":"verify", "field":"mobile", "code":"wrong"})
            self.client.post("/settings/", {"action":"verify", "field":"mobile", "code":code})
            self.owner.refresh_from_db()
            self.assertEqual(self.owner.mobile, "+919999999991")
            self.client.post("/settings/", data)
            self.client.post("/settings/", {"action":"verify", "field":"mobile", "code":send.call_args.args[1]})
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.mobile, "+919999988888")

    def test_all_office_formats_round_trip_exact_bytes(self):
        fixtures = {
            ".docx": ("custom/word-main.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml", "document", "wordprocessingml"),
            ".xlsx": ("custom/sheet-main.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml", "workbook", "spreadsheetml"),
            ".xlsm": ("custom/macro-main.xml", "application/vnd.ms-excel.sheet.macroEnabled.main+xml", "workbook", "spreadsheetml"),
            ".pptx": ("custom/slides-main.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml", "presentation", "presentationml"),
        }
        for ext, (main, content_type, tag, schema) in fixtures.items():
            with self.subTest(ext=ext):
                namespace = f"http://schemas.openxmlformats.org/{schema}/2006/main"
                stream = BytesIO()
                with ZipFile(stream, "w") as package:
                    macro_type = '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/>' if ext == ".xlsm" else ""
                    package.writestr("[Content_Types].xml", f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">{macro_type}<Override PartName="/{main}" ContentType="{content_type}"/></Types>')
                    package.writestr("_rels/.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="{main}"/></Relationships>')
                    package.writestr(main, f'<{tag} xmlns="{namespace}"/>')
                    if ext == ".xlsm":
                        package.writestr("xl/vbaProject.bin", b"\x00VBA macro payload\x00")
                original = stream.getvalue()
                version = commit(self.owner, self.repo.pk, "Review"+ext, original, "Original")
                self.assertEqual(bytes(version.data), original)
                download = self.client.get(self.route("version_action", self.repo.pk, version.pk, "download"))
                self.assertEqual(b"".join(download.streaming_content), original)

    def test_pages_versions_and_conflicting_push(self):
        first = commit(self.owner, self.repo.pk, "Memo.docx", self.data, "First")
        token = self.client.post(self.route("clone", self.repo.pk)).context["token"]
        headers = {"HTTP_AUTHORIZATION": "Bearer " + token}
        api = self.route("sync", self.repo.pk)
        def push(base, text):
            return Client().post(api, {"base": str(base), "document": SimpleUploadedFile("Memo.docx", document(text))}, **headers)
        self.assertEqual(push(first.pk, "Second").status_code, 200)
        self.assertEqual(push(first.pk, "Stale").status_code, 409)
        self.client.post(self.route("version_action", self.repo.pk, first.pk, "restore"))
        self.assertEqual(bytes(Version.objects.last().data), self.data)
        for name in ("dashboard", "repositories", "repo_new", "settings", "profile", "password_reset", "password_change"):
            self.assertEqual(self.client.get(self.route(name)).status_code, 200)
        for name in ("repo_settings", "repository", "storage", "clone"):
            self.assertEqual(self.client.get(self.route(name, self.repo.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.route("history", self.repo.pk, first.file_id)).status_code, 200)
        self.assertContains(self.client.get(self.route("version_action", self.repo.pk, first.pk, "changes")), "First draft")



