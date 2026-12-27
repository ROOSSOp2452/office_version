from hashlib import sha256
import base64
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from folio.graph_format import identity, node, reachable
from folio.merging import merge_package
from . import graph, object_store, repositories as service
from .models import GraphObject, MergeRequest, MergeApproval
from .permissions import allows
from .packages import diff, text_changes


def content(repo, digest):
    return (
        object_store.read(get_object_or_404(GraphObject, repository=repo, digest=digest))
        if digest
        else None
    )


@login_required
def preview(request, pk, key):
    repo = service.access(request.user, pk)
    data = content(repo, key)
    from io import BytesIO
    from zipfile import ZipFile
    with ZipFile(BytesIO(data)) as archive:
        is_excel = "xl/workbook.xml" in archive.namelist()
    if is_excel:
        from folio import excel
        before = content(repo, request.GET.get("before")) if request.GET.get("before") else None
        conflicts = []
        if before and request.GET.get("base"):
            base = content(repo, request.GET["base"])
            ours = {(r[1], r[2]): r[4] for r in excel.compare(base, before)}
            conflicts = [r[2] for r in excel.compare(base, data) if (r[1], r[2]) in ours and ours[r[1], r[2]] != r[4]]
        return render(request, "dashboard/excel.html", dict(repo=repo, title="Excel preview",
            excel=dict(before=excel.preview(before), after=excel.preview(data), changes=excel.compare(before, data) if before else [], conflicts=conflicts)))
    return render(
        request,
        "dashboard/preview.html",
        {"repo": repo, "title": "Document preview", "rows": text_changes(None, data, diff(None, data))},
    )


def merge_plan(repo, g, review):
    left, right = review.target_head, review.source_head
    if (g.refs.get(review.target), g.refs.get(review.source)) != (left, right):
        raise ValidationError("A branch has changed. Open a new review of the current heads.")
    common = reachable(g.nodes, left) & reachable(g.nodes, right)
    if not common:
        raise ValidationError("The branches have no common ancestor.")
    # Choose a common ancestor with no descendant in the common ancestor set.
    earlier = {p for k in common for p in g.nodes[k]["parents"]}
    bases = common - earlier
    if len(bases) != 1:
        raise ValidationError("Multiple merge bases require a manual merge.")
    base = g.nodes[bases.pop()]["files"]
    ours, theirs = g.nodes[left]["files"], g.nodes[right]["files"]
    result, conflicts, blobs = dict(ours), [], {}
    for path in sorted(set(base) | set(ours) | set(theirs)):
        a, b, c = base.get(path), ours.get(path), theirs.get(path)
        if c in (a, b):
            continue
        if b != a:
            before, after = content(repo, b), content(repo, c)
            try:
                merged = merge_package(path, content(repo, a), before, after) if a and b and c else None
            except Exception:
                # Unsupported package semantics require a user-selected side.
                merged = None
            if merged is None:
                elements = []

                def collect(part, index, original, current, incoming):
                    elements.append(
                        dict(
                            part=part, index=index, original=original, current=current, incoming=incoming
                        )
                    )
                    return current

                try:
                    supports_elements = (
                        a
                        and b
                        and c
                        and merge_package(path, content(repo, a), before, after, collect) is not None
                    )
                except Exception:
                    supports_elements = False
                conflicts.append(
                    {
                        "path": path,
                        "excel": path.lower().endswith((".xlsx", ".xlsm")),
                        "current": b,
                        "incoming": c,
                        "base": a,
                        "elements": elements if supports_elements else [],
                        "changes": text_changes(before, after, diff(before, after)),
                    }
                )
                continue
            c = sha256(merged).hexdigest()
            blobs[c] = base64.b64encode(merged).decode()
        if c:
            result[path] = c
        else:
            result.pop(path, None)
    return result, conflicts, blobs


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def review(request, pk):
    action = request.POST.get("action")
    repo = service.access(request.user, pk, ("triage" if action in ("approve", "reject") else "write") if request.method == "POST" else "read")
    g = graph.reconcile(service.lock_owner(repo))
    selected = request.GET.get("branch", "main")
    head = g.refs.get(selected)
    history = reachable(g.nodes, head)
    commits = sorted((g.nodes[k] for k in history), key=lambda v: v["date"], reverse=True)
    folder = request.GET.get("folder", "").strip("/")
    prefix = folder + "/" if folder else ""
    manifest = g.nodes[head]["files"] if head else {}
    children = {p[len(prefix) :]: h for p, h in manifest.items() if p.startswith(prefix)}
    context = {
        "folders": sorted({p.split("/")[0] for p in children if "/" in p}),
        "prefix": prefix,
        "folder": folder,
        "repo": repo,
        "title": "Branches and reviews",
        "refs": sorted(g.refs),
        "selected": selected,
        "branch_head": head or "",
        "files": {p: h for p, h in children.items() if "/" not in p},
        "commits": commits,
        "reviews": repo.mergerequest_set.order_by("-pk"),
        "can_write": service.can_write(request.user, repo) and repo.status == "ACTIVE",
        "can_triage": allows(request.user, repo, "triage") and repo.status == "ACTIVE",
    }
    try:
        if request.method == "POST":
            action = request.POST.get("action")
            if action == "open":
                source, target = request.POST.get("source"), request.POST.get("target")
                if source == target or not g.refs.get(source) or not g.refs.get(target):
                    raise ValidationError("Choose two existing branches.")
                item = MergeRequest.objects.create(
                    repository=repo,
                    author=request.user,
                    source=source,
                    target=target,
                    source_head=g.refs[source],
                    target_head=g.refs[target],
                )
                from .collaboration import notify
                from .models import Account
                for recipient in Account.objects.filter(pk__in=repo.collaborator_set.values("account_id")):
                    if recipient.pk != request.user.pk:
                        notify(recipient, f"New merge request in {repo.name}", f"/repositories/{pk}/branches/?review={item.pk}")
                if repo.owner_id and repo.owner_id != request.user.pk:
                    notify(repo.owner, f"New merge request in {repo.name}", f"/repositories/{pk}/branches/?review={item.pk}")
                if repo.organization_id:
                    direct_ids = repo.collaborator_set.values_list("account_id", flat=True)
                    for membership in repo.organization.memberships.exclude(account_id=request.user.pk).exclude(account_id__in=direct_ids).select_related("account"):
                        if allows(membership.account, repo, "read"):
                            notify(membership.account, f"New merge request in {repo.name}", f"/repositories/{pk}/branches/?review={item.pk}")
                service.record(request.user, repo, "Opened merge request")
            else:
                item = get_object_or_404(
                    MergeRequest, pk=request.POST.get("review"), repository=repo, status="Open"
                )
                if action == "approve":
                    from .permissions import branch_rules
                    if item.author_id == request.user.pk and any(r.prevent_self_approval for r in branch_rules(repo, item.target)):
                        raise ValidationError("You cannot approve your own changes.")
                    MergeApproval.objects.update_or_create(request=item, account=request.user,
                        defaults={"source_head": item.source_head, "target_head": item.target_head})
                elif action == "reject":
                    item.status = "Rejected"
                elif action == "merge":
                    result, conflicts, blobs = merge_plan(repo, g, item)
                    for index, conflict in enumerate(conflicts):
                        choice = request.POST.get(f"choice{index}")
                        if choice == "elements" and conflict["elements"]:

                            def resolve(part, pos, original, current, incoming):
                                pick = request.POST.get(f"element{index}-{part}-{pos}")
                                if pick == "manual" and conflict["excel"]:
                                    return request.POST.get(f"manual{index}-{part}-{pos}", "")
                                if pick not in ("current", "incoming"):
                                    raise ValidationError("Choose a side for every text conflict.")
                                return current if pick == "current" else incoming

                            data = merge_package(
                                conflict["path"],
                                content(repo, conflict["base"]),
                                content(repo, conflict["current"]),
                                content(repo, conflict["incoming"]),
                                resolve,
                            )
                            if data is None:
                                raise ValidationError("The replacement needs dependent Excel changes. Choose a complete version or merge in a spreadsheet editor.")
                            digest = sha256(data).hexdigest()
                            result[conflict["path"]] = digest
                            blobs[digest] = base64.b64encode(data).decode()
                            continue
                        if choice not in ("current", "incoming"):
                            raise ValidationError("Choose a version for every conflicting file.")
                        digest = conflict[choice]
                        if digest:
                            result[conflict["path"]] = digest
                        else:
                            result.pop(conflict["path"], None)
                    value = node(
                        f"Merge {item.source} into {item.target}",
                        "",
                        timezone.now().isoformat(),
                        [item.target_head, item.source_head],
                        result,
                    )
                    key = identity(value)
                    graph.push(
                        request.user,
                        repo,
                        g,
                        dict(
                            branch=item.target,
                            head=key,
                            base=item.target_head,
                            nodes={key: value},
                            objects=blobs,
                        ),
                        review=item,
                    )
                    item.status = "Merged"
                else:
                    raise ValidationError("Unknown review operation.")
                item.save(update_fields=["status"])
            return redirect("branch_review", pk=pk)
        if request.GET.get("review"):
            item = get_object_or_404(MergeRequest, pk=request.GET["review"], repository=repo)
            context["review"] = item
            if item.status == "Open":
                _, context["conflicts"], _ = merge_plan(repo, g, item)
                left, right = (g.nodes[k]["files"] for k in (item.target_head, item.source_head))
                comparisons = []
                for path in sorted(left.keys() | right.keys()):
                    if left.get(path) != right.get(path):
                        before, after = content(repo, left.get(path)), content(repo, right.get(path))
                        parts = diff(before, after)
                        comparisons.append(
                            dict(path=path, rows=text_changes(before, after, parts), parts=parts)
                        )
                context["comparisons"] = comparisons
                context["ready"] = True
    except (ValidationError, ValueError) as error:
        if request.method == "POST":
            transaction.set_rollback(True)
        messages.error(request, str(error))
        if request.method == "POST":
            return redirect("branch_review", pk=pk)
    context["repo_tab"] = "merges" if request.GET.get("tab") == "merges" or request.GET.get("review") else "branches"
    return render(request, "dashboard/branches.html", context)
