"""CLI and OS registration checks using disposable stores and mocked OS APIs."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tests.test_workflow import doc
from django.core.management import call_command
from folio import cli, service


class CLITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command('migrate', verbosity=0)

    def setUp(self):
        from django.db import transaction
        atomic = transaction.atomic()
        atomic.__enter__()
        self.addCleanup(atomic.__exit__, None, None, None)
        self.addCleanup(transaction.set_rollback, True)
        migration = patch('django.core.management.call_command')
        migration.start()
        self.addCleanup(migration.stop)

    def test_status_and_remote_use_existing_folio_repository(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Report.docx'
            path.write_bytes(doc('Baseline'))
            repo = service.initialize(folder)
            repo.remote_url = 'https://doc-ver.roosso.website/writer/report.docver'
            repo.save(update_fields=['remote_url'])
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(cli.main(['status', folder]), 0)
                self.assertEqual(cli.main(['remote', '-v', '--path', folder]), 0)
            self.assertIn('Working copy is clean', output.getvalue())
            self.assertIn(repo.remote_url, output.getvalue())
            path.write_bytes(doc('Changed'))
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(cli.main(['status', folder]), 0)
            self.assertIn('Modified: Report.docx', output.getvalue())

    def test_clone_dispatch_uses_shared_service_and_selected_server(self):
        with TemporaryDirectory() as parent:
            destination = str(Path(parent) / 'clone')
            repo = Mock(remote_url='https://example.test/writer/repo.docver', root_path=destination)
            prefs = Mock()
            prefs.value.return_value = 'https://example.test'
            with patch('PySide6.QtCore.QSettings', return_value=prefs), patch('folio.cloning.clone', return_value=repo) as clone, redirect_stdout(StringIO()):
                self.assertEqual(cli.main(['clone', repo.remote_url, destination, '--branch', 'topic']), 0)
                self.assertEqual(clone.call_args.kwargs['branch'], 'topic')
                self.assertEqual(clone.call_args.kwargs['trusted_server'], 'https://example.test')

    def test_cli_respects_desktop_store_lock(self):
        lock = Mock()
        lock.tryLock.return_value = False
        with patch('PySide6.QtCore.QLockFile', return_value=lock), redirect_stderr(StringIO()) as output:
            self.assertEqual(cli.main(['status']), 1)
        self.assertIn('Close Doc-Ver Desktop', output.getvalue())


class ProtocolTests(unittest.TestCase):
    def test_windows_registration_quotes_executable_and_argument(self):
        from folio import integration
        registry = Mock(HKEY_CURRENT_USER='user', REG_SZ='string')
        registry.CreateKey.return_value.__enter__ = Mock(return_value='key')
        registry.CreateKey.return_value.__exit__ = Mock(return_value=False)
        with patch('sys.platform', 'win32'), patch('sys.frozen', True, create=True), patch.dict('sys.modules', {'winreg': registry}):
            integration.register()
        commands = [call.args[-1] for call in registry.SetValueEx.call_args_list]
        self.assertTrue(any(value.endswith('" "%1"') for value in commands))
        self.assertTrue(any(call.args[1] == 'URL Protocol' for call in registry.SetValueEx.call_args_list))

    def test_linux_registration_uses_argument_vector(self):
        from folio import integration
        with TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_DATA_HOME': folder}), patch('sys.platform', 'linux'), patch('sys.frozen', True, create=True), patch('folio.integration.subprocess.run') as run:
            integration.register()
            entry = (Path(folder) / 'applications/docver.desktop').read_text()
            self.assertIn('MimeType=x-scheme-handler/docver;', entry)
            self.assertIn(' %u\n', entry)
            self.assertEqual(run.call_args.args[0], ['xdg-mime', 'default', 'docver.desktop', 'x-scheme-handler/docver'])

    def test_uri_requires_confirmation_before_job(self):
        from folio.actions import DesktopActions
        window = Mock()
        window.future = None
        window.prefs.value.return_value = 'https://trusted.test'
        with patch('folio.actions.QFileDialog.getExistingDirectory', return_value='unused'), patch('folio.actions.QMessageBox.question', return_value=0):
            DesktopActions.clone_remote(window, 'https://trusted.test/a/b.docver')
        window.run_job.assert_not_called()
