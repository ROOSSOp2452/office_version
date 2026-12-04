"""Platform selection checks runnable without a Linux desktop."""
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build_linux


class LinuxTests(unittest.TestCase):
    def test_desktop_link_entry_escapes_special_characters(self):
        from folio.integration import desktop_entry
        entry = desktop_entry('/home/user/App $Money/100%/DocVer')
        self.assertIn('\\\\$', entry)
        self.assertIn('100%%', entry)
        self.assertIn(' %u\n', entry)
        with self.assertRaises(ValueError):
            desktop_entry('/home/user/bad\nExec=sh')

    def test_missing_working_folder_does_not_start_observer(self):
        from folio.monitor import observe
        with TemporaryDirectory() as directory, patch("folio.monitor.Observer") as observer:
            with self.assertRaises(FileNotFoundError):
                observe(Path(directory) / "missing", lambda: None)
            observer.assert_not_called()

    def test_linux_storage_without_windows_environment(self):
        with TemporaryDirectory() as directory:
            settings_file = str(Path(__file__).resolve().parents[1] / "folio/settings.py")
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}, clear=True), patch("sys.platform", "linux"):
                settings = runpy.run_path(settings_file)
            self.assertEqual(str(settings["DATA"]), str(Path(directory) / "FolioHistory"))
            self.assertTrue(settings["DATA"].is_dir())

    def test_wrong_build_host_fails_before_pyinstaller(self):
        with patch.object(build_linux.sys, "platform", "win32"), patch.object(build_linux.subprocess, "run") as run:
            with self.assertRaisesRegex(SystemExit, "Run this build on Linux"):
                build_linux.main()
            run.assert_not_called()

    def test_linux_build_uses_linux_observer_and_vault(self):
        with patch.object(build_linux.sys, "platform", "linux"), patch.object(build_linux.subprocess, "run") as run:
            build_linux.main()
        command = run.call_args.args[0]
        self.assertIn("--onefile", command)
        self.assertIn("watchdog.observers.inotify", command)
        self.assertIn("keyring.backends.SecretService", command)
        self.assertNotIn("watchdog.observers.read_directory_changes", command)
