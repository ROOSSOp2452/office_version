import base64
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from django.db import transaction
from . import branches, service, storage
from .graph_format import MAX_GRAPH_REQUEST_BYTES, identity, node, reachable
from .models import Branch, Commit, CommitFile, Snapshot, TrackedFile, Repository
from .remote import NoRedirect, Remote, local_path
from .session import access


def encode_graph_request(body):
    data = json.dumps(body).encode()
    if len(data) > MAX_GRAPH_REQUEST_BYTES:
        raise ValueError("Graph transfer exceeds the 34 MiB request limit.")
    return data


def client(url, trusted_server=None, identity=None):
    from .cloning import resolve
    from .repository_urls import parse_url
    from .configuration import default_server
    server, (pk, _, _) = parse_url(url, trusted_server or default_server())
    if not pk or identity:
        return resolve(url, trusted_server, identity=identity)
    parts = urlsplit(url)
    # Validate the destination before retrieving its credential.
    remote = Remote(url, "")
    remote.token = access(f"{parts.scheme}://{parts.netloc}")
    return remote


def serialize(head):
    nodes, keys = {}, {}
    for commit in reversed(branches.history(head)):
        parents = [keys[p] for p in (commit.parent_commit_id, commit.merge_parent_id) if p]
        value = node(
            commit.commit_message,
            commit.description,
            commit.created_at.isoformat(),
            parents,
            branches.hashes(commit),
            commit.author_name, commit.author_email,
        )
        key = identity(value)
        nodes[key], keys[commit.pk] = value, key
    return nodes, keys.get(head.pk) if head else None


def import_graph(repo, remote, graph, checkpoint=None):
    from .graph_format import validate_graph
    validate_graph(graph)
    checkpoint = checkpoint or (lambda message: None)
    nodes, refs = graph["nodes"], graph["refs"]
    known = dict(repo.commit_set.exclude(wire_key="").values_list("wire_key", "pk"))
    pending = dict(nodes)
    for key in known.keys() & nodes.keys():
        pending.pop(key)
    while pending:
        ready = [k for k, v in pending.items() if all(p in known for p in v["parents"])]
        if not ready:
            raise ValueError("Remote commit graph contains an invalid parent.")
        for key in ready:
            checkpoint('Importing commit')
            value = pending.pop(key)
            if identity(value) != key:
                raise ValueError("Remote commit identifier failed verification.")
            parents = value["parents"]
            files = value["files"]
            commit = Commit.objects.create(
                repository=repo,
                commit_message=value["message"],
                description=value["description"],
                parent_commit_id=known[parents[0]] if parents else None,
                merge_parent_id=known[parents[1]] if len(parents) > 1 else None,
                wire_key=key,
                author_name=value.get("author", {}).get("name", ""),
                author_email=value.get("author", {}).get("email", ""),
            )
            Commit.objects.filter(pk=commit.pk).update(created_at=datetime.fromisoformat(value["date"]))
            before = branches.hashes(commit.parent_commit)
            for name in before.keys() | files.keys():
                local_path(Path(repo.root_path), name)
                file, _ = TrackedFile.objects.get_or_create(
                    repository=repo,
                    file_path=name,
                    defaults={"file_name": Path(name).name, "status": "Unmodified", "current_hash": ""},
                )
                digest = files.get(name)
                snapshot = None
                if digest:
                    import re

                    if not re.fullmatch("[a-f0-9]{64}", digest):
                        raise ValueError("Invalid remote snapshot hash.")
                    if not storage.blob_path(digest).exists():
                        data = remote.request("graph/?object=" + digest)
                        if storage.digest(data) != digest:
                            raise ValueError("Remote snapshot failed verification.")
                        storage.store(data)
                    else:
                        storage.load(digest)
                    snapshot = Snapshot.objects.filter(file=file, content_hash=digest).first()
                    if not snapshot:
                        used, total = service.storage_usage(repo, name)
                        size = storage.blob_path(digest).stat().st_size
                        if used + size > 10 * 1024**2 or total + size > 20 * 1024**2:
                            raise ValueError(
                                "Fetched history exceeds local document or repository storage limits."
                            )
                        snapshot = Snapshot.objects.create(
                            file=file, content_hash=digest, snapshot_path=str(storage.blob_path(digest))
                        )
                status = (
                    "Deleted"
                    if not digest
                    else (
                        "Added"
                        if name not in before
                        else "Unmodified" if before[name] == digest else "Modified"
                    )
                )
                CommitFile.objects.create(
                    commit=commit, file=file, snapshot=snapshot, change_type=status
                )
            known[key] = commit.pk
    repo.remote_refs = refs
    repo.save(update_fields=["remote_refs"])
    return known


def index_local(repo):
    for branch in repo.branch_set.select_related("head"):
        for commit in reversed(branches.history(branch.head)):
            if commit.wire_key:
                continue
            parents = [
                Commit.objects.values_list("wire_key", flat=True).get(pk=p)
                for p in (commit.parent_commit_id, commit.merge_parent_id)
                if p
            ]
            key = identity(
                node(
                    commit.commit_message,
                    commit.description,
                    commit.created_at.isoformat(),
                    parents,
                    branches.hashes(commit),
                    commit.author_name, commit.author_email,
                )
            )
            Commit.objects.filter(pk=commit.pk).update(wire_key=key)


@transaction.atomic
def fetch(repo, remote):
    index_local(repo)
    graph = json.loads(remote.request("graph/"))
    known = import_graph(repo, remote, graph)
    if getattr(remote, 'identity', None):
        repo.remote_url = remote.canonical_url
        repo.remote_identity = remote.identity
        repo.save(update_fields=['remote_url', 'remote_identity'])
    return graph, known


def publish(repo, server, description, public, organization=None):
    if not repo.remote_url:
        from uuid import NAMESPACE_URL, uuid5

        publish_key = uuid5(NAMESPACE_URL, f"{repo.root_path}/{repo.pk}/{repo.created_at.isoformat()}")
        fields = {"name": repo.name, "description": description, "publish_key": str(publish_key)}
        if organization:
            fields["organization"] = organization
        if public:
            fields["public"] = "on"
        req = Request(
            server + "/api/desktop/repositories/",
            data=urlencode(fields).encode(),
            headers={"Authorization": "Bearer " + access(server)},
        )
        with build_opener(NoRedirect()).open(req, timeout=40) as response:
            pk = json.load(response)["repository"]
        repo.remote_url = f"{server}/api/repositories/{pk}/"
        repo.save(update_fields=["remote_url"])
    remote = client(repo.remote_url, trusted_server=server, identity=repo.remote_identity)
    for branch in repo.branch_set.order_by("pk"):
        synchronize(repo, remote, "Push", branch.name)
    return "Published " + repo.remote_url


def synchronize(repo, remote, operation, branch_name=None):
    branch = Branch.objects.get(repository=repo, name=branch_name or repo.active_branch)
    graph, known = fetch(repo, remote)
    nodes, head = serialize(branch.head)
    target = graph["refs"].get(branch.name)
    remote_history = reachable(graph["nodes"], target)
    local_history = set(nodes)
    ahead, behind = len(local_history - remote_history), len(remote_history - local_history)
    if operation in ("Fetch", "Status"):
        return f"{branch.name}: {ahead} ahead, {behind} behind."
    if operation in ("Pull", "Sync") and behind:
        if (
            not head
            or head in remote_history
            or (
                not target in local_history
                and not nodes[head]["files"]
                and not nodes[head]["parents"]
                and branch.head.commit_message == "Initial baseline"
            )
        ):
            with transaction.atomic():
                destination = Commit.objects.get(pk=known[target], repository=repo)
                branches.materialize(repo, branches.hashes(branch.head), branches.hashes(destination))
                branch.head = destination
                branch.save(update_fields=["head"])
                repo.trackedfile_set.update(
                    current_hash="", pending=[], previous_path="", status="Unmodified"
                )
            nodes, head = serialize(branch.head)
        else:
            raise ValueError("Branches diverged. Use Merge and select the fetched remote branch.")
    if operation in ("Push", "Sync") and target != head:
        if behind and target not in nodes:
            raise ValueError("Remote branch has changes. Pull or merge before pushing.")
        missing = {k: v for k, v in nodes.items() if k not in graph["nodes"]}
        present = {h for v in graph["nodes"].values() for h in v["files"].values()}
        blobs = {h for v in missing.values() for h in v["files"].values()} - present
        body = dict(
            branch=branch.name,
            base=target,
            head=head,
            nodes=missing,
            objects={h: base64.b64encode(storage.load(h)).decode() for h in blobs},
        )
        result = json.loads(remote.request("graph/", encode_graph_request(body), "application/json"))
        repo.remote_refs = result["refs"]
        repo.save(update_fields=["remote_refs"])
    return f"{operation} complete on {branch.name}."


def clone(folder, url, **options):
    from .cloning import clone as orchestrate
    return orchestrate(folder, url, **options)


def collaboration_listing(server):
    server = __import__("folio.session", fromlist=["origin"]).origin(server)
    request = Request(server + "/api/collaboration/", headers={"Authorization": "Bearer " + access(server)})
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        return json.load(response)
