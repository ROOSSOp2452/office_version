import os
import tempfile
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.db import transaction

from . import storage
from .documents import compare
from .models import Commit, CommitFile, DocumentChange, Repository, Snapshot, TrackedFile
from .monitor import inventory, stable_files


def manifest(commit):
    if commit is None:
        return {}
    return {e.file.file_path: e.snapshot for e in commit.commitfile_set.select_related("file", "snapshot")
            if e.snapshot_id}


def changes(repo):
    return list(repo.trackedfile_set.exclude(status="Unmodified").order_by("file_path").values(
        "file_path", "status", "current_hash", "previous_path", "pending"))


def signature(rows):
    return [(r["file_path"], r["status"], r["current_hash"], r["previous_path"]) for r in rows]


@transaction.atomic
def scan(repo):
    root = Path(repo.root_path)
    if not root.is_dir():
        raise FileNotFoundError(f"Repository folder unavailable: {root}")
    files = stable_files(root)
    head = manifest(repo.commit_set.last())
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
                new_diffs[path] = compare(before, data)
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
            if not any(change[1] == "Paragraph" for change in row.pending):
                continue
        diff = []
        if key != old_key:
            diff = new_diffs.get(path)
            if diff is None:
                diff = compare(storage.load(old_key) if old_key else None,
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
def record(repo, message, expected=None, baseline=False):
    if not message.strip():
        raise ValueError("Enter a commit message.")
    rows = scan(repo)
    if expected is not None and signature(rows) != expected:
        raise ValueError("The working files changed. Review the refreshed changes before committing.")
    if not rows and not baseline:
        raise ValueError("There are no pending changes.")
    parent = repo.commit_set.last()
    old = manifest(parent)
    commit = Commit.objects.create(repository=repo, commit_message=message.strip(), parent_commit=parent)
    for file in repo.trackedfile_set.all():
        snap = old.get(file.file_path)
        if file.status == "Unmodified" and not snap:
            continue
        if file.current_hash and (not snap or snap.content_hash != file.current_hash):
            storage.load(file.current_hash)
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
    repo.trackedfile_set.update(status="Unmodified", pending=[], previous_path="")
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
            rows.append(dict(file_path=path, status=state, previous_path="",
                             pending=compare(storage.load(first) if first else None,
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
    head = manifest(commit.repository.commit_set.last()).get(path)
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
            # ReplaceFileW keeps the exact bytes displaced by the atomic operation.
            import ctypes
            from uuid import uuid4
            backup = target.with_name(f".folio-{uuid4().hex}.backup")
            replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
            if not replace(str(target), str(temp), str(backup), 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            if storage.digest(backup.read_bytes()) != head.content_hash:
                raise OSError(f"A simultaneous edit was preserved in {backup}")
            backup.unlink()
        else:
            os.rename(temp, target)  # On Windows this fails if another writer created target.
    finally:
        temp.unlink(missing_ok=True)
