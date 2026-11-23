import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.test_workflow import doc
from django.core.management import call_command
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from folio.window import Window


class Desktop(unittest.TestCase):
    def test_external_edit_commit_compare_restore(self):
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
                path.write_bytes(doc("Final draft"))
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
                self.assertEqual(path.read_bytes(),original)
                self.assertEqual(window.right.count(),2)
            finally:
                window.close()
