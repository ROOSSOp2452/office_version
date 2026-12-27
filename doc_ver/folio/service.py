import os
import json
import re
import stat
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.db import transaction

from . import storage
from .office_diff import compare_for_storage as compare_file
from .line_staging import stage_lines
from .models import Branch, Commit, CommitFile, DocumentChange, Repository, Snapshot, TrackedFile
from .monitor import inventory, stable_files


def current_branch(repo):
    branch, _ = Branch.objects.get_or_create(repository=repo, name=repo.active_branch,
        defaults={"head": repo.commit_set.last()})
    return branch


def manifest(commit):
    if commit is None:
        return {}
    return {e.file.file_path: e.snapshot for e in commit.commitfile_set.select_related("file", "snapshot")
            if e.snapshot_id}


def changes(repo):
    rows = list(repo.trackedfile_set.exclude(status="Unmodified").order_by("file_path").values(
        "file_path", "status", "current_hash", "previous_path", "pending"))
    base = manifest(current_branch(repo).head)
    for row in rows:
        snapshot = base.get(row["previous_path"] or row["file_path"])
        row["before_hash"] = snapshot.content_hash if snapshot else ""
    return rows


def storage_usage(repo, filename=None):
    sizes = Snapshot.objects.filter(file__repository=repo).values_list("file__file_path","content_hash")
    used = total = 0
    for path, digest in sizes:
        size = storage.blob_path(digest).stat().st_size
        total += size
        if path == filename:
            used += size
    return used, total


def signature(rows):
    return [(r["file_path"], r["status"], r["current_hash"], r["previous_path"]) for r in rows]


@transaction.atomic
def scan(repo):
    root = Path(repo.root_path)
    if not root.is_dir():
        raise FileNotFoundError(f"Repository folder unavailable: {root}")
    files = stable_files(root)
    head = manifest(current_branch(repo).head)
    tracked = {r.file_path: r for r in repo.trackedfile_set.all()}
    removed = defaultdict(list)
    added = defaultdict(list)
    current = {}
    new_diffs = {}
    for path, snap in head.items():
        if path not in files:
            removed[snap.content_hash].append(path)
    for path in files:
        data = (root / path).read_bytes()
        key = storage.digest(data)
        current[path] = key
        if path not in head:
            added[key].append(path)
        if path not in head or head[path].content_hash != key:
            cached = tracked.get(path)
            if not cached or cached.current_hash != key or not storage.blob_path(key).exists():
                old_snapshot = head.get(path)
                before = storage.load(old_snapshot.content_hash) if old_snapshot else None
                new_diffs[path] = compare_file(path, before, data)
                storage.store(data)
    if inventory(root) != files:
        raise OSError("Files changed during the scan. Refreshing again shortly.")
    renames = {paths[0]: removed[key][0] for key, paths in added.items()
               if len(paths) == len(removed[key]) == 1}
    for path in head.keys() | current.keys():
        key = current.get(path, "")
        previous = renames.get(path, "")
        old = head.get(previous or path)
        old_key = old.content_hash if old else ""
        state = ("Renamed" if previous else "Deleted" if not key else "Untracked" if not old else
                 "Unmodified" if key == old_key else "Modified")
        row = tracked.get(path)
        if row and (row.status, row.current_hash, row.previous_path) == (state, key, previous):
            # Refresh cached text comparisons produced by the paragraph-based app.
            legacy_excel = path.lower().endswith(".xlsx") and any(
                change[1] == "Package part" and change[2].startswith(("xl/worksheets/", "xl/styles", "xl/sharedStrings"))
                for change in row.pending)
            if not legacy_excel and not any(change[1] == "Paragraph" for change in row.pending):
                continue
        diff = []
        if key != old_key:
            diff = new_diffs.get(path)
            if diff is None:
                diff = compare_file(path, storage.load(old_key) if old_key else None,
                               storage.load(key) if key else None)
        TrackedFile.objects.update_or_create(repository=repo, file_path=path, defaults={
            "file_name": Path(path).name, "current_hash": key, "status": state,
            "previous_path": previous, "pending": diff})
    stale = tracked.keys() - head.keys() - current.keys()
    for path in stale:
        # Keep historical file identities available to old commits.
        tracked[path].status = "Unmodified"
        tracked[path].current_hash = ""
        tracked[path].pending = []
        tracked[path].previous_path = ""
        tracked[path].save()
    renamed_from = set(renames.values())
    return [r for r in changes(repo) if r["file_path"] not in renamed_from]


@transaction.atomic
def record(repo, message, expected=None, baseline=False, selected=None, description='', merge_parent=None,
           expected_files=None, selected_lines=None, author_name='', author_email=''):
    if len(author_name) > 200 or len(author_email) > 254:
        raise ValueError("Commit author exceeds permitted limits.")
    if len(message.strip()) > 240 or len(description)>8192:
        raise ValueError("Use up to 240 characters for the summary and 8192 for the description.")
    if not message.strip():
        raise ValueError("Enter a commit message.")
    rows = scan(repo)
    if expected_files is not None:
        actual = dict(repo.trackedfile_set.exclude(current_hash="").values_list("file_path","current_hash"))
        if actual != expected_files:
            raise ValueError("Working documents changed during the merge. Review the working copy.")
    if expected is not None and signature(rows) != expected:
        raise ValueError("The working files changed. Review the refreshed changes before committing.")
    if not rows and not baseline and not merge_parent:
        raise ValueError("There are no pending changes.")
    branch = current_branch(repo)
    parent = branch.head
    paths = {r["file_path"] for r in rows}
    selected = paths if selected is None else set(selected)
    if not selected.issubset(paths) or (rows and not selected):
        raise ValueError("Select at least one reviewed document.")
    selected.update(r["previous_path"] for r in rows if r["file_path"] in selected and r["previous_path"])
    old = manifest(parent)
    selected_lines = selected_lines or {}
    if not selected_lines.keys() <= selected:
        raise ValueError("Select the documents containing the reviewed lines.")
    commit = Commit.objects.create(repository=repo, commit_message=message.strip(), parent_commit=parent, description=description, merge_parent=merge_parent,
                                   author_name=author_name, author_email=author_email)
    for file in repo.trackedfile_set.all():
        snap = old.get(file.file_path)
        if file.file_path not in selected:
            if snap:
                CommitFile.objects.create(commit=commit, file=file, snapshot=snap, change_type="Unmodified")
            continue
        if file.status == "Unmodified" and not snap:
            continue
        if file.file_path in selected_lines:
            if file.status not in ("Modified", "Untracked", "Deleted") or not file.file_path.lower().endswith((".docx", ".xlsx", ".xlsm")):
                raise ValueError("Select the whole file for this type of change.")
            before = storage.load(snap.content_hash) if snap else None
            if file.file_path.lower().endswith((".xlsx", ".xlsm")):
                from .excel import select
                staged = select(before, storage.load(file.current_hash) if file.current_hash else None,
                                selected_lines[file.file_path])
            else:
                staged = stage_lines(before, file.pending, selected_lines[file.file_path])
            if staged is None:
                raise ValueError("Select the entire file to delete a workbook.")
            file.current_hash = storage.store(staged)
            if file.status == "Deleted":
                file.status = "Modified"
            file.pending = compare_file(file.file_path, before, staged)
            file.save(update_fields=["current_hash"])
        if file.current_hash and (not snap or snap.content_hash != file.current_hash):
            size = len(storage.load(file.current_hash))
            used, total = storage_usage(repo, file.file_path)
            if used + size > 10 * 1024**2 or total + size > 20 * 1024**2:
                raise ValueError("Document (10 MiB) or repository (20 MiB) history limit exceeded.")
            snap = Snapshot.objects.create(file=file, snapshot_path=str(storage.blob_path(file.current_hash)),
                                           content_hash=file.current_hash)
        if not file.current_hash:
            snap = None
        entry = CommitFile.objects.create(commit=commit, file=file, snapshot=snap,
                                          previous_path=file.previous_path,
                                          change_type="Added" if file.status == "Untracked" else file.status)
        DocumentChange.objects.bulk_create([
            DocumentChange(entry=entry, snapshot=snap, change_type=a, element_type=k,
                           element_location=loc, old_content=x, new_content=y)
            for a,k,loc,x,y in file.pending])
    branch.head = commit
    branch.save(update_fields=["head"])
    repo.trackedfile_set.filter(file_path__in=selected).update(status="Unmodified", pending=[], previous_path="")
    return commit


@transaction.atomic
def initialize(folder):
    root = Path(folder).resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(settings.DATA) or settings.DATA.is_relative_to(root):
        raise ValueError("Choose a document folder separate from the history store.")
    for repo in Repository.objects.all():
        if Path(repo.root_path) == root:
            return repo
    repo = Repository.objects.create(root_path=str(root), name=root.name or str(root))
    record(repo, "Initial baseline", baseline=True)
    return repo


def compare_commits(left, right):
    if left.repository_id != right.repository_id:
        raise ValueError("Select commits in the same repository.")
    a, b = manifest(left), manifest(right)
    rows = []
    for path in sorted(a.keys() | b.keys()):
        first = a[path].content_hash if path in a else ""
        last = b[path].content_hash if path in b else ""
        if first != last:
            state = "Modified" if first and last else "Added" if last else "Deleted"
            rows.append(dict(file_path=path, status=state, previous_path="", before_hash=first, current_hash=last,
                             pending=compare_file(path, storage.load(first) if first else None,
                                             storage.load(last) if last else None)))
    return rows


def restore(commit, path):
    snap = manifest(commit)[path]
    data = storage.load(snap.content_hash)
    root = Path(commit.repository.root_path)
    if not root.is_dir():
        raise FileNotFoundError(str(root))
    target = root / path
    if not target.resolve().is_relative_to(root) or target.is_symlink():
        raise ValueError("Cannot restore outside the repository.")
    head = manifest(current_branch(commit.repository).head).get(path)
    if target.exists():
        actual = storage.digest(target.read_bytes())
        if actual == snap.content_hash:
            return
        if not head or actual != head.content_hash:
            raise ValueError("Commit the pending edits to this document before restoring.")
    elif head:
        raise ValueError("Commit the pending deletion before restoring this file.")
    _ensure_local_filesystem(target.parent)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".folio-restore-", suffix=".pending", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if head:
            _preserve_existing_metadata(target, temp)
        journal = _write_restore_journal(path, target, temp, head.content_hash if head else None, snap.content_hash)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    completed = False
    try:
        if head:
            _replace_existing(target, temp, head.content_hash, snap.content_hash)
        else:
            _install_absent(temp, target, snap.content_hash)
        completed = True
    finally:
        # Platform helpers remove or relabel the temp only after a successful
        # operation. On failure, leave every candidate in place for recovery.
        if completed and not head:
            journal.unlink(missing_ok=True)
            _sync_directory(target.parent)


def _preserve_existing_metadata(target, temp):
    """Keep ownership, access permissions and ACLs when replacing a document."""
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("advapi32", use_last_error=True)
        get_security = kernel.GetFileSecurityW
        get_security.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p,
                                 ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        get_security.restype = ctypes.c_int
        set_security = kernel.SetFileSecurityW
        set_security.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p]
        set_security.restype = ctypes.c_int
        information = 0x4  # DACL; the replacement remains owned by the local user.
        needed = ctypes.c_uint32()
        get_security(str(target), information, None, 0, ctypes.byref(needed))
        if not needed.value:
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor = ctypes.create_string_buffer(needed.value)
        if not get_security(str(target), information, descriptor, needed.value, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not set_security(str(temp), information, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
        return
    if not sys.platform.startswith("linux"):
        raise OSError("Cannot preserve document permissions on this POSIX platform")
    existing = target.stat(follow_symlinks=False)
    temporary = temp.stat(follow_symlinks=False)
    if (existing.st_uid, existing.st_gid) != (temporary.st_uid, temporary.st_gid):
        os.chown(temp, existing.st_uid, existing.st_gid)
    os.chmod(temp, stat.S_IMODE(existing.st_mode))
    for name in os.listxattr(target, follow_symlinks=False):
        value = os.getxattr(target, name, follow_symlinks=False)
        os.setxattr(temp, name, value, follow_symlinks=False)


def _write_restore_journal(relative_path, target, temp, expected_current, desired):
    """Persist names and digests before changing the destination entry."""
    suffix = ".pending"
    identifier = temp.name[len(".folio-restore-"):-len(suffix)]
    journal = temp.with_name(f".folio-restore-{identifier}.journal")
    recovery = f".folio-recovery-{identifier}.pending"
    record = {"target": relative_path, "pending": temp.name, "recovery": recovery,
              "recovery_candidates": [temp.name, recovery],
              "expected_current": expected_current, "desired": desired}
    try:
        with journal.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        _sync_directory(target.parent)
    except BaseException:
        journal.unlink(missing_ok=True)
        raise
    return journal


def _ensure_local_filesystem(directory):
    """Reject known remote/shared filesystems whose rename durability is unqualified."""
    if os.name == "nt":
        import ctypes

        get_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        get_type.argtypes = [ctypes.c_wchar_p]
        get_type.restype = ctypes.c_uint32
        drive_type = get_type(str(Path(directory).anchor))
        if drive_type != 3:  # DRIVE_FIXED
            raise OSError("Atomic document restore requires a local fixed Windows volume")
        return
    if not sys.platform.startswith("linux"):
        raise OSError("Atomic document restore is supported only on Windows and Linux")
    try:
        mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    except OSError as error:
        raise OSError("Cannot establish local filesystem semantics for atomic restore") from error
    resolved = Path(directory).resolve()
    best = None
    for line in mountinfo.splitlines():
        before, separator, after = line.partition(" - ")
        fields = before.split()
        if not separator or len(fields) < 5:
            continue
        mountpoint_text = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), fields[4])
        mountpoint = Path(mountpoint_text)
        if resolved == mountpoint or mountpoint in resolved.parents:
            filesystem = after.split()[0] if after.split() else ""
            if best is None or len(str(mountpoint)) > best[0]:
                best = (len(str(mountpoint)), filesystem)
    if best is None:
        raise OSError("Cannot identify the filesystem containing the document")
    filesystem = best[1].lower()
    remote_or_shared = {
        "nfs", "nfs4", "cifs", "smb3", "9p", "afs", "ceph", "glusterfs",
        "davfs", "virtiofs", "vboxsf", "hgfs", "drvfs",
    }
    if filesystem in remote_or_shared or filesystem.startswith("fuse"):
        raise OSError(f"Atomic document restore is not qualified on filesystem type {filesystem}")


def _install_absent(temp, target, desired):
    """Install absent paths atomically, without replacing a concurrent creator."""
    _sync_file(temp)
    _create_hard_link(temp, target)
    _sync_directory(target.parent)
    if storage.digest(target.read_bytes()) != desired or storage.digest(temp.read_bytes()) != desired:
        raise OSError(f"Installed document failed SHA-256 verification; recovery bytes remain at {temp}")
    temp.unlink()
    _sync_directory(target.parent)


def _create_hard_link(source, destination):
    """Create a destination atomically only if it does not already exist."""
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create_link = kernel.CreateHardLinkW
        create_link.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p]
        create_link.restype = ctypes.c_int
        if not create_link(str(destination), str(source), None):
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.link(source, destination)


def _sync_file(path):
    """Flush file data before exchanging its directory entry."""
    if os.name == "nt":
        with Path(path).open("r+b") as stream:
            os.fsync(stream.fileno())
    else:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _sync_directory(directory):
    """Flush directory-entry changes; fail closed when the OS refuses."""
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                           ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        create.restype = ctypes.c_void_p
        handle = create(str(directory), 0x80000000 | 0x40000000, 0x1 | 0x2 | 0x4,
                        None, 3, 0x02000000, None)  # GENERIC_READ|WRITE, share all, OPEN_EXISTING, BACKUP_SEMANTICS
        invalid = ctypes.c_void_p(-1).value
        if handle in (None, invalid):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.FlushFileBuffers(ctypes.c_void_p(handle)):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    elif sys.platform.startswith("linux"):
        descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    else:
        raise OSError("Atomic restore requires a supported filesystem with directory synchronization")


def _renameat2(source, destination, flags):
    """Linux atomic rename primitive; deliberately has no non-atomic fallback."""
    if not sys.platform.startswith("linux"):
        raise OSError("Atomic restore requires Linux renameat2 on POSIX systems")
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, "renameat2", None)
    if function is None:
        raise OSError("Atomic restore requires libc renameat2 support")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    result = function(-100, os.fsencode(source), -100, os.fsencode(destination), flags)  # AT_FDCWD
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source), str(destination))


def _replace_existing_windows(target, temp, expected_current, desired):
    import ctypes

    identifier = temp.name[len(".folio-restore-"):-len(".pending")]
    backup = target.with_name(f".folio-recovery-{identifier}.pending")
    _sync_file(temp)
    _sync_file(target)
    # A hard link preserves the displaced inode without changing the target
    # name. If the filesystem cannot create one, fail before replacement.
    _create_hard_link(target, backup)
    _sync_directory(target.parent)
    # Detect a delete/recreate that happened while the recovery link was being
    # made. The link and current pathname must still name the same file before
    # replacement is attempted; otherwise leave both files untouched.
    if not _same_file(target, backup):
        raise OSError(f"Destination was replaced concurrently; the new document remains at {target} and the prior file is at {backup}")
    try:
        _rename_replace_windows(temp, target)
    except OSError:
        # Keep the link as a recovery copy when a locked file, ACL or filesystem
        # rejected the replacement. It is safer than guessing what raced.
        raise
    _sync_directory(target.parent)
    displaced = storage.digest(backup.read_bytes())
    installed = storage.digest(target.read_bytes())
    if displaced != expected_current:
        try:
            _create_hard_link(target, temp)
            _sync_directory(target.parent)
            _rename_replace_windows(backup, target)
            _sync_directory(target.parent)
        except OSError as error:
            raise OSError(f"Concurrent document content is preserved in {backup}; destination is {target}") from error
        raise OSError("Concurrent document changes were restored to the destination.")
    if installed != desired:
        raise OSError(f"The restored file changed during replacement; displaced bytes are in {backup}")
    # Keep the displaced inode reachable. An external writer can still hold a
    # writable handle to it after the path has been replaced and after hashing.
    # The journal maps this recovery name back to the document.


def _same_file(first, second):
    """Compare filesystem identity without relying on file contents alone."""
    a, b = Path(first).stat(), Path(second).stat()
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def cleanup_restore_artifacts(root):
    """Remove only an unapplied restore temp proven to duplicate history bytes.

    Displaced-file recovery links are deliberately retained: an old writable
    handle can still change their contents after restore returns.
    """
    root = Path(root).resolve(strict=True)
    removed = []
    for journal in root.rglob(".folio-restore-*.journal"):
        if journal.is_symlink():
            continue
        try:
            record = json.loads(journal.read_text(encoding="utf-8"))
            relative = Path(record["target"])
            pending_name = record["pending"]
            recovery_name = record["recovery"]
            expected = record["expected_current"]
            desired = record["desired"]
            if (relative.is_absolute() or ".." in relative.parts or
                    Path(pending_name).name != pending_name or
                    not pending_name.startswith(".folio-restore-") or
                    not pending_name.endswith(".pending") or
                    Path(recovery_name).name != recovery_name or
                    not recovery_name.startswith(".folio-recovery-") or
                    not recovery_name.endswith(".pending") or
                    not isinstance(desired, str) or len(desired) != 64):
                continue
            target = root / relative
            pending = journal.parent / pending_name
            if (not target.resolve().is_relative_to(root) or target.is_symlink() or
                    not pending.resolve().is_relative_to(root) or pending.is_symlink() or
                    not pending.is_file() or not target.is_file()):
                continue
            target_hash = storage.digest(target.read_bytes())
            pending_hash = storage.digest(pending.read_bytes())
            if target_hash == expected and pending_hash == desired:
                pending.unlink()
                _sync_directory(pending.parent)
                removed.append(pending)
                recovery = journal.parent / recovery_name
                if not recovery.exists() and not recovery.is_symlink():
                    journal.unlink()
                    _sync_directory(journal.parent)
        except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError):
            continue
    return removed


def _rename_replace_windows(source, destination):
    """Atomically rename a same-directory file handle over an existing path."""
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                       ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    create.restype = ctypes.c_void_p
    handle = create(str(source), 0x80000000 | 0x40000000 | 0x00010000,
                    0x1 | 0x2 | 0x4, None, 3, 0x80, None)  # GENERIC_READ|WRITE|DELETE
    invalid = ctypes.c_void_p(-1).value
    if handle in (None, invalid):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        name = str(destination).encode("utf-16-le") + b"\0\0"
        class RenameInfoEx(ctypes.Structure):
            _fields_ = [("Flags", ctypes.c_uint32), ("RootDirectory", ctypes.c_void_p),
                        ("FileNameLength", ctypes.c_uint32), ("FileName", ctypes.c_wchar * 1)]
        offset = RenameInfoEx.FileName.offset
        buffer = ctypes.create_string_buffer(offset + len(name))
        info = ctypes.cast(buffer, ctypes.POINTER(RenameInfoEx)).contents
        info.Flags = 0x1  # FILE_RENAME_FLAG_REPLACE_IF_EXISTS
        info.RootDirectory = None
        info.FileNameLength = len(name) - 2
        ctypes.memmove(ctypes.addressof(buffer) + offset, name, len(name))
        rename = kernel.SetFileInformationByHandle
        rename.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        rename.restype = ctypes.c_int
        if not rename(ctypes.c_void_p(handle), 22, ctypes.byref(buffer), offset + len(name)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _replace_existing_posix(target, temp, expected_current, desired):
    _sync_file(temp)
    _sync_file(target)
    _renameat2(temp, target, 2)  # RENAME_EXCHANGE: both names remain present throughout.
    _sync_directory(target.parent)
    displaced = storage.digest(temp.read_bytes())
    installed = storage.digest(target.read_bytes())
    if displaced != expected_current:
        try:
            _renameat2(temp, target, 2)
            _sync_directory(target.parent)
        except OSError as error:
            if temp.exists():
                raise OSError(f"Concurrent document content is preserved at {target}; recovery copy: {temp}") from error
            raise OSError(f"Concurrent document content is preserved at {temp}") from error
        raise OSError("Concurrent document changes were restored to the destination.")
    if installed != desired:
        raise OSError(f"The restored file changed during replacement; displaced bytes are preserved in {temp}")
    identifier = temp.name[len(".folio-restore-"):-len(".pending")]
    recovery = target.with_name(f".folio-recovery-{identifier}.pending")
    _create_hard_link(temp, recovery)
    _sync_directory(target.parent)
    temp.unlink()
    _sync_directory(target.parent)


def _replace_existing(target, temp, expected_current, desired):
    if os.name == "nt":
        _replace_existing_windows(target, temp, expected_current, desired)
    else:
        _replace_existing_posix(target, temp, expected_current, desired)
