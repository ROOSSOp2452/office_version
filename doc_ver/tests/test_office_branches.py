from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests.test_workflow import doc
from django.core.management import call_command
from openpyxl import Workbook
from pptx import Presentation
from folio import branches, service, storage


def workbook(value):
    book = Workbook()
    book.active["A1"] = value
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def slides(text):
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = text
    out = BytesIO()
    presentation.save(out)
    return out.getvalue()


class OfficeBranches(TestCase):
    @classmethod
    def setUpClass(cls):
        call_command("migrate", verbosity=0)

    def test_staging_and_dirty_checkout(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            xlsx, pptx = root / "Budget.xlsx", root / "Deck.pptx"
            xlsx.write_bytes(workbook(7))
            pptx.write_bytes(slides("First"))
            repo = service.initialize(root)
            original = service.current_branch(repo).head
            branches.create(repo, "draft")
            xlsx.write_bytes(workbook("=2+5"))
            pptx.write_bytes(slides("Second"))
            rows = service.scan(repo)
            self.assertTrue(any(r[1] == "Cell" and "=2+5" in r[4] for r in rows[0]["pending"]))
            self.assertTrue(any(r[1] == "Text" and "Second" == r[4] for r in rows[1]["pending"]))
            commit = service.record(repo, "Formula", selected={xlsx.name})
            self.assertEqual(branches.hashes(commit)[pptx.name], branches.hashes(original)[pptx.name])
            with self.assertRaisesRegex(ValueError, "Commit working changes"):
                branches.checkout(repo, "draft")
            self.assertEqual(len(service.scan(repo)), 1)
            service.record(repo, "Edit presentation")
            branches.checkout(repo, "draft")
            self.assertEqual(storage.digest(xlsx.read_bytes()), branches.hashes(original)[xlsx.name])
            with self.assertRaises(ValueError):
                branches.remove(repo, "main")

    def test_branch_dialog_search_and_create_base(self):
        from PySide6.QtWidgets import QApplication
        from folio.branch_dialog import BranchDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Plan.docx").write_bytes(doc("Plan", "Draft"))
            repo = service.initialize(root)
            branches.create(repo, "draft")
            dialog = BranchDialog(None, repo)
            self.addCleanup(dialog.close)
            dialog.show()
            app.processEvents()
            self.assertGreaterEqual(dialog.list.count(), 2)
            dialog.search.setText("draft")
            app.processEvents()
            visible = [dialog.list.item(i).data(256) for i in range(dialog.list.count())
                       if not dialog.list.item(i).isHidden()]
            self.assertEqual(visible, ["draft"])
            self.assertGreater(dialog.create_base.count(), 0)
            dialog.create_name.setText("feature")
            dialog._create_branch()
            self.assertEqual(dialog.action, "Create")
            self.assertEqual(dialog.branch_name, "feature")
            self.assertIsNotNone(dialog.start_commit_id)

    def test_safe_three_way_merge_and_file_conflict(self):
        from docx import Document

        with TemporaryDirectory() as folder:
            path = Path(folder) / "Word.docx"
            path.write_bytes(doc("Alpha", "Beta"))
            repo = service.initialize(folder)

            def edit(index, text):
                document = Document(path)
                document.paragraphs[index].text = text
                document.save(path)
                service.record(repo, text)

            branches.create(repo, "draft")
            edit(0, "Revised alpha")
            branches.checkout(repo, "draft")
            edit(1, "Revised beta")
            left, right, result, conflicts = branches.plan(repo, "main")
            self.assertFalse(conflicts)
            merged = branches.merge(repo, "main", (left.pk, right.pk), {})
            self.assertEqual(merged.merge_parent_id, right.pk)
            self.assertEqual(
                [p.text for p in Document(path).paragraphs], ["Revised alpha", "Revised beta"]
            )
            branches.create(repo, "other")
            edit(0, "Current")
            branches.checkout(repo, "other")
            edit(0, "Incoming")
            left, right, result, conflicts = branches.plan(repo, "draft")
            ours, theirs = conflicts[path.name]
            branches.merge(repo, "draft", (left.pk, right.pk), {path.name: theirs})
            self.assertEqual(Document(path).paragraphs[0].text, "Current")
