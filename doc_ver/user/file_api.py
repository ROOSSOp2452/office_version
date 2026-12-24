"""Authenticated branch-aware file operations over the existing commit graph."""
import base64
from hashlib import sha256
from io import BytesIO
from uuid import uuid5

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods

from folio.graph_format import identity, node, reachable
from . import graph, object_store, repositories
from .clone import authenticated_account
from .models import CommitMetadata, GraphObject
from .packages import validate_package


def file_metadata(repo, state, branch):
    head = state.refs[branch]
    ancestry = reachable(state.nodes, head)
    records = {item.key: item for item in CommitMetadata.objects.filter(repository=repo, key__in=ancestry)}
    revisions = {}
    # Graph nodes are parent-first; dates are user-authored and must not order history.
    for key, commit in state.nodes.items():
        if key not in ancestry:
            continue
        parent = state.nodes[commit["parents"][0]]["files"] if commit["parents"] else {}
        for path, digest in commit["files"].items():
            if parent.get(path) != digest:
                revisions.setdefault(path, []).append((key, commit))
    objects = {obj.digest: obj for obj in GraphObject.objects.filter(repository=repo)}
    rows = []
    for path, digest in (state.nodes[head]["files"] if head else {}).items():
        changes = revisions[path]
        key, latest = next((key, commit) for key, commit in reversed(changes) if commit["files"][path] == digest)
        record = records.get(key)
        rows.append(dict(file_id=str(uuid5(repo.clone_identity, path.casefold())), file_name=path.rsplit("/", 1)[-1],
                         file_path=path, user_id=repo.owner_id, organization_id=repo.organization_id,
                         branch=branch, version_number=len(changes), checksum=digest, size=objects[digest].size,
                         upload_timestamp=objects[digest].uploaded_at, created_at=changes[0][1]["date"],
                         last_modified_timestamp=latest["date"], uploaded_by=record.uploaded_by_id if record else None,
                         commit=key, parents=latest["parents"]))
    return sorted(rows, key=lambda row: row["file_path"])


@transaction.atomic
def operate(request, pk, account):
    try:
        repo = repositories.access(account, pk, "write" if request.method == "POST" else "read")
        repo = repositories.lock_owner(repo)
        state = graph.reconcile(repo)
        branch = (request.POST if request.method == "POST" else request.GET).get("branch", repo.default_branch)
        if request.method == "GET":
            if branch not in state.refs:
                raise Http404
            if request.GET.get("download") == "1":
                head = state.refs[branch]
                path = request.GET.get("path", "")
                digest = state.nodes[head]["files"].get(path) if head else None
                if not digest:
                    raise Http404
                data = object_store.read(GraphObject.objects.get(repository=repo, digest=digest))
                return FileResponse(BytesIO(data), as_attachment=True, filename=path.rsplit("/", 1)[-1],
                                    content_type="application/octet-stream")
            return JsonResponse(dict(repository=repo.pk, branch=branch, head=state.refs[branch],
                                     branches=sorted(state.refs), files=file_metadata(repo, state, branch)))
        action = request.POST.get("action", "upload")
        if "base" not in request.POST:
            raise ValidationError("Supply the expected branch head in base (empty for a new branch).")
        base = request.POST["base"] or None
        if action == "create_branch":
            if branch in state.refs or base is not None:
                raise repositories.Conflict("The destination branch already exists or base is not empty.")
            source = request.POST.get("source", repo.default_branch)
            if source not in state.refs or not state.refs[source]:
                raise ValidationError("Choose a source branch containing a commit.")
            head = state.refs[source]
            graph.push(account, repo, state, dict(branch=branch, base=None, head=head, nodes={}, objects={}))
        else:
            if branch not in state.refs:
                raise Http404
            if state.refs[branch] != base:
                raise repositories.Conflict("The branch changed. Refresh and review before uploading.")
            files = dict(state.nodes[base]["files"]) if base else {}
            path = request.POST.get("path", "")
            blobs = {}
            if action == "delete":
                if path not in files:
                    raise Http404
                del files[path]
            elif action == "upload":
                upload = request.FILES.get("document")
                if not upload or getattr(request, "upload_too_large", False):
                    raise ValidationError("Supply a document within the upload limit.")
                path = path or upload.name
                data = upload.read(settings.DOCUMENT_BYTES + 1)
                validate_package(path, data)
                digest = sha256(data).hexdigest()
                files[path] = digest
                if not GraphObject.objects.filter(repository=repo, digest=digest).exists():
                    blobs[digest] = base64.b64encode(data).decode()
            else:
                raise ValidationError("Unknown file operation.")
            change = node(request.POST.get("message") or f"{action.title()} {path}", "", timezone.now().isoformat(),
                          [base] if base else [], files, account.username, "")
            head = identity(change)
            graph.push(account, repo, state, dict(branch=branch, base=base, head=head, nodes={head: change}, objects=blobs))
        return JsonResponse(dict(branch=branch, head=head), status=201)
    except (PermissionDenied, Http404):
        transaction.set_rollback(True)
        return JsonResponse({"error": "Repository, branch or file unavailable."}, status=404)
    except (ValidationError, ValueError) as error:
        transaction.set_rollback(True)
        message = " ".join(error.messages) if isinstance(error, ValidationError) else str(error)
        return JsonResponse({"error": message}, status=409 if isinstance(error, repositories.Conflict) else 400)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def files(request, pk):
    account = authenticated_account(request, pk)
    if account:
        response = operate(request, pk, account)
    elif request.user.is_authenticated:
        response = csrf_protect(operate)(request, pk, request.user)
    else:
        response = JsonResponse({"error": "Sign in to access files."}, status=401)
    response["Cache-Control"] = "private, no-store"
    return response


from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST


@login_required
@require_POST
def branch_file_action(request, pk):
    import json
    from urllib.parse import urlencode
    from django.contrib import messages
    from django.shortcuts import redirect
    from django.urls import reverse
    response = operate(request, pk, request.user)
    data = json.loads(response.content)
    if response.status_code == 201:
        messages.success(request, "Branch changes saved.")
    else:
        messages.error(request, data.get("error", "The operation failed."))
    return redirect(reverse("branch_review", args=[pk]) + "?" + urlencode({"branch": request.POST.get("branch", "main")}))
