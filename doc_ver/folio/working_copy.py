from contextlib import ExitStack

from django.db import transaction

from . import branches, service, storage
from .models import Repository, Stash


def restore_excel_selection(repo, path, target_hash, selected, expected_hash=None, scope=None, sheet=None, ranges=()):
    from . import excel
    with ExitStack() as files, transaction.atomic():
        repo = Repository.objects.select_for_update().get(pk=repo.pk)
        service.scan(repo)
        tracked = repo.trackedfile_set.get(file_path=path)
        if expected_hash is not None and tracked.current_hash != expected_hash:
            raise ValueError("The workbook changed. Review it again before discarding.")
        if expected_hash is None and tracked.status != "Unmodified":
            raise ValueError("Commit or discard pending workbook edits before restoring historical cells.")
        current = storage.load(tracked.current_hash) if tracked.current_hash else None
        target = storage.load(target_hash) if target_hash else None
        wanted = {(r[1], r[2]) for r in selected}
        delta = excel.compare(current, target)
        chosen = [r for r in delta if (r[1], r[2]) in wanted]
        if scope:
            chosen = excel.scoped_changes(delta, scope, sheet, ranges)
        if not chosen:
            return
        restored = excel.select(current, target, chosen)
        old = {path: tracked.current_hash} if current else {}
        new = {path: storage.store(restored)} if restored else {}
        files.enter_context(branches.update_documents(repo, old, new))


def selected_changes(repo, selected, expected, head_id, *, stash=False):
    with ExitStack() as files, transaction.atomic():
        repo = Repository.objects.select_for_update().get(pk=repo.pk)
        head = service.current_branch(repo).head
        rows = service.scan(repo)
        if head.pk != head_id or service.signature(rows) != expected:
            raise ValueError("Documents or history changed. Review the changes again.")
        paths = set(selected)
        if not paths or not paths.issubset(row["file_path"] for row in rows):
            raise ValueError("Select at least one changed document.")
        paths.update(row["previous_path"] for row in rows
                     if row["file_path"] in selected and row["previous_path"])
        base = {p: h for p, h in branches.hashes(head).items() if p in paths}
        working = dict(repo.trackedfile_set.filter(file_path__in=paths)
                       .exclude(current_hash="").values_list("file_path", "current_hash"))
        for key in set(working.values()):
            storage.load(key)
        if stash:
            Stash.objects.create(repository=repo, branch_name=repo.active_branch,
                                 base_files=base, working_files=working)
        files.enter_context(branches.update_documents(repo, working, base))


def restore_stash(repo, stash_id):
    with ExitStack() as files, transaction.atomic():
        repo = Repository.objects.select_for_update().get(pk=repo.pk)
        stash = repo.stash_set.get(pk=stash_id)
        pending = service.scan(repo)
        paths = stash.base_files.keys() | stash.working_files.keys()
        for row in pending:
            if row["file_path"] in paths or row["previous_path"] in paths:
                raise ValueError("A stashed document has pending changes. Review it before restoring.")
        current = branches.hashes(service.current_branch(repo).head)
        for path in paths:
            if current.get(path) != stash.base_files.get(path):
                raise ValueError(f"{path} has changed since this stash was saved.")
        files.enter_context(branches.update_documents(repo, stash.base_files, stash.working_files))
        stash.delete()


def revert(repo, commit_id):
    with ExitStack() as files, transaction.atomic():
        repo = Repository.objects.select_for_update().get(pk=repo.pk)
        head = service.current_branch(repo).head
        commit = repo.commit_set.get(pk=commit_id)
        if commit not in branches.history(head):
            raise ValueError("Select a commit from the current branch history.")
        if not commit.parent_commit_id:
            raise ValueError("Select a commit after the repository baseline.")
        if service.scan(repo):
            raise ValueError("Commit, stash, or discard pending changes before reverting.")
        parent, committed = branches.hashes(commit.parent_commit), branches.hashes(commit)
        current = branches.hashes(head)
        result = current.copy()
        for path in parent.keys() | committed.keys():
            old, new = parent.get(path), committed.get(path)
            if old == new or current.get(path) == old:
                continue
            if current.get(path) != new:
                raise ValueError(f"A later change to {path} conflicts with this revert.")
            if old is None:
                result.pop(path)
            else:
                result[path] = old
        if result == current:
            raise ValueError("This commit has no remaining changes to revert.")
        files.enter_context(branches.update_documents(repo, current, result))
        return service.record(repo, f"Revert #{commit.pk}: {commit.commit_message}"[:240],
                              expected_files=result)
