import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import skipUnless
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
from folio.monitor import observe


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
        service.restore(self.baseline,self.path.name)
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

    def test_posix_restore_replaces_expected_bytes_and_verifies_hash(self):
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / "restore-temp"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(storage.digest(target.read_bytes()), storage.digest(desired))
        self.assertFalse(temp.exists())
        self.assertFalse(list(self.root.glob(".folio-*.backup")))

    def test_posix_restore_does_not_overwrite_concurrent_creator(self):
        from unittest.mock import patch
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / "restore-temp"
        current, desired, concurrent = b"committed current bytes", b"older snapshot bytes", b"concurrent user bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        real_link = os.link

        def concurrent_link(source, destination):
            if Path(source) == temp and Path(destination) == target:
                target.write_bytes(concurrent)
            return real_link(source, destination)

        with patch("folio.service.os.link", side_effect=concurrent_link):
            with self.assertRaisesRegex(OSError, "concurrent file"):
                _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        self.assertEqual(target.read_bytes(), concurrent)
        backups = list(self.root.glob(".folio-*.backup"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), current)

    def test_posix_restore_permission_failure_keeps_recovery_copy(self):
        from unittest.mock import patch
        from folio.service import _replace_existing_posix

        target = self.root / "restore-target"
        temp = self.root / "restore-temp"
        current, desired = b"committed current bytes", b"older snapshot bytes"
        target.write_bytes(current)
        temp.write_bytes(desired)
        with patch("folio.service.os.link", side_effect=PermissionError("read-only directory")):
            with self.assertRaisesRegex(OSError, "previous bytes are in"):
                _replace_existing_posix(target, temp, storage.digest(current), storage.digest(desired))
        backups = list(self.root.glob(".folio-*.backup"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), current)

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
