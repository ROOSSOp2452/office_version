import re
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from django.db import transaction

from . import service, storage
from .models import Branch
from .remote import checksum, install_download


def valid_name(name):
    if not re.fullmatch(r"[\w][\w./-]{0,99}", name) or ".." in name or name.endswith("/"):
        raise ValueError(
            "Choose a branch name using letters, digits, dashes, underscores, dots or slashes."
        )
    return name


def history(head):
    commits = {}
    todo = [head]
    while todo:
        commit = todo.pop()
        if commit and commit.pk not in commits:
            commits[commit.pk] = commit
            todo.extend((commit.parent_commit, commit.merge_parent))
    return sorted(commits.values(), key=lambda c: c.pk, reverse=True)


def create(repo, name, start=None):
    current = service.current_branch(repo)
    if start and start.repository_id != repo.pk:
        raise ValueError("Select a commit in this repository.")
    return Branch.objects.create(repository=repo, name=valid_name(name), head=start or current.head)


def hashes(commit):
    return {p: s.content_hash for p, s in service.manifest(commit).items()}


def materialize(repo, before, after):
    if service.scan(repo):
        raise ValueError("Commit working changes before updating the branch.")
    with update_documents(repo, before, after):
        pass


@contextmanager
def update_documents(repo, before, after):
    root = Path(repo.root_path)
    changed = []
    try:
        for name in sorted(before.keys() | after.keys()):
            old, new = before.get(name), after.get(name)
            if old != new:
                replace_document(root, name, old, new)
                changed.append((name, old, new))
        yield
    except Exception:
        for name, old, new in reversed(changed):
            replace_document(root, name, new, old)
        raise


def replace_document(root, name, old, new):
    path = root / name
    if path.resolve() != path or not path.is_relative_to(root) or checksum(path) != old:
        raise ValueError(f"Working file changed: {name}. Review it before continuing.")
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        install_download(path, storage.load(new), old)
    else:
        saved = path.with_name(f".folio-{uuid4().hex}.backup")
        path.rename(saved)
        if checksum(saved) != old:
            raise ValueError(f"A simultaneous edit was preserved in {saved}.")
        saved.unlink()


@transaction.atomic
def checkout(repo, target):
    branch = Branch.objects.get(repository=repo, name=target)
    materialize(repo, hashes(service.current_branch(repo).head), hashes(branch.head))
    repo.active_branch = target
    repo.save(update_fields=["active_branch"])
    repo.trackedfile_set.update(current_hash="", previous_path="", pending=[], status="Unmodified")


@transaction.atomic
def rename(repo, source, target):
    if source == "main":
        raise ValueError("The default branch must keep its name.")
    branch = Branch.objects.get(repository=repo, name=source)
    branch.name = valid_name(target)
    branch.save(update_fields=["name"])
    if source == repo.active_branch:
        repo.active_branch = target
        repo.save(update_fields=["active_branch"])


def remove(repo, name):
    if name in ("main", repo.active_branch):
        raise ValueError("Keep the default and checked-out branches.")
    Branch.objects.get(repository=repo, name=name).delete()


def plan(repo, source):
    left = service.current_branch(repo).head
    right = (
        repo.commit_set.get(wire_key=repo.remote_refs[source[7:]])
        if source.startswith("remote:")
        else Branch.objects.get(repository=repo, name=source).head
    )
    ancestors = {c.pk for c in history(left)}
    if right.pk in ancestors:
        raise ValueError("This branch is already integrated.")
    shared = [c for c in history(right) if c.pk in ancestors]
    earlier = {p for c in shared for p in (c.parent_commit_id, c.merge_parent_id)}
    bases = [c for c in shared if c.pk not in earlier]
    if len(bases) > 1:
        raise ValueError("Multiple merge bases require manual integration.")
    base = bases[0] if bases else None
    if not base:
        raise ValueError("The branches have no common ancestor.")
    a, b, c = hashes(base), hashes(left), hashes(right)
    result, conflicts = dict(b), {}
    from .merging import merge_package

    for path in sorted(a.keys() | b.keys() | c.keys()):
        old, ours, theirs = a.get(path), b.get(path), c.get(path)
        if theirs in (old, ours):
            continue
        if ours != old:
            merged = (
                merge_package(path, *(storage.load(k) for k in (old, ours, theirs)))
                if all((old, ours, theirs))
                else None
            )
            if merged is None:
                conflicts[path] = (ours, theirs)
                continue
            theirs = storage.store(merged)
        if theirs:
            result[path] = theirs
        else:
            result.pop(path, None)
    return left, right, result, conflicts


@transaction.atomic
def merge(repo, source, expected, decisions):
    left, right, result, conflicts = plan(repo, source)
    if expected != (left.pk, right.pk) or set(conflicts) != set(decisions):
        raise ValueError("Branches changed. Review the merge again.")
    for path, value in decisions.items():
        if value:
            result[path] = value
        else:
            result.pop(path, None)
    materialize(repo, hashes(left), result)
    return service.record(
        repo, f"Merge {source} into {repo.active_branch}", merge_parent=right, expected_files=result
    )
