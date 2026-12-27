import os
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
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if head:
            _replace_existing(target, temp, head.content_hash, snap.content_hash)
        else:
            _install_absent(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _install_absent(temp, target):
    """Install without replacing a file created after the caller's check."""
    if os.name == "nt":
        # Windows rename fails when the destination already exists.
        os.rename(temp, target)
    else:
        # A same-directory hard link is atomic and fails with EEXIST.
        os.link(temp, target)
        temp.unlink()


def _replace_existing_windows(target, temp, expected_current, desired):
    import ctypes
    from uuid import uuid4

    backup = target.with_name(f".folio-{uuid4().hex}.backup")
    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    if not replace(str(target), str(temp), str(backup), 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())
    if storage.digest(backup.read_bytes()) != expected_current:
        raise OSError(f"A simultaneous edit was preserved in {backup}")
    if storage.digest(target.read_bytes()) != desired:
        raise OSError(f"The restored file changed during replacement; displaced bytes are in {backup}")
    backup.unlink()


def _replace_existing_posix(target, temp, expected_current, desired):
    from uuid import uuid4

    backup = target.with_name(f".folio-{uuid4().hex}.backup")
    os.rename(target, backup)
    if storage.digest(backup.read_bytes()) != expected_current:
        # Reattach the moved file only if nobody has created a replacement.
        try:
            os.link(backup, target)
        except FileExistsError:
            pass
        else:
            backup.unlink()
            raise OSError("The document changed during restore; its current bytes were preserved.")
        raise OSError(f"A simultaneous edit was preserved in {backup}")
    try:
        # Unlike rename/replace, link will never overwrite a concurrent creator.
        os.link(temp, target)
    except OSError as error:
        _reattach_backup_if_absent(backup, target)
        raise OSError(f"Restore did not replace a concurrent file; previous bytes are in {backup}") from error
    if storage.digest(target.read_bytes()) != desired:
        raise OSError(f"The restored file changed during replacement; previous bytes are in {backup}")
    backup.unlink()
    temp.unlink()


def _reattach_backup_if_absent(backup, target):
    try:
        os.link(backup, target)
    except OSError:
        # Keep the uniquely named backup when another file occupies the path.
        return
    backup.unlink()


def _replace_existing(target, temp, expected_current, desired):
    if os.name == "nt":
        _replace_existing_windows(target, temp, expected_current, desired)
    else:
        _replace_existing_posix(target, temp, expected_current, desired)
