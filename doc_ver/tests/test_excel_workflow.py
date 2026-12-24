from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests.test_workflow import doc  # Isolated desktop settings and history store.
from django.core.management import call_command
from openpyxl import Workbook, load_workbook
from folio import service, storage, working_copy, branches


def data(book):
    output = BytesIO()
    book.save(output)
    return output.getvalue()


class ExcelWorkflowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        call_command("migrate", verbosity=0)

    def cleanup_repository(self, repo):
        from folio.models import DocumentChange, CommitFile, Snapshot
        DocumentChange.objects.filter(entry__commit__repository=repo).delete()
        CommitFile.objects.filter(commit__repository=repo).delete()
        repo.branch_set.all().delete()
        repo.commit_set.update(parent_commit=None, merge_parent=None)
        repo.commit_set.all().delete()
        Snapshot.objects.filter(file__repository=repo).delete()
        repo.trackedfile_set.all().delete()
        repo.delete()

    def test_partial_commit_leaves_pending_cells_and_discard_restores_one(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Budget.xlsx"
            book = Workbook()
            book.active["A1"], book.active["B1"] = 1, 2
            path.write_bytes(data(book))
            repo = service.initialize(folder)
            self.addCleanup(self.cleanup_repository, repo)
            book.active["A1"], book.active["B1"] = 10, 20
            path.write_bytes(data(book))
            rows = service.scan(repo)
            first = rows[0]["pending"][0]
            commit = service.record(repo, "Stage A1", expected=service.signature(rows), selected={path.name}, selected_lines={path.name: {tuple(first)}})
            snapshot = storage.load(service.manifest(commit)[path.name].content_hash)
            staged = load_workbook(BytesIO(snapshot))
            self.assertEqual((staged.active["A1"].value, staged.active["B1"].value), (10, 2))
            remaining = service.scan(repo)
            self.assertEqual([r[2] for r in remaining[0]["pending"] if r[1] != "Package part"], ["Sheet!B1"])
            working_copy.restore_excel_selection(repo, path.name, service.manifest(commit)[path.name].content_hash,
                                                 remaining[0]["pending"], remaining[0]["current_hash"])
            self.assertFalse(service.scan(repo))

    def test_native_view_is_sparse_and_selects_changed_cells(self):
        import os
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QItemSelectionModel
        from folio.excel_view import ExcelView
        from folio.excel import compare
        app = QApplication.instance() or QApplication([])
        book = Workbook()
        book.active["A1"] = 1
        book.active["B1"] = 2
        before = data(book)
        book.active["B1"] = 3
        after = data(book)
        widget = ExcelView(True)
        widget.display(before, after, compare(before, after))
        widget.resize(1000, 600)
        widget.show()
        app.processEvents()
        table = widget.tables[1]
        table.selectionModel().select(table.model().index(0, 1), QItemSelectionModel.SelectionFlag.Select)
        self.assertEqual(widget.selected()[0][2], "Sheet!B1")
        self.assertEqual(table.model().data(table.model().index(0, 1)), "3")
        from PySide6.QtWidgets import QPushButton
        self.assertEqual(sum(b.text() == "Unstage selection" for b in widget.findChildren(QPushButton)), 1)
        widget.close()
