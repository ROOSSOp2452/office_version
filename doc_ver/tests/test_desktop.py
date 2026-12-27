import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.test_workflow import doc
from folio import service
from django.core.management import call_command
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from folio.window import Window


class Desktop(unittest.TestCase):
    def test_save_version_is_local_and_sync_state_is_dynamic(self):
        from django.db import transaction
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication.instance() or QApplication([])
        call_command("migrate", verbosity=0)

        def run_job(window, work, done, label, modal=True):
            done(work())

        with TemporaryDirectory() as temp, transaction.atomic():
            root = Path(temp) / "documents"
            root.mkdir()
            repo = service.initialize(root)
            repo.remote_url = "https://docver.test/api/repositories/1/"
            repo.save(update_fields=["remote_url"])
            prefs = QSettings(str(Path(temp) / "prefs.ini"), QSettings.Format.IniFormat)
            prefs.setValue("server", "https://docver.test")
            with patch("folio.window.QSettings", return_value=prefs), \
                 patch("folio.actions.session.saved_identity", return_value={}), \
                 patch.object(Window, "run_job", run_job), \
                 patch("folio.window.graph_sync.client") as client, \
                 patch("folio.window.graph_sync.synchronize") as push:
                window = Window()
                window.timer.stop()
                try:
                    window.reload_repos(repo.pk)
                    content = doc("Shared document")
                    (root / "Shared.docx").write_bytes(content)
                    window.scanned(service.scan(window.repo))
                    window.message.setText("Share document")
                    window.commit()
                    head = service.current_branch(window.repo).head
                    self.assertEqual(head.commit_message, "Share document")
                    self.assertIn("Shared.docx", service.manifest(head))
                    self.assertEqual((root / "Shared.docx").read_bytes(), content)
                    self.assertEqual(window.message.text(), "")
                    client.assert_not_called()
                    push.assert_not_called()
                    self.assertIn("Version saved on this computer", window.status.text())
                    for ahead, behind, expected in ((0, 0, "Check for Updates"),
                                                   (2, 0, "Upload Changes (2)"),
                                                   (0, 3, "Download Updates (3)"),
                                                   (2, 3, "Sync Changes (2↑ 3↓)")):
                        window.sync_ahead, window.sync_behind = ahead, behind
                        window.update_sync_button()
                        self.assertEqual(window.sync_button.value.text(), expected)
                    window.sync_failed = True
                    window.sync_error = "connection reset"
                    window.update_sync_button()
                    self.assertEqual(window.sync_button.value.text(), "Retry Connection")
                    self.assertIn("connection reset", window.sync_button.toolTip())
                finally:
                    window.close()
                    transaction.set_rollback(True)

    def test_checking_a_line_updates_file_selection(self):
        from PySide6.QtCore import Qt
        from folio.window import Comparison

        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication.instance() or QApplication([])
        view = Comparison(staging=True)
        changes = [["Modified", "Line", "1 → 1", "a", "A"],
                   ["Modified", "Line", "2 → 2", "b", "B"],
                   ["Added", "Paragraph formatting", "1", "", "rPr"]]
        view.display([dict(file_path="Draft.docx", previous_path="", status="Modified", pending=changes)])
        self.assertEqual(view.model.rowCount(), 4)
        role = Qt.ItemDataRole.CheckStateRole
        self.assertTrue(view.model.setData(view.model.index(1, 0), Qt.CheckState.Unchecked, role))
        self.assertEqual(view.partial, {"Draft.docx": {tuple(changes[1])}})
        self.assertEqual(view.files.item(0).checkState(), Qt.CheckState.PartiallyChecked)
        view.formatting.setChecked(True)
        self.assertEqual(view.model.rowCount(), 6)
        view.files.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertFalse(view.partial)
        self.assertEqual(view.model.data(view.model.index(1, 0), role), Qt.CheckState.Checked)
        view.close()

    def test_unified_diff_preserves_blank_lines_and_office_locations(self):
        from PySide6.QtCore import Qt
        from folio.diff_table import DiffTable

        model = DiffTable()
        model.show_rows([
            ("Added", "Line", "– → 49", "", ""),
            ("Modified", "Line", "15 → 50", "Draft", "Final"),
            ("Deleted", "Cell", "Budget!A2", "100", ""),
        ])
        displayed = [
            tuple(model.data(model.index(i, j), Qt.ItemDataRole.DisplayRole) for j in range(4))
            for i in range(model.rowCount())
        ]
        self.assertEqual(displayed, [
            ("", "49", "+", ""),
            ("15", "", "−", "Draft"),
            ("", "50", "+", "Final"),
            ("", "", "@@", "Cell Budget!A2"),
            ("", "", "−", "100"),
        ])
        self.assertEqual([line[0] for line in model.lines], [0, 1, 1, 2, 2])

    def test_account_settings_sign_in_restart_and_sign_out(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication.instance() or QApplication([])
        call_command("migrate", verbosity=0)

        def run_job(window, work, done, label, modal=True):
            done(work())

        with TemporaryDirectory() as temp:
            prefs = QSettings(str(Path(temp) / "prefs.ini"), QSettings.Format.IniFormat)
            prefs.setValue("server", "https://docver.test")
            with patch("folio.window.QSettings", return_value=prefs), patch.object(Window, "run_job", run_job), patch.object(Window, "graph_sync"), \
                 patch("folio.actions.QDialog.exec", return_value=1), \
                 patch("folio.actions.session.login", return_value={"username": "writer", "email": "w@example.com"}), \
                 patch("folio.actions.session.credentials") as vault, patch("folio.actions.session.logout", return_value=None):
                vault.return_value.get_password.return_value = None
                window = Window()
                try:
                    self.assertEqual(window.email, "")
                    window.show()
                    window.showMinimized()
                    with patch.object(window, "activateWindow") as activate:
                        window.account_settings()
                        activate.assert_called_once_with()
                    self.assertFalse(window.isMinimized())
                    app.processEvents()
                    self.assertEqual(window.email, "w@example.com")
                finally:
                    window.close()
                vault.return_value.get_password.return_value = "saved-refresh"
                window = Window()
                try:
                    self.assertEqual(window.email, "w@example.com")
                    window.account_settings()
                    self.assertEqual(window.email, "")
                    self.assertFalse(prefs.contains("username"))
                finally:
                    window.close()

    def test_restore_account_from_older_desktop(self):
        from folio import session

        with patch.object(session, "credentials") as vault, patch.object(session, "exchange") as exchange:
            vault.return_value.get_password.return_value = "saved-refresh"
            exchange.return_value = {"username": "writer"}
            self.assertEqual(session.saved_identity("https://folio.test", "", ""), {"username": "writer"})
            exchange.assert_called_once_with("https://folio.test", {
                "grant_type": "refresh_token", "refresh_token": "saved-refresh",
            })
            vault.return_value.get_password.return_value = None
            self.assertEqual(session.saved_identity("https://folio.test", "writer", ""), {})

    def test_external_edit_commit_compare_restore(self):
        from folio import service

        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication.instance() or QApplication([])
        call_command("migrate",verbosity=0)
        with TemporaryDirectory() as temp:
            settings = QSettings(str(Path(temp)/"prefs.ini"),QSettings.Format.IniFormat)
            with patch("folio.window.QSettings",return_value=settings):
                window = Window()
            def wait_for(condition):
                until = time.monotonic()+25
                while time.monotonic()<until:
                    app.processEvents()
                    if condition():
                        return
                    time.sleep(.03)
                self.fail("Desktop timed out: "+window.status.text())
            try:
                path = Path(temp)/"Memo.docx"
                original = doc("First draft")
                path.write_bytes(original)
                window.show()
                self.assertTrue(window.choose_folder.isVisible())
                self.assertFalse(window.tabs.isVisible())
                with patch("folio.window.QFileDialog.getExistingDirectory", return_value=temp):
                    window.choose_folder.click()
                wait_for(lambda: window.repo and window.repo.root_path == temp and
                         "Unmodified" in window.status.text())
                self.assertFalse(window.welcome.isVisible())
                self.assertTrue(window.tabs.isVisible())
                final = doc("Final draft")
                path.write_bytes(final)
                wait_for(lambda: window.working.files.count() == 1)
                self.assertEqual(window.working.model.rows[0][4],"Final draft")
                window.message.setText("Finish memo")
                window.commit_btn.click()
                wait_for(lambda: window.right.count()==2 and not window.rows)
                window.tabs.setCurrentIndex(1)
                window.compare()
                wait_for(lambda: window.historical.files.count()==1)
                window.right.setCurrentIndex(1)
                with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes):
                    window.restore()
                wait_for(lambda: window.working.files.count()==1)
                if os.name == "nt":
                    self.assertEqual(path.read_bytes(), final)
                    restored_copy = next(candidate for candidate in Path(temp).glob("*.docx")
                                         if candidate != path and "(restored " in candidate.name)
                    self.assertEqual(restored_copy.read_bytes(), original)
                    return
                else:
                    self.assertEqual(path.read_bytes(),original)
                self.assertEqual(window.right.count(),2)
                window.tabs.setCurrentIndex(0)
                window.stash_action.trigger()
                wait_for(lambda: not window.rows)
                self.assertEqual(path.read_bytes(), final)
                def select_first(_parent, _title, _label, choices, *_args):
                    return choices[0], True
                with patch("PySide6.QtWidgets.QInputDialog.getItem", side_effect=select_first):
                    window.restore_stash()
                wait_for(lambda: len(window.rows) == 1)
                self.assertEqual(path.read_bytes(), original)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                    window.discard_action.trigger()
                self.assertEqual(path.read_bytes(), original)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    window.discard_action.trigger()
                wait_for(lambda: not window.rows)
                self.assertEqual(path.read_bytes(), final)
                window.tabs.setCurrentIndex(1)
                window.commit_list.setCurrentRow(1)
                self.assertFalse(window.revert_btn.isEnabled())
                window.commit_list.setCurrentRow(0)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    window.revert_btn.click()
                wait_for(lambda: window.right.count() == 3)
                self.assertEqual(path.read_bytes(), original)
            finally:
                window.close()
