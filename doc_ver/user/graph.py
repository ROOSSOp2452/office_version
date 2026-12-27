import base64
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
import logging
from pathlib import PureWindowsPath
import re

from django.conf import settings
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.http import JsonResponse, Http404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from folio.graph_format import MAX_GRAPH_REQUEST_BYTES, identity, node, reachable
from folio.office_names import safe_document_name, safe_folder
from . import object_store
from . import repositories as service
from .desktop_auth import bearer
from .forms import RepositoryForm
from .models import GraphObject, RepositoryGraph, CommitMetadata
from .packages import validate_package

logger = logging.getLogger("user.office_validation")


def add_node(graph, message, files, date, uploader=None):
    parent = graph.refs.get("main")
    value = node(message, "", date.isoformat(), [parent] if parent else [], files.copy())
    key = identity(value)
    graph.nodes[key] = value
    graph.refs["main"] = key
    CommitMetadata.objects.get_or_create(repository_id=graph.repository_id, key=key,
                                         defaults={"uploaded_by_id": uploader})


def remember(repo, version):
    if not version.blob_id:
        object_store.persist(repo, version.content_hash, version.content)


def reconcile(repo):
    graph, created = RepositoryGraph.objects.get_or_create(repository=repo)
    files = {}
    if created:
        graph.refs["main"] = None
        for version in service.repo_versions(repo).select_related("file").order_by("pk"):
            remember(repo, version)
            files[version.file.file_name] = version.content_hash
            add_node(graph, version.message, files, version.created_at, version.author_id)
    head = graph.refs.get("main")
    working = dict(
        repo.trackedfile_set.exclude(status="Deleted").values_list("file_name", "current_hash")
    )
    if working != (graph.nodes[head]["files"] if head else {}):
        for name, digest in working.items():
            version = (
                service.repo_versions(repo).filter(content_hash=digest, file__file_name=name).last()
            )
            remember(repo, version)
        add_node(graph, "Update from web repository", working, timezone.now())
    if created or graph.refs.get("main") != head:
        graph.save()
    return graph


def branch_versions(repo, nodes=None, represented=()):
    if nodes is None:
        nodes = (
            RepositoryGraph.objects.filter(repository=repo).values_list("nodes", flat=True).first() or {}
        )
    if not nodes:
        return {}
    pairs = {
        (name.casefold(), digest) for value in nodes.values() for name, digest in value["files"].items()
    }
    known = {
        (name.casefold(), digest)
        for name, digest in service.repo_versions(repo).values_list("file__file_name", "content_hash")
    }
    known.update(represented)
    sizes = dict(GraphObject.objects.filter(repository=repo).values_list("digest", "size"))
    versions = defaultdict(dict)
    for path, digest in pairs - known:
        versions[path][digest] = sizes[digest]
    return versions


def extra_usage(repo, nodes=None, represented=()):
    return {path: sum(versions.values()) for path, versions in
            branch_versions(repo, nodes, represented).items()}


def validate_projected_storage(repo, nodes, objects, branch, before, after):
    """Reject quota violations before sending any new bytes to object storage."""
    used = defaultdict(int)
    represented = set()
    for path, digest, size in service.repo_versions(repo).values_list("file__file_path", "content_hash", "size"):
        used[path] += size
        represented.add((path, digest))
    if branch == "main":
        for path, digest in after.items():
            if before.get(path) != digest:
                used[path.casefold()] += objects[digest]
                represented.add((path.casefold(), digest))
    pairs = {(path.casefold(), digest) for value in nodes.values() for path, digest in value["files"].items()}
    for path, digest in pairs - represented:
        used[path] += objects[digest]
    total = sum(used.values())
    if any(size > settings.DOCUMENT_BYTES for size in used.values()):
        raise ValidationError("Document storage limit exceeded.")
    if total > settings.REPOSITORY_BYTES:
        raise ValidationError("Repository storage limit exceeded.")
    current = service.bytes_used(service.repo_versions(repo)) + sum(extra_usage(repo).values())
    owner = repo.organization if repo.organization_id else repo.owner
    limit = owner.storage_limit if repo.organization_id else settings.ACCOUNT_BYTES
    if service.owner_bytes(owner) - current + total > limit:
        raise ValidationError("Account storage limit exceeded.")


def web_change(repo, message, date, version=None, uploader=None):
    graph = RepositoryGraph.objects.filter(repository=repo).first()
    if graph is None:
        return reconcile(repo) if getattr(settings, "OBJECT_STORAGE_PRIMARY", False) else None
    if version:
        remember(repo, version)
    files = dict(repo.trackedfile_set.exclude(status="Deleted").values_list("file_name", "current_hash"))
    add_node(graph, message, files, date, version.author_id if version else uploader)
    graph.save(update_fields=["nodes", "refs"])


def purge_version(repo, path, digest):
    graph = RepositoryGraph.objects.filter(repository=repo).first()
    if (
        not graph
        or service.repo_versions(repo)
        .filter(file__file_path=path.casefold(), content_hash=digest)
        .exists()
    ):
        return
    nodes, keys = {}, {}
    for key, original in graph.nodes.items():
        value = original.copy()
        value["parents"] = [keys[parent] for parent in original["parents"]]
        files = original["files"].copy()
        for name in list(files):
            if name.casefold() == path.casefold() and files[name] == digest:
                parent = nodes[value["parents"][0]]["files"] if value["parents"] else {}
                if name in parent:
                    files[name] = parent[name]
                else:
                    del files[name]
        value["files"] = files
        updated = identity(value)
        keys[key] = updated
        nodes[updated] = value
    graph.nodes = nodes
    graph.refs = {name: keys.get(key) for name, key in graph.refs.items()}
    graph.save(update_fields=["nodes", "refs"])
    for record in list(CommitMetadata.objects.filter(repository=repo)):
        replacement = keys.get(record.key)
        if replacement and replacement != record.key:
            copied, created = CommitMetadata.objects.get_or_create(repository=repo, key=replacement,
                defaults={"uploaded_by_id": record.uploaded_by_id})
            if created:
                CommitMetadata.objects.filter(pk=copied.pk).update(uploaded_at=record.uploaded_at)
    CommitMetadata.objects.filter(repository=repo).exclude(key__in=nodes).delete()
    if not any(digest in n["files"].values() for n in nodes.values()):
        GraphObject.objects.filter(repository=repo, digest=digest).delete()


def validate_node(key, value, known, objects):
    if not isinstance(value, dict) or set(value) - {"author"} != {
        "message",
        "description",
        "date",
        "parents",
        "files",
    }:
        raise ValueError("Invalid commit fields.")
    if "author" in value:
        author = value["author"]
        if (not isinstance(author, dict) or set(author) != {"name", "email"}
                or not all(isinstance(v, str) for v in author.values())
                or len(author["name"]) > 200 or len(author["email"]) > 254):
            raise ValueError("Invalid commit author.")
    if (
        not all(isinstance(value[k], str) for k in ("date", "message", "description"))
        or not value["message"].strip()
    ):
        raise ValueError("Invalid commit message or date.")
    if (
        not datetime.fromisoformat(value["date"]).tzinfo
        or len(value["message"]) > 240
        or len(value["description"]) > 8192
    ):
        raise ValueError("Commit metadata exceeds permitted limits.")
    parents, files = value["parents"], value["files"]
    if not isinstance(parents, list) or len(parents) > 2 or any(p not in known for p in parents):
        raise ValueError("Missing commit parent.")
    if (
        not isinstance(files, dict)
        or len(set(p.casefold() for p in files)) != len(files)
        or identity(value) != key
    ):
        raise ValueError("Invalid commit manifest.")
    for path, digest in files.items():
        folder, _, leaf = path.rpartition("/")
        if (
            path.startswith("/")
            or not safe_folder(folder)
            or not safe_document_name(leaf)
            or digest not in objects
        ):
            raise ValueError("Invalid document in commit.")


def push(account, repo, graph, body, review=None, request_id=""):
    from .permissions import check_branch
    check_branch(account, repo, body.get("branch", ""), "merge" if review else "push", review)
    refs, nodes = graph.refs, graph.nodes
    if not isinstance(body.get("nodes"),dict) or not isinstance(body.get("objects"),dict):
        raise ValueError("Supply commit and document mappings.")
    name, head = body["branch"], body["head"]
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[\w][\w./-]{0,99}", name)
        or ".." in name
        or name.endswith("/")
    ):
        raise ValueError("Invalid branch name.")
    if refs.get(name) != body["base"]:
        raise service.Conflict("Remote branch changed. Fetch and merge before pushing.")
    if len(refs) >= 256 and name not in refs:
        raise ValueError("Too many branches.")
    objects = dict(GraphObject.objects.filter(repository=repo).values_list("digest", "size"))
    uploaded = {}
    for digest, encoded in body["objects"].items():
        data = base64.b64decode(encoded, validate=True)
        if sha256(data).hexdigest() != digest or len(data) > settings.DOCUMENT_BYTES:
            raise ValueError("Invalid document hash or size.")
        objects[digest] = len(data)
        uploaded[digest] = data
    validated = set()
    new_nodes = body["nodes"]
    for key, value in new_nodes.items():
        validate_node(key, value, nodes, objects)
        for path, digest in value["files"].items():
            kind = (PureWindowsPath(path).suffix.lower(), digest)
            if kind not in validated:
                data = uploaded.get(digest)
                if data is None:
                    data = object_store.read(GraphObject.objects.get(repository=repo, digest=digest))
                try:
                    validate_package(path, data)
                except ValidationError as error:
                    logger.warning("Office package validation failed stage=package_validate exception=%s extension=%s size=%s request_id=%s",
                                   type(error).__name__, PureWindowsPath(path).suffix.lower(), len(data),
                                   request_id)
                    raise
                validated.add(kind)
        nodes[key] = value
    if head not in nodes:
        raise ValueError("Unknown branch head.")
    ancestry = reachable(nodes, head)
    if (
        set(new_nodes) - ancestry
        or (refs.get(name) and refs[name] not in ancestry)
        or uploaded.keys() - {k for _, k in validated}
    ):
        raise ValueError("Push must extend the remote branch with reachable commits and documents.")
    if len(json.dumps(nodes)) > 4 * 1024**2:
        raise ValueError("Repository history metadata exceeds 4 MiB.")
    if refs.get(name) == head:
        return
    before = nodes[refs[name]]["files"] if refs.get(name) else {}
    after = nodes[head]["files"]
    validate_projected_storage(repo, nodes, objects, name, before, after)
    for digest, data in uploaded.items():
        object_store.persist(repo, digest, data)
    existing = service.repo_versions(repo)
    if name == "main":
        before = nodes[refs[name]]["files"] if refs.get(name) else {}
        after = nodes[head]["files"]
        for path in before.keys() - after.keys():
            previous = existing.filter(file__file_path=path.casefold()).last()
            service.remove_working_file(account, repo.pk, path, previous.pk, update_graph=False)
        for path, digest in after.items():
            if digest != before.get(path):
                data = object_store.read(GraphObject.objects.get(repository=repo, digest=digest))
                service.commit(
                    account, repo.pk, path, bytes(data), nodes[head]["message"], update_graph=False
                )
    usage = extra_usage(repo, nodes)
    if service.bytes_used(existing) + sum(usage.values()) > settings.REPOSITORY_BYTES:
        raise ValidationError("Repository storage limit exceeded.")
    if service.owner_bytes(repo.organization or repo.owner, repo, usage) > (repo.organization.storage_limit if repo.organization_id else settings.ACCOUNT_BYTES):
        raise ValidationError("Account storage limit exceeded.")
    if any(
        service.bytes_used(existing.filter(file__file_path=p)) + size > settings.DOCUMENT_BYTES
        for p, size in usage.items()
    ):
        raise ValidationError("Document storage limit exceeded.")
    refs[name] = head
    graph.save()
    for key in new_nodes:
        CommitMetadata.objects.get_or_create(repository=repo, key=key, defaults={"uploaded_by": account})
    repo.save(update_fields=["updated"])
    service.record(account, repo, "Merged document changes" if len(nodes[head]["parents"]) == 2 else "Pushed branch")


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
@transaction.atomic
def endpoint(request, pk=None):
    from .clone import authenticated_account
    account = bearer(request) or authenticated_account(request, pk)
    if not account:
        return JsonResponse({"error": "Sign in to Doc-Ver."}, status=401)
    try:
        if pk is None:
            if request.method != "POST":
                from .collaboration_views import desktop_listing
                return JsonResponse(desktop_listing(account))
            form = RepositoryForm(request.POST, account=account)
            if not form.is_valid():
                raise ValueError(form.errors.as_text())
            root = None
            if request.POST.get("publish_key"):
                from uuid import UUID

                org = form.cleaned_data.get("organization")
                root = f"remote/{account.pk}/{org.pk if org else 'personal'}/{UUID(request.POST['publish_key']).hex}"
                previous = service.visible(account).filter(root_path=root).first()
                if previous:
                    return JsonResponse({"repository": previous.pk})
            repo = service.save_repository(account, form.cleaned_data, root_path=root)
            return JsonResponse({"repository": repo.pk}, status=201)
        repo = service.lock_owner(
            service.access(account, pk, "write" if request.method == "POST" else "read")
        )
        service.access(account, pk, "write" if request.method == "POST" else "read")
        graph = reconcile(repo)
        if request.method == "POST":
            raw = request.read(MAX_GRAPH_REQUEST_BYTES + 1)
            if len(raw) > MAX_GRAPH_REQUEST_BYTES:
                transaction.set_rollback(True)
                return JsonResponse({"error": "Graph transfer exceeds the 34 MiB request limit."}, status=413)
            payload = json.loads(raw)
            if not isinstance(payload,dict):
                raise ValueError("Supply a JSON object.")
            if payload.get("operation") in ("rename", "delete"):
                source = payload["branch"]
                from .permissions import check_branch
                check_branch(account, repo, source, "delete")
                if source == "main" or source not in graph.refs or graph.refs[source] != payload["base"]:
                    raise service.Conflict(
                        "The default branch is protected or the branch head has changed."
                    )
                if payload["operation"] == "rename":
                    target = payload["target"]
                    if (
                        target in graph.refs
                        or not re.fullmatch(r"[\w][\w./-]{0,99}", target)
                        or ".." in target
                        or target.endswith("/")
                    ):
                        raise ValueError("Invalid or existing target branch.")
                    check_branch(account, repo, target)
                    graph.refs[target] = graph.refs[source]
                del graph.refs[source]
                graph.save(update_fields=["refs"])
                service.record(account, repo, "Updated remote branches")
            else:
                request_id = re.sub(r"[^A-Za-z0-9_.:-]", "_", request.headers.get("X-Request-ID", "")[:128])
                push(account, repo, graph, payload, request_id=request_id)
        digest = request.GET.get("object")
        if digest:
            from django.shortcuts import get_object_or_404
            from django.http import HttpResponse

            obj = get_object_or_404(GraphObject, repository=repo, digest=digest)
            return HttpResponse(object_store.read(obj), content_type="application/octet-stream")
        return JsonResponse({"refs": graph.refs, "nodes": graph.nodes})
    except (PermissionDenied, Http404) as error:
        transaction.set_rollback(True)
        return JsonResponse({"error": "Repository unavailable or operation forbidden."}, status=404 if isinstance(error, Http404) else 403)
    except (ValueError, KeyError, TypeError, ValidationError) as error:
        transaction.set_rollback(True)
        return JsonResponse(
            {"error": str(error)}, status=409 if isinstance(error, service.Conflict) else 400
        )
