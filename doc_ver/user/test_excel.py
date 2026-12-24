import json
from io import BytesIO
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook, load_workbook
from .models import Account, Version
from .repositories import save_repository, commit


def workbook(a=1, b=2):
    book = Workbook()
    book.active["A1"], book.active["B1"] = a, b
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ExcelWebTests(TestCase):
    def setUp(self):
        self.owner = Account.objects.create_user("excelowner", "excel@example.org", "Password#789", mobile="+919999999981")
        self.client.force_login(self.owner)
        self.repo = save_repository(self.owner, dict(name="Sheets", description="", public=False))
        self.first = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(), "Initial")

    def test_preview_uses_spreadsheet_and_json_escapes_markup(self):
        version = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook("<script>alert(1)</script>", 3), "Edit")
        response = self.client.get(reverse("version_action", args=[self.repo.pk, version.pk, "changes"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="excel-viewer"')
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertEqual(len(response.context["excel"]["changes"]), 2)

    def test_current_file_explorer_and_version_preview_download_actual_workbook(self):
        listing = self.client.get(reverse("repository", args=[self.repo.pk]))
        self.assertContains(listing, "Preview")
        self.assertContains(listing, "Download")
        preview = self.client.get(reverse("version_action", args=[self.repo.pk, self.first.pk, "preview"]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, 'id="excel-viewer"')
        download = self.client.get(reverse("version_action", args=[self.repo.pk, self.first.pk, "download"]))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        book = load_workbook(BytesIO(b"".join(download.streaming_content)))
        self.assertEqual(book.active["A1"].value, 1)

    def test_repository_pages_require_login_even_when_repository_is_public(self):
        self.repo.public = True
        self.repo.save(update_fields=["public"])
        paths = [reverse("repositories"), reverse("repository", args=[self.repo.pk]),
                 reverse("storage", args=[self.repo.pk]), reverse("history", args=[self.repo.pk, self.first.file_id])]
        self.client.logout()
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith("/login/?next="))

    def test_upload_review_commits_only_selected_cells(self):
        response = self.client.post(reverse("upload", args=[self.repo.pk]), dict(document=SimpleUploadedFile("Budget.xlsx", workbook(10, 20)), message="Partial"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Version.objects.filter(file=self.first.file).count(), 1)
        token = response.context["excel_upload"]
        response = self.client.post(reverse("upload", args=[self.repo.pk]), dict(review=token, selected=json.dumps([0])))
        self.assertEqual(response.status_code, 302)
        version = Version.objects.filter(file=self.first.file).latest("pk")
        book = load_workbook(BytesIO(bytes(version.data)))
        self.assertEqual((book.active["A1"].value, book.active["B1"].value), (10, 2))

    def test_review_rejects_stale_head(self):
        response = self.client.post(reverse("upload", args=[self.repo.pk]), dict(document=SimpleUploadedFile("Budget.xlsx", workbook(10, 20)), message="Partial"))
        token = response.context["excel_upload"]
        commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(99, 99), "Concurrent")
        self.client.post(reverse("upload", args=[self.repo.pk]), dict(review=token, selected="[0]"))
        self.assertEqual(Version.objects.filter(file=self.first.file).count(), 2)

    def test_restore_selected_cell(self):
        middle = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(10, 20), "Middle")
        latest = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(100, 200), "Latest")
        response = self.client.post(reverse("version_action", args=[self.repo.pk, middle.pk, "restore-selected"]), dict(expected=latest.pk, selected="[0]"))
        self.assertEqual(response.status_code, 302)
        restored = Version.objects.filter(file=self.first.file).latest("pk")
        book = load_workbook(BytesIO(bytes(restored.data)))
        self.assertEqual((book.active["A1"].value, book.active["B1"].value), (10, 200))

    def test_preview_denies_another_account(self):
        other = Account.objects.create_user("excelother", "other@example.org", "Password#789", mobile="+919999999982")
        self.client.force_login(other)
        response = self.client.get(reverse("version_action", args=[self.repo.pk, self.first.pk, "changes"]))
        self.assertIn(response.status_code, (403, 404))

    def test_restore_worksheet_includes_cells_unchanged_in_historical_commit(self):
        middle = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(10, 2), "Middle")
        latest = commit(self.owner, self.repo.pk, "Budget.xlsx", workbook(100, 200), "Latest")
        response = self.client.post(reverse("version_action", args=[self.repo.pk, middle.pk, "restore-selected"]),
                                   dict(expected=latest.pk, selected="[]", scope="Worksheet", sheet="Sheet"))
        self.assertEqual(response.status_code, 302)
        restored = Version.objects.filter(file=self.first.file).latest("pk")
        book = load_workbook(BytesIO(bytes(restored.data)))
        self.assertEqual((book.active["A1"].value, book.active["B1"].value), (10, 2))
