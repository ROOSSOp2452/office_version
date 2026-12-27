import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import skipUnless, mock
import csv
import json
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

# Run against a new history store, independent of the desktop user's repositories.
home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["DJANGO_SETTINGS_MODULE"] = "folio.settings"
os.environ["FOLIO_HOME"] = home.name
import django
django.setup()
from django.core.management import call_command
from django.db import connections
from docx import Document
from folio import service, storage, working_copy
from folio.documents import compare
from folio.monitor import observe, inventory, supported

WINDOWS_SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
ICACLS = WINDOWS_SYSTEM32 / "icacls.exe"
WHOAMI = WINDOWS_SYSTEM32 / "whoami.exe"


def doc(*paragraphs):
    output = BytesIO()
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    document.save(output)
    return output.getvalue()


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call_command("migrate", verbosity=0)

    @classmethod
    def tearDownClass(cls):
        connections.close_all()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "Example.docx"
        self.first = doc("Draft", "Keep")
        self.path.write_bytes(self.first)
        self.repo = service.initialize(self.root)
        self.baseline = self.repo.commit_set.get()

    def test_baseline_and_integrity(self):
        snap = service.manifest(self.baseline)[self.path.name]
        self.assertEqual(storage.load(snap.content_hash), self.first)
        self.assertEqual(self.path.read_bytes(), self.first)
        self.assertEqual(service.scan(self.repo), [])
        self.assertEqual(service.initialize(self.root), self.repo)

    def test_restore_artifacts_are_excluded_from_repository_inventory(self):
        internal = [".folio-restore-a.pending.docx", ".folio-recovery-a.pending.xlsx",
                    ".folio-restore-a.journal.pptx"]
        for name in internal:
            (self.root / name).write_bytes(b"internal")
        self.assertFalse(any(supported(self.root / name) for name in internal))
        self.assertEqual(set(inventory(self.root)), {self.path.name})
        self.assertEqual(service.scan(self.repo), [])

    def test_recovery_cleanup_removes_only_verified_unapplied_temp(self):
        (self.root / ".folio-restore-safe.pending").write_bytes(b"older")
        (self.root / ".folio-restore-safe.journal").write_text(json.dumps({
            "target": self.path.name, "pending": ".folio-restore-safe.pending",
            "recovery": ".folio-recovery-safe.pending",
            "recovery_candidates": [".folio-restore-safe.pending", ".folio-recovery-safe.pending"],
            "expected_current": storage.digest(self.first), "desired": storage.digest(b"older")}), encoding="utf-8")
        removed = service.cleanup_restore_artifacts(self.root)
        self.assertEqual([path.name for path in removed], [".folio-restore-safe.pending"])
        self.assertFalse((self.root / ".folio-restore-safe.journal").exists())

        self.path.write_bytes(b"concurrent user data")
        (self.root / ".folio-restore-unsafe.pending").write_bytes(b"older")
        (self.root / ".folio-restore-unsafe.journal").write_text(json.dumps({
            "target": self.path.name, "pending": ".folio-restore-unsafe.pending",
            "recovery": ".folio-recovery-unsafe.pending", "expected_current": storage.digest(self.first),
            "desired": storage.digest(b"older")}), encoding="utf-8")
        self.assertEqual(service.cleanup_restore_artifacts(self.root), [])
        self.assertEqual((self.root / ".folio-restore-unsafe.pending").read_bytes(), b"older")

    def test_recovery_cleanup_rejects_journal_for_artifact_in_another_directory(self):
        nested = self.root / "nested"
        nested.mkdir()
        artifact = nested / ".folio-restore-cross.pending"
        artifact.write_bytes(b"user data")
        (self.root / ".folio-restore-cross.journal").write_text(json.dumps({
            "target": self.path.name, "pending": artifact.name,
            "recovery": ".folio-recovery-cross.pending",
            "expected_current": storage.digest(self.first), "desired": storage.digest(b"user data")
        }), encoding="utf-8")
        self.assertEqual(service.cleanup_restore_artifacts(self.root), [])
        self.assertEqual(artifact.read_bytes(), b"user data")

    def test_partial_word_commit_preserves_unchecked_working_edits(self):
        working = doc("Edited draft", "Changed too", "One", "Two")
        self.path.write_bytes(working)
        rows = service.scan(self.repo)
        selected = {tuple(r) for r in rows[0]["pending"] if r[4] in {"Edited draft", "Two"}}
        commit = service.record(self.repo, "Selected lines", service.signature(rows),
                                selected_lines={self.path.name: selected})
        blob = storage.load(service.manifest(commit)[self.path.name].content_hash)
        self.assertEqual([p.text for p in Document(BytesIO(blob)).paragraphs], ["Edited draft", "Keep", "Two"])
        self.assertEqual(self.path.read_bytes(), working)
        pending = service.scan(self.repo)[0]["pending"]
        self.assertEqual({r[4] for r in pending if r[1] == "Line"}, {"Changed too", "One"})

    def test_stash_rename_and_restore_with_unrelated_pending_document(self):
        renamed = self.path.rename(self.root / "Renamed.docx")
        other = self.root / "Other.docx"
        other.write_bytes(doc("Leave pending"))
        rows = service.scan(self.repo)
        working_copy.selected_changes(self.repo, {renamed.name}, service.signature(rows),
                                      self.baseline.pk, stash=True)
        self.assertEqual(self.path.read_bytes(), self.first)
        self.assertFalse(renamed.exists())
        stash = self.repo.stash_set.get()
        renamed.write_bytes(doc("Conflicting document"))
        with self.assertRaises(ValueError):
            working_copy.restore_stash(self.repo, stash.pk)
        renamed.unlink()
        working_copy.restore_stash(self.repo, stash.pk)
        self.assertFalse(self.path.exists())
        self.assertEqual(renamed.read_bytes(), self.first)
        self.assertTrue(other.exists())
        self.assertFalse(self.repo.stash_set.exists())

    def test_discard_selected_after_review(self):
        self.path.unlink()
        added = self.root / "New.docx"
        added.write_bytes(doc("New"))
        selected = {self.path.name, added.name}
        expected = service.signature(service.scan(self.repo))
        added.write_bytes(doc("Edited since review"))
        with self.assertRaises(ValueError):
            working_copy.selected_changes(self.repo, selected, expected, self.baseline.pk)
        expected = service.signature(service.scan(self.repo))
        working_copy.selected_changes(self.repo, selected, expected, self.baseline.pk)
        self.assertEqual(self.path.read_bytes(), self.first)
        self.assertFalse(added.exists())
        self.assertEqual(service.scan(self.repo), [])

    def test_revert_older_commit_preserves_later_changes(self):
        self.path.write_bytes(doc("Edited"))
        target = service.record(self.repo, "Edit draft")
        other = self.root / "Other.docx"
        other.write_bytes(doc("New"))
        latest = service.record(self.repo, "Add other document")
        reversal = working_copy.revert(self.repo, target.pk)
        self.assertEqual(reversal.parent_commit, latest)
        self.assertEqual(self.path.read_bytes(), self.first)
        self.assertTrue(other.exists())
        self.assertEqual(service.scan(self.repo), [])

    def test_modify_commit_compare_and_restore(self):
        self.path.write_bytes(doc("Revised", "Keep", "Appendix"))
        rows = service.scan(self.repo)
        self.assertEqual(rows[0]["status"], "Modified")
        self.assertEqual([x[0] for x in rows[0]["pending"] if x[1] != 'Package part'], ["Modified", "Added"])
        c = service.record(self.repo, "Revise draft", service.signature(rows))
        self.assertEqual(c.parent_commit,self.baseline)
        self.assertEqual(service.compare_commits(self.baseline,c)[0]["pending"],rows[0]["pending"])
        current = self.path.read_bytes()
        restored = service.restore(self.baseline,self.path.name)
        if os.name == "nt":
            self.assertEqual(self.path.read_bytes(), current)
            self.assertEqual(restored.read_bytes(), self.first)
        else:
            self.assertEqual(self.path.read_bytes(),self.first)
            self.assertEqual(service.scan(self.repo)[0]["status"],"Modified")
        self.assertEqual(list(self.repo.commit_set.order_by("id")), [self.baseline,c])

    def test_add_delete_and_restore_absent(self):
        self.path.unlink()
        (self.root/"Other.DOCX").write_bytes(doc("New"))
        self.assertEqual([r["status"] for r in service.scan(self.repo)],["Deleted","Untracked"])
        c = service.record(self.repo,"Replace report")
        self.assertEqual(c.commitfile_set.get(file__file_path="Other.DOCX").change_type,"Added")
        service.restore(self.baseline,self.path.name)
        self.assertEqual(self.path.read_bytes(),self.first)

    def test_rename_and_duplicate_bytes(self):
        self.path.rename(self.root/"Renamed.docx")
        rows = service.scan(self.repo)
        self.assertEqual([(r["status"],r["previous_path"]) for r in rows],[("Renamed","Example.docx")])
        c = service.record(self.repo,"Rename")
        self.assertEqual(set(service.manifest(c)),{"Renamed.docx"})
        self.assertEqual(service.manifest(c)["Renamed.docx"].snapshot_path,
                         service.manifest(self.baseline)["Example.docx"].snapshot_path)

    def test_watchdog_atomic_save_and_duplicate_events(self):
        notified = threading.Event()
        watcher = observe(self.root,notified.set)
        try:
            (self.root/"~$Example.docx").write_bytes(b"lock")
            temp = self.root/"office.tmp"
            temp.write_bytes(doc("Atomic save"))
            os.replace(temp,self.path)
            self.assertTrue(notified.wait(5))
            rows = service.scan(self.repo)
            self.assertEqual(rows,service.scan(self.repo))
            self.assertEqual(len(rows),1)
            self.assertEqual(self.repo.commit_set.count(),1)
        finally:
            watcher.stop()
            watcher.join()

    def test_restart(self):
        self.path.write_bytes(doc("While closed"))
        code = ("import django; django.setup(); from folio.service import Repository,scan;"
                f"r=Repository.objects.get(pk={self.repo.pk}); assert r.commit_set.count()==1;"
                "assert scan(r)[0]['status']=='Modified'")
        env = os.environ.copy()
        env["DJANGO_SETTINGS_MODULE"] = "folio.settings"
        env["FOLIO_DATABASE_PATH"] = str(connections["default"].settings_dict["NAME"])
        subprocess.run([sys.executable, "-c", code], check=True, env=env)

    def test_incomplete_save_and_stale_review(self):
        self.path.write_bytes(b"Partial")
        with self.assertRaises(BadZipFile):
            service.scan(self.repo)
        self.path.write_bytes(doc("Valid save"))
        with self.assertRaisesRegex(ValueError,"Review"):
            service.record(self.repo,"Outdated",[])
        self.assertEqual(self.repo.commit_set.count(),1)

    def test_dirty_restore(self):
        pending = doc("Uncommitted")
        self.path.write_bytes(pending)
        with self.assertRaisesRegex(ValueError,"pending edits"):
            service.restore(self.baseline,self.path.name)
        self.assertEqual(self.path.read_bytes(),pending)

    @staticmethod
    def _mock_exchange(source, destination, flags):
        # Portable test double for Linux renameat2(RENAME_EXCHANGE). Native
        # Linux acceptance must exercise the real syscall and filesystem.
        intermediary = source.with_name(source.name + ".swap")
        os.rename(source, intermediary)
        os.rename(destination, source)
        os.rename(intermediary, destination)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._sync_file")
    @mock.patch("folio.service._renameat2")
    def test_posix_exchange_restores_exact_bytes(self, exchange, _sync_file, _sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        exchange.side_effect = self._mock_exchange
        _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(storage.digest(target.read_bytes()), storage.digest(desired))
        self.assertFalse(temp.exists())
        recovery = target.with_name(".folio-recovery-test.pending")
        self.assertEqual(recovery.read_bytes(), current)
        exchange.assert_called_once_with(temp, target, 2)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._sync_file")
    @mock.patch("folio.service._renameat2")
    def test_posix_exchange_detects_writer_before_exchange_and_restores_it(self, exchange, _sync_file, _sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        desired, concurrent = b"older snapshot bytes", b"concurrent user bytes"
        target.write_bytes(concurrent)
        temp.write_bytes(desired)
        exchange.side_effect = self._mock_exchange
        with self.assertRaisesRegex(OSError, "Concurrent document changes"):
            _replace_existing_posix(target, temp, storage.digest(b"expected old bytes"), storage.digest(desired))
        self.assertEqual(target.read_bytes(), concurrent)
        self.assertEqual(temp.read_bytes(), desired)
        self.assertEqual(exchange.call_count, 2)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._sync_file")
    @mock.patch("folio.service._renameat2")
    def test_posix_exchange_detects_writer_during_exchange_and_keeps_both_versions(self, exchange, _sync_file, _sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        def exchange_then_write(source, destination, flags):
            self._mock_exchange(source, destination, flags)
            destination.write_bytes(b"concurrent writer during replacement")
        exchange.side_effect = exchange_then_write
        with self.assertRaisesRegex(OSError, "changed during replacement"):
            _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), b"concurrent writer during replacement")
        self.assertEqual(temp.read_bytes(), current)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._renameat2")
    def test_posix_replace_failure_keeps_original_and_temp(self, rename, _sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        rename.side_effect = PermissionError("read-only directory")
        with self.assertRaises(PermissionError):
            _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), current)
        self.assertEqual(temp.read_bytes(), desired)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._create_hard_link")
    def test_absent_install_does_not_overwrite_concurrent_creator(self, link, _sync_directory):
        from folio.service import _install_absent

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        temp.write_bytes(b"restored bytes")
        def concurrent_create(source, destination):
            destination.write_bytes(b"concurrent creator")
            raise FileExistsError(str(destination))
        link.side_effect = concurrent_create
        with self.assertRaises(FileExistsError):
            _install_absent(temp, target, storage.digest(b"restored bytes"))
        self.assertEqual(target.read_bytes(), b"concurrent creator")
        self.assertEqual(temp.read_bytes(), b"restored bytes")

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._sync_file")
    @mock.patch("folio.service._renameat2")
    def test_posix_interruption_after_exchange_keeps_displaced_document(self, exchange, _sync_file, sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-interrupted.pending"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        exchange.side_effect = self._mock_exchange
        sync_directory.side_effect = OSError("simulated power interruption after exchange")
        with self.assertRaisesRegex(OSError, "power interruption"):
            _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), desired)
        self.assertEqual(temp.read_bytes(), current)

    @mock.patch("folio.service._sync_directory")
    @mock.patch("folio.service._sync_file")
    @mock.patch("folio.service._renameat2")
    def test_posix_destination_exists_at_exchange_boundary(self, exchange, _sync_file, _sync_directory):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"current", b"desired"
        target.write_bytes(current)
        temp.write_bytes(desired)
        def observe_exchange(source, destination, flags):
            self.assertTrue(destination.exists())
            self.assertEqual(destination.read_bytes(), current)
            self._mock_exchange(source, destination, flags)
            self.assertTrue(destination.exists())
            self.assertEqual(destination.read_bytes(), desired)
        exchange.side_effect = observe_exchange
        _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertTrue(target.exists())

    def test_posix_permission_denial_is_fail_closed(self):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"current", b"desired"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with mock.patch("folio.service._sync_file", side_effect=PermissionError("permission denied")):
            with self.assertRaises(PermissionError):
                _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), current)
        self.assertEqual(temp.read_bytes(), desired)

    @skipUnless(sys.platform.startswith("linux"), "Linux mount information is platform-specific")
    def test_linux_remote_mount_is_rejected_before_restore_mutation(self):
        from folio.service import _ensure_local_filesystem

        mountinfo = "36 25 0:32 / /mnt/docver rw,relatime - nfs4 server:/share rw\n"
        with mock.patch("folio.service.Path.read_text", return_value=mountinfo):
            with self.assertRaisesRegex(OSError, "not qualified on filesystem type nfs4"):
                _ensure_local_filesystem(Path("/mnt/docver/repository"))

    @skipUnless(sys.platform.startswith("linux"), "Linux file metadata is platform-specific")
    def test_linux_restore_preserves_mode_owner_group_and_xattrs(self):
        root = self.root / "metadata-repository"
        root.mkdir()
        path = root / "Document.docx"
        path.write_bytes(doc("Original metadata document"))
        path.chmod(0o640)
        attr = "user.docver_restore_test"
        try:
            os.setxattr(path, attr, b"preserve-me")
        except OSError:
            attr = None
        repository = service.initialize(root)
        baseline = repository.commit_set.get()
        ownership = (path.stat().st_uid, path.stat().st_gid)
        path.write_bytes(doc("Current metadata document"))
        service.record(repository, "Current metadata head")
        service.restore(baseline, path.name)
        metadata = path.stat()
        self.assertEqual(stat.S_IMODE(metadata.st_mode), 0o640)
        self.assertEqual((metadata.st_uid, metadata.st_gid), ownership)
        if attr:
            self.assertEqual(os.getxattr(path, attr), b"preserve-me")

    @skipUnless(sys.platform.startswith("linux"), "native Linux renameat2 is required")
    def test_linux_native_exchange_keeps_destination_present_and_hashes_exact(self):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-native.pending"
        current, desired = b"current native bytes", b"exact older bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        observed_missing = threading.Event()
        stop = threading.Event()

        def watch_destination():
            while not stop.is_set():
                if not target.exists():
                    observed_missing.set()
                    return

        watcher = threading.Thread(target=watch_destination)
        watcher.start()
        try:
            _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        finally:
            stop.set()
            watcher.join(timeout=2)
        self.assertFalse(observed_missing.is_set())
        self.assertEqual(storage.digest(target.read_bytes()), storage.digest(desired))

    @skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                "native Linux permission test needs an unprivileged user")
    def test_linux_native_directory_permission_denial_preserves_both_files(self):
        from folio.service import _replace_existing_posix

        folder = self.root / "read-only-dir"
        folder.mkdir()
        target, temp = folder / "document.docx", folder / ".folio-restore-native.pending"
        current, desired = b"current native bytes", b"older native bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        folder.chmod(0o555)
        try:
            with self.assertRaises(PermissionError):
                _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
            self.assertEqual(target.read_bytes(), current)
            self.assertEqual(temp.read_bytes(), desired)
        finally:
            folder.chmod(0o755)

    @skipUnless(sys.platform.startswith("linux"), "native Linux renameat2 is required")
    def test_linux_interruption_after_exchange_leaves_recoverable_displaced_file(self):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-interrupted.pending"
        current, desired = b"current native bytes", b"older native bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with mock.patch("folio.service._sync_directory", side_effect=[None, OSError("injected interruption")]):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), desired)
        self.assertEqual(temp.read_bytes(), current)

    @skipUnless(sys.platform.startswith("linux"), "native Linux link behavior is required")
    def test_linux_absent_install_race_never_overwrites_concurrent_creator(self):
        from folio.service import _install_absent

        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-native.pending"
        temp.write_bytes(b"restored bytes")
        real_link = os.link
        def concurrent_create(source, destination):
            destination.write_bytes(b"concurrent creator")
            return real_link(source, destination)
        with mock.patch("folio.service.os.link", side_effect=concurrent_create):
            with self.assertRaises(FileExistsError):
                _install_absent(temp, target, storage.digest(b"restored bytes"))
        self.assertEqual(target.read_bytes(), b"concurrent creator")
        self.assertEqual(temp.read_bytes(), b"restored bytes")

    @skipUnless(os.name == "nt", "Windows file locking is platform-specific")
    def test_locked_windows_restore_fails_without_losing_current_bytes(self):
        import msvcrt
        from folio.service import _replace_existing_windows

        target = self.root / "restore-target"
        temp = self.root / "restore-temp"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with target.open("r+b") as locked:
            msvcrt.locking(locked.fileno(), msvcrt.LK_NBLCK, len(current))
            try:
                with self.assertRaises(OSError):
                    _replace_existing_windows(target, temp, storage.digest(current), storage.digest(desired))
            finally:
                locked.seek(0)
                msvcrt.locking(locked.fileno(), msvcrt.LK_UNLCK, len(current))
        self.assertEqual(target.read_bytes(), current)

    @skipUnless(os.name == "nt" and ICACLS.is_file() and WHOAMI.is_file(), "Windows ACL tools are required")
    def test_windows_acl_denial_fails_without_replacing_destination(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"current bytes", b"desired bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        identity = next(csv.reader(subprocess.check_output(
            [str(WHOAMI), "/user", "/fo", "csv", "/nh"], text=True, encoding="utf-8").splitlines()))
        sid = identity[-1]
        deny = subprocess.run([str(ICACLS), str(target), "/deny", f"*{sid}:(D)"],
                              capture_output=True, text=True)
        if deny.returncode:
            self.skipTest("Current Windows account cannot set a temporary deny ACL: " + deny.stderr.strip())
        try:
            with self.assertRaises(OSError):
                service._replace_existing_windows(target, temp, storage.digest(current), storage.digest(desired))
        finally:
            subprocess.run([str(ICACLS), str(target), "/remove:d", f"*{sid}"],
                           capture_output=True, text=True)
        self.assertEqual(target.read_bytes(), current)

    @skipUnless(os.name == "nt" and ICACLS.is_file(), "Windows icacls is required")
    def test_windows_restore_preserves_explicit_file_acl(self):
        self.path.write_bytes(doc("Current ACL document"))
        service.record(self.repo, "Current ACL head")
        sid = "S-1-5-32-546"  # Builtin Guests; no membership or login is required.
        grant = subprocess.run([str(ICACLS), str(self.path), "/grant", f"*{sid}:(R)"],
                               capture_output=True, text=True)
        if grant.returncode:
            self.skipTest("Could not set a disposable explicit ACL on the test document")
        restored = service.restore(self.baseline, self.path.name)
        acl = subprocess.check_output([str(ICACLS), str(restored)], text=True, encoding="utf-8")
        # icacls renders this well-known SID as its localized account name.
        self.assertRegex(acl, r"BUILTIN\\Guests:\(R\)")

    @skipUnless(os.name == "nt", "Windows handle-based rename is platform-specific")
    def test_windows_concurrent_writer_before_replace_is_restored_to_destination(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        expected, concurrent, desired = b"expected head", b"concurrent edit", b"older snapshot"
        target.write_bytes(concurrent)
        temp.write_bytes(desired)
        with self.assertRaisesRegex(OSError, "In-place Windows replacement is disabled"):
            service._replace_existing_windows(target, temp, storage.digest(expected), storage.digest(desired))
        self.assertEqual(target.read_bytes(), concurrent)
        self.assertEqual(temp.read_bytes(), desired)
        self.assertFalse(list(self.root.glob(".folio-recovery-*.pending")))

    @skipUnless(os.name == "nt", "Windows handle-based rename is platform-specific")
    def test_windows_delete_recreate_at_replacement_boundary_keeps_both_files(self):
        self.path.write_bytes(doc("Current committed document"))
        service.record(self.repo, "Current Windows document")
        concurrent = doc("Concurrent replacement at former rename boundary")
        real_link = service._create_hard_link
        def recreate_at_install(source, destination):
            if "(restored " in Path(destination).name:
                self.path.unlink()
                self.path.write_bytes(concurrent)
            real_link(source, destination)
        with mock.patch("folio.service._create_hard_link", side_effect=recreate_at_install):
            restored = service.restore(self.baseline, self.path.name)
        self.assertEqual(self.path.read_bytes(), concurrent)
        self.assertEqual(restored.read_bytes(), self.first)
        self.assertNotEqual(restored, self.path)

    def test_restore_copy_collision_after_name_selection_preserves_concurrent_file(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-race.pending"
        current, desired, concurrent = b"current", b"desired", b"new document"
        target.write_bytes(current)
        temp.write_bytes(desired)

        def concurrent_create(source, destination):
            Path(destination).write_bytes(concurrent)
            raise FileExistsError(str(destination))

        with mock.patch("folio.service._windows_restore_copy_path", return_value=target.with_name("restore-target (restored race)")), \
             mock.patch("folio.service._create_hard_link", side_effect=concurrent_create):
            with self.assertRaises(FileExistsError):
                service._restore_as_copy_windows(target, temp, storage.digest(desired))
        self.assertEqual(target.read_bytes(), current)
        self.assertEqual((target.parent / "restore-target (restored race)").read_bytes(), concurrent)
        self.assertEqual(temp.read_bytes(), desired)

    def test_restore_copy_detects_delete_recreate_after_hard_link_and_keeps_pending_bytes(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-race.pending"
        target.write_bytes(b"current")
        temp.write_bytes(b"desired")
        destination = target.with_name("restore-target (restored race)")
        real_link = service._create_hard_link

        def recreate_after_link(source, dest):
            real_link(source, dest)
            Path(dest).unlink()
            Path(dest).write_bytes(b"concurrent document")

        with mock.patch("folio.service._windows_restore_copy_path", return_value=destination), \
             mock.patch("folio.service._create_hard_link", side_effect=recreate_after_link):
            with self.assertRaisesRegex(OSError, "changed during installation"):
                service._restore_as_copy_windows(target, temp, storage.digest(b"desired"))
        self.assertEqual(target.read_bytes(), b"current")
        self.assertEqual(destination.read_bytes(), b"concurrent document")
        self.assertEqual(temp.read_bytes(), b"desired")

    @skipUnless(os.name == "nt", "Windows handle-based rename is platform-specific")
    def test_windows_in_place_replace_fails_closed_without_touching_files(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"current", b"desired"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with self.assertRaisesRegex(OSError, "In-place Windows replacement is disabled"):
            service._replace_existing_windows(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), current)
        self.assertEqual(temp.read_bytes(), desired)

    @skipUnless(os.name == "nt", "Windows handle-based rename is platform-specific")
    def test_windows_interruption_after_replace_keeps_recovery_copy(self):
        target = self.root / "restore-target"
        temp = self.root / ".folio-restore-test.pending"
        current, desired = b"current", b"desired"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with mock.patch("folio.service._sync_directory", side_effect=[None, OSError("injected interruption")]):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                service._restore_as_copy_windows(target, temp, storage.digest(desired))
        self.assertEqual(target.read_bytes(), current)
        restored = next(self.root.glob("restore-target (restored *)"))
        self.assertEqual(restored.read_bytes(), desired)
        self.assertFalse(temp.exists())

    def test_restore_interruption_keeps_recovery_manifest_and_displaced_bytes(self):
        self.path.write_bytes(doc("New committed version"))
        service.record(self.repo, "Commit current document")
        current = self.path.read_bytes()
        desired = self.first
        calls_before_post_replace_sync = [None, None] if os.name == "nt" else [None]
        calls_before_post_replace_sync.append(OSError("injected interruption after atomic replacement"))
        with mock.patch("folio.service._sync_directory", side_effect=calls_before_post_replace_sync):
            with self.assertRaisesRegex(OSError, "injected interruption"):
                service.restore(self.baseline, self.path.name)
        if os.name == "nt":
            self.assertEqual(self.path.read_bytes(), current)
        else:
            self.assertEqual(self.path.read_bytes(), desired)
        journals = list(self.root.glob(".folio-restore-*.journal"))
        self.assertEqual(len(journals), 1)
        record = json.loads(journals[0].read_text(encoding="utf-8"))
        self.assertEqual(record["target"], self.path.name)
        if os.name == "nt":
            recovery = self.root / record["restore_copy"]
            self.assertEqual(storage.digest(recovery.read_bytes()), storage.digest(desired))
            self.assertEqual(self.path.read_bytes(), current)
        else:
            recovery = self.root / record["pending"]
            if not recovery.exists():
                recovery = self.root / record["recovery"]
            self.assertEqual(storage.digest(recovery.read_bytes()), storage.digest(current))

    def test_child_process_termination_after_restore_keeps_journal_and_displaced_bytes(self):
        current = doc("Current committed bytes before process termination")
        self.path.write_bytes(current)
        service.record(self.repo, "Current document before child-process interruption")
        desired = self.first
        child = '''
import os, sys, django
os.environ["DJANGO_SETTINGS_MODULE"] = "folio.settings"
django.setup()
from folio import service
from folio.models import Commit
target = sys.argv[1]
commit = Commit.objects.get(pk=int(sys.argv[2]))
calls = 0
def interrupt(_directory):
    global calls
    calls += 1
    if (os.name == "nt" and calls == 3) or (os.name != "nt" and calls == 2):
        os._exit(73)
service._sync_directory = interrupt
service.restore(commit, os.path.basename(target))
'''
        result = subprocess.run([sys.executable, "-c", child, str(self.path), str(self.baseline.pk)],
                                cwd=Path(__file__).resolve().parents[1], timeout=30)
        self.assertEqual(result.returncode, 73)
        if os.name == "nt":
            self.assertEqual(self.path.read_bytes(), current)
        else:
            self.assertEqual(self.path.read_bytes(), desired)
        journals = list(self.root.glob(".folio-restore-*.journal"))
        self.assertEqual(len(journals), 1)
        record = json.loads(journals[0].read_text(encoding="utf-8"))
        self.assertEqual(record["target"], self.path.name)
        candidates = [self.root / name for name in record["recovery_candidates"]]
        existing = [candidate for candidate in candidates if candidate.exists()]
        self.assertTrue(existing)
        if os.name == "nt":
            self.assertIn(storage.digest(desired), [storage.digest(path.read_bytes()) for path in existing])
            self.assertEqual(self.path.read_bytes(), current)
        else:
            self.assertIn(storage.digest(current), [storage.digest(path.read_bytes()) for path in existing])

    @skipUnless(os.name == "nt", "Windows handle-based rename is platform-specific")
    def test_windows_destination_remains_present_during_repeated_restore_copies(self):
        target = self.root / "restore-target"
        current = b"version zero"
        target.write_bytes(current)
        missing = threading.Event()
        stop = threading.Event()
        def watch():
            while not stop.is_set():
                if not target.exists():
                    missing.set()
                    return
        watcher = threading.Thread(target=watch)
        watcher.start()
        try:
            for index in range(20):
                desired = f"version {index + 1}".encode()
                temp = self.root / f".folio-restore-{index}.pending"
                temp.write_bytes(desired)
                service._restore_as_copy_windows(target, temp, storage.digest(desired))
                current = desired
        finally:
            stop.set()
            watcher.join(timeout=2)
        self.assertFalse(missing.is_set())
        self.assertEqual(target.read_bytes(), b"version zero")

    def test_restore_docx_xlsx_and_pptx_exact_bytes(self):
        from openpyxl import Workbook, load_workbook
        from pptx import Presentation
        from pptx.util import Inches

        root = self.root / "office-formats"
        root.mkdir()
        word_path = root / "One.docx"
        word_path.write_bytes(doc("Original Word"))
        workbook = Workbook()
        workbook.active["A1"] = "Original Excel"
        excel_path = root / "Two.xlsx"
        workbook.save(excel_path)
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = "Original PowerPoint"
        ppt_path = root / "Three.pptx"
        presentation.save(ppt_path)
        originals = {path: path.read_bytes() for path in (word_path, excel_path, ppt_path)}
        repository = service.initialize(root)
        baseline = repository.commit_set.get()

        changed_word = doc("Modified Word")
        word_path.write_bytes(changed_word)
        workbook = load_workbook(excel_path)
        workbook.active["A1"] = "Modified Excel"
        workbook.save(excel_path)
        presentation = Presentation(ppt_path)
        presentation.slides[0].shapes[-1].text_frame.text = "Modified PowerPoint"
        presentation.save(ppt_path)
        service.record(repository, "Modify all Office packages")

        for path in originals:
            with self.subTest(path=path.suffix):
                restored_path = service.restore(baseline, path.name)
                restored = restored_path.read_bytes()
                self.assertEqual(storage.digest(restored), storage.digest(originals[path]))
                self.assertEqual(restored, originals[path])
        self.assertFalse(list(root.glob(".folio-restore-*.pending")))
        if os.name == "nt":
            self.assertEqual(len(list(root.glob("* (restored *).*"))), 3)
            self.assertFalse(list(root.glob(".folio-recovery-*.pending")))
            self.assertFalse(list(root.glob(".folio-restore-*.journal")))
        else:
            self.assertEqual(len(list(root.glob(".folio-recovery-*.pending"))), 3)
            self.assertEqual(len(list(root.glob(".folio-restore-*.journal"))), 3)

    def test_line_move_and_delete(self):
        rows = compare(doc("A","B","C","Drop"),doc("B","C","A"))
        self.assertCountEqual([r[0] for r in rows], ["Moved","Deleted"])

    def test_manual_breaks_and_legacy_pending_changes(self):
        self.path.write_bytes(doc("Draft\n\nBefore\n", "Keep"))
        before = service.record(self.repo, "Multiline draft")
        self.path.write_bytes(doc("Draft\n\nAfter\n", "Keep"))
        expected = [["Modified", "Line", "3 → 3", "Before", "After"]]
        self.assertEqual([r for r in service.scan(self.repo)[0]["pending"] if r[1] != 'Package part'], expected)
        self.repo.trackedfile_set.update(pending=[["Modified", "Paragraph", "1 → 1",
                                                   "Draft\n\nBefore\n", "Draft\n\nAfter\n"]])
        self.assertEqual([r for r in service.scan(self.repo)[0]["pending"] if r[1] != 'Package part'], expected)
        after = service.record(self.repo, "Edit third line")
        self.assertEqual([r for r in service.compare_commits(before, after)[0]["pending"] if r[1] != 'Package part'], expected)

    def test_corrupt_snapshot_refuses_restore(self):
        self.path.write_bytes(doc("Committed revision"))
        service.record(self.repo, "Update")
        snap = service.manifest(self.baseline)[self.path.name]
        blob = storage.blob_path(snap.content_hash)
        before = self.path.read_bytes()
        try:
            blob.write_bytes(b"damaged storage object")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                service.restore(self.baseline, self.path.name)
            self.assertEqual(self.path.read_bytes(), before)
        finally:
            blob.write_bytes(self.first)

    def test_table_and_image(self):
        import base64
        document = Document(BytesIO(self.first))
        table = document.add_table(rows=1, cols=1)
        table.cell(0,0).text = "Annual total"
        picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jkYoAAAAASUVORK5CYII=")
        document.add_picture(BytesIO(picture))
        document.save(self.path)
        rows = service.scan(self.repo)[0]["pending"]
        self.assertCountEqual([(r[0],r[1]) for r in rows if r[1] != 'Package part'],
                              [("Added","Table cell"),("Added","Image"),("Added","Line")])
