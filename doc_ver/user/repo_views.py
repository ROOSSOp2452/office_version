import secrets
import base64
import json
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.db.models import Count, Sum
from django.http import FileResponse, Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from io import BytesIO

from folio.models import TrackedFile
from . import repositories as service
from .accounts import audit, token_digest
from .forms import MemberForm, RepositoryForm
from .models import Account, Collaborator, DesktopToken, RepositoryVisit, Version
from .packages import diff, text_changes
from .views import page
from .permissions import allows, effective_role, check_branch


@login_required
def listing(request):
    repos = service.visible(request.user).filter(name__icontains=request.GET.get("q", "")[:100])
    scope = request.GET.get("scope")
    if scope == "mine":
        repos = repos.filter(owner=request.user) if request.user.is_authenticated else repos.none()
    if scope == "shared" and request.user.is_authenticated:
        repos = repos.exclude(owner=request.user)
    organization = request.GET.get("organization", "").strip()
    if organization:
        try:
            organization_id = int(organization, 10)
        except ValueError:
            return HttpResponseBadRequest("Organization must be a positive integer ID.")
        if not 0 < organization_id <= 2**63 - 1:
            return HttpResponseBadRequest("Organization must be a positive integer ID.")
        repos = repos.filter(organization_id=organization_id)
    if scope in ("public", "private"):
        repos = repos.filter(public=scope == "public")
    if scope == "archived":
        repos = repos.filter(status="ARCHIVED")
    else:
        repos = repos.exclude(status="ARCHIVED")
    return render(request, "dashboard/list.html", {"title": "Repositories", "repos": repos.select_related("owner").order_by("name"),
                  "count": request.user.repositories.count() if request.user.is_authenticated else 0, "limit": settings.REPOSITORY_LIMIT,
                  "scopes": ("all", "mine", "public", "private", "archived")})


@login_required
@require_http_methods(["GET", "POST"])
def configure(request, pk=None):
    repo = service.access(request.user, pk, "maintain") if pk else None
    initial = {f: getattr(repo, f) for f in RepositoryForm.base_fields} if repo else {}
    form = RepositoryForm(request.POST or None, initial=initial, account=request.user)
    if repo:
        form.fields.pop("organization")
    if request.method == "POST" and form.is_valid():
        try:
            repo = service.save_repository(request.user, form.cleaned_data, pk)
            return redirect("repository", pk=repo.pk)
        except ValidationError as error:
            form.add_error(None, error)
    return page(request, "Repository settings" if repo else "Create repository", form, repo=repo, repo_tab="settings",
                members=repo.collaborator_set.select_related("account") if repo else [], member_form=MemberForm(),
                can_admin=allows(request.user, repo, "admin") if repo else False,
                can_manage=allows(request.user, repo, "maintain") if repo else False)


@login_required
@require_POST
@transaction.atomic
def member(request, pk):
    repo = service.lock_owner(service.access(request.user, pk, "owner"))
    form = MemberForm(request.POST)
    if form.is_valid():
        account = Account.objects.filter(username__iexact=form.cleaned_data["username"]).first()
        if account and account.pk != repo.owner_id:
            role = form.cleaned_data["role"]
            if role == "remove":
                from .collaboration import collaborator
                collaborator(request.user, pk, account.pk)
                DesktopToken.objects.filter(repository=repo, account=account).delete()
            else:
                from .collaboration import invite, collaborator
                if Collaborator.objects.filter(repository=repo, account=account).exists():
                    collaborator(request.user, pk, account.pk, role)
                else:
                    invite(request.user, "repository", pk, account.username, role)
            audit.info("Account %s changed membership for account %s on repository %s", request.user.pk, account.pk, pk)
            return redirect("repo_settings", pk=pk)
    messages.error(request, "Choose a registered collaborator and a valid role.")
    return redirect("repo_settings", pk=pk)


@login_required
@require_POST
def remove(request, pk):
    repo = service.access(request.user, pk, "admin")
    service.record(request.user, repo, "Deleted repository")
    service.delete_repository(repo)
    return redirect("repositories")


@login_required
@require_POST
@transaction.atomic
def archive_state(request, pk):
    repo = get_object_or_404(service.visible(request.user), pk=pk)
    from .permissions import require
    require(request.user, repo, "admin")
    repo = service.lock_owner(repo)
    archived = request.POST.get("archived") == "1"
    if archived and repo.status == "ACTIVE":
        repo.status = "ARCHIVED"
        service.record(request.user, repo, "Archived repository")
    elif not archived and repo.status == "ARCHIVED":
        repo.status = "ACTIVE"
        service.record(request.user, repo, "Restored repository")
    repo.save(update_fields=["status", "updated"])
    messages.success(request, "Repository archived." if archived else "Repository restored.")
    return redirect("repository", pk=repo.pk)


@login_required
def detail(request, pk, storage_only=False):
    repo = service.access(request.user, pk)
    from .clone import context as clone_context
    if request.user.is_authenticated:
        RepositoryVisit.objects.update_or_create(account=request.user, repository=repo)
    rows = list(service.document_rows(repo))
    from .graph import branch_versions
    revisions = branch_versions(repo)
    extra = {path: sum(group.values()) for path, group in revisions.items()}
    for file in rows:
        file.versions += len(revisions.get(file.file_path, {}))
        file.usage = service.usage(file.size + extra.get(file.file_path,0), settings.DOCUMENT_BYTES)
        file.head = Version.objects.filter(file=file).select_related("author").order_by("-pk").first()
        file.current_size = file.head.size if file.head else 0
    tracked = {file.file_path for file in rows}
    branch_storage = [(path, service.usage(size, settings.DOCUMENT_BYTES))
                      for path, size in sorted(extra.items()) if path not in tracked]
    folder = request.GET.get("folder", "").strip("/")
    prefix = folder + "/" if folder else ""
    contents = [row for row in rows if row.file_name.startswith(prefix)]
    folders = sorted({row.file_name[len(prefix):].split("/")[0] for row in contents if "/" in row.file_name[len(prefix):]})
    files = [row for row in contents if "/" not in row.file_name[len(prefix):]]
    return render(request, "dashboard/repository.html", {"title": "Storage" if storage_only else repo.name, "repo": repo, "repo_tab": "files",
        "contributors":service.repo_versions(repo).exclude(author=None).exclude(author_id=repo.owner_id).values_list("author__username",flat=True).distinct(),
        "rows": rows, "files": rows if storage_only else files, "folder": folder, "prefix": prefix, "folders": folders, "events": repo.activity_set.order_by("-created")[:25], "commits": service.repo_versions(repo).defer("data").select_related("file", "author").order_by("-pk")[:50], "versions": sum(f.versions for f in rows), "storage_only": storage_only,
        "branch_storage": branch_storage, "document_count": len(rows) + len(branch_storage),
        "version_count": sum(f.versions for f in rows) + sum(len(revisions[path]) for path, _ in branch_storage),
        "storage": service.usage(sum(f.size for f in rows)+sum(extra.values()), settings.REPOSITORY_BYTES),
        "can_write": service.can_write(request.user, repo) and repo.status == "ACTIVE",
        "can_manage": allows(request.user, repo, "maintain"),
        "effective_role": effective_role(request.user, repo), **clone_context(request, repo)})


@login_required
@require_POST
def upload(request, pk):
    repo = service.access(request.user, pk, "write")
    try:
        from folio import excel
        if request.POST.get("review"):
            draft = request.session.get("excel_draft")
            if not draft or draft["token"] != request.POST["review"] or draft["repo"] != pk:
                raise ValidationError("This Excel review expired. Upload the workbook again.")
            current = Version.objects.filter(file__repository=repo, file__file_path=draft["name"].casefold()).order_by("-pk").first()
            if (current.pk if current else 0) != draft["base"]:
                raise ValidationError("The workbook changed during review. Upload and review it again.")
            before = bytes(current.content) if current else None
            from . import object_store
            after = (object_store.read_draft(draft["upload_id"], repo, request.user) if draft.get("upload_id")
                     else base64.b64decode(draft["data"]))
            rows = excel.compare(before, after)
            indices = json.loads(request.POST.get("selected", "[]"))
            if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < len(rows) for i in indices):
                raise ValueError("Invalid Excel selection.")
            data = excel.select(before, after, [rows[i] for i in indices])
            service.commit(request.user, pk, draft["name"], data, draft["message"], draft["base"])
            if draft.get("upload_id"):
                from .models import PendingUpload
                PendingUpload.objects.filter(pk=draft["upload_id"], account=request.user, repository=repo).delete()
            del request.session["excel_draft"]
            return redirect("repository", pk=pk)
        file = request.FILES.get("document")
        if getattr(request, "upload_too_large", False):
            raise ValidationError("Document storage limit exceeded.")
        if not file:
            raise ValidationError("Choose a document.")
        name = (request.POST.get("folder", "").strip() + "/" if request.POST.get("folder", "").strip() else "") + file.name
        if name.lower().endswith((".xlsx", ".xlsm")):
            from .packages import validate_package
            data = file.read(settings.DOCUMENT_BYTES+1)
            validate_package(name, data)
            previous = Version.objects.filter(file__repository=repo, file__file_path=name.casefold()).order_by("-pk").first()
            before = bytes(previous.content) if previous else None
            token = secrets.token_urlsafe(24)
            draft = dict(token=token, repo=pk, name=name, base=previous.pk if previous else 0,
                         message=request.POST.get("message", ""))
            if getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
                from .object_store import save_draft
                draft["upload_id"] = str(save_draft(repo, request.user, data).pk)
            else:
                draft["data"] = base64.b64encode(data).decode()
            request.session["excel_draft"] = draft
            return render(request, "dashboard/excel.html", dict(repo=repo, title="Review " + name,
                excel=dict(before=excel.preview(before), after=excel.preview(data), changes=excel.compare(before, data)), excel_upload=token))
        service.commit(request.user, pk, (request.POST.get("folder", "").strip() + "/" if request.POST.get("folder", "").strip() else "") + file.name, file.read(settings.DOCUMENT_BYTES+1), request.POST.get("message", ""))
    except (ValidationError, ValueError) as error:
        messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else str(error))
    return redirect("repository", pk=pk)


@login_required
def history(request, pk, file_id):
    repo = service.access(request.user, pk)
    file = get_object_or_404(TrackedFile, repository=repo, pk=file_id)
    versions = Version.objects.filter(file=file).defer("data").select_related("author").order_by("-pk")
    return render(request, "dashboard/history.html", {"title": file.file_name, "repo": repo, "repo_tab": "history", "file": file, "versions": versions,
                  "head": versions.first(), "can_write": service.can_write(request.user, repo),
        "can_manage": allows(request.user, repo, "maintain"),
        "effective_role": effective_role(request.user, repo)})


def download_response(version):
    name = version.file.file_name.rsplit('/', 1)[-1]
    content_type = {
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pdf": "application/pdf",
    }.get("." + name.rsplit(".", 1)[-1].lower(), "application/octet-stream") if "." in name else "application/octet-stream"
    return FileResponse(BytesIO(bytes(version.content)), as_attachment=True, filename=name,
                        content_type=content_type)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def version_action(request, pk, version_id, action):
    if action not in ("download", "preview", "changes", "restore", "restore-selected", "approve", "delete", "merge"):
        raise Http404
    read = action in ("download", "preview", "changes")
    repo = service.access(request.user, pk, "read" if read else "maintain" if action == "delete" else "write")
    if repo.status == "ARCHIVED" and not read:
        raise PermissionDenied("Unarchive this repository before changing document history.")
    version = get_object_or_404(service.repo_versions(repo), pk=version_id)
    file_id = version.file_id
    if action == "download":
        return download_response(version)
    if action == "preview":
        data = version.content
        name = version.file.file_name
        extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        context = {"repo": repo, "version": version, "filename": name, "title": "Preview: " + name,
                   "download_url": reverse("version_action", args=[pk, version.pk, "download"])}
        if extension in ("xlsx", "xlsm"):
            from folio import excel
            return render(request, "dashboard/excel.html", dict(
                repo=repo, title="Preview: " + name,
                excel=dict(before=excel.preview(None), after=excel.preview(data), changes=[]),
                preview_download=context["download_url"]))
        if extension == "docx":
            from docx import Document
            document = Document(BytesIO(data))
            context["paragraphs"] = [(paragraph.style.name, paragraph.text) for paragraph in document.paragraphs if paragraph.text]
            context["tables"] = [[[cell.text for cell in row.cells] for row in table.rows]
                                  for table in document.tables]
            return render(request, "dashboard/office_preview.html", context)
        if extension == "pptx":
            from pptx import Presentation
            deck = Presentation(BytesIO(data))
            context["slides"] = [
                [shape.text for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip()]
                for slide in deck.slides
            ]
            return render(request, "dashboard/office_preview.html", context)
        return render(request, "dashboard/office_preview.html", context)
    if action == "changes":
        previous = Version.objects.filter(file_id=file_id, pk__lt=version_id).order_by("-pk").first()
        before = previous.content if previous else None
        if version.file.file_name.lower().endswith((".xlsx", ".xlsm")):
            from folio import excel
            head = Version.objects.filter(file_id=file_id).order_by("-pk").first()
            return render(request, "dashboard/excel.html", dict(repo=repo, title=version.file.file_name,
                excel=dict(before=excel.preview(before), after=excel.preview(version.content), changes=excel.compare(before, version.content)),
                expected=head.pk, excel_restore=reverse("version_action", args=[pk, version_id, "restore-selected"]) if service.can_write(request.user, repo) else ""))
        changes = diff(before, version.content)
        return render(request, "dashboard/changes.html", {"title": "Document changes", "repo": repo, "version": version,
                      "changes": changes, "text_changes": text_changes(before, version.content, changes)})
    if request.method != "POST":
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["POST"])
    with transaction.atomic():
        repo = service.lock_owner(service.access(request.user, pk, "maintain" if action == "delete" else "write"))
        version = get_object_or_404(service.repo_versions(repo), pk=version_id)
        if action == "delete":
            if repo.branchprotectionrule_set.exists():
                raise PermissionDenied("Remove branch protection before permanently purging document history.")
            from .graph import purge_version
            name, digest = version.file.file_name, version.content_hash
            version.delete()
            purge_version(repo,name,digest)
            latest = Version.objects.filter(file_id=file_id).order_by("-pk").first()
            repo.save(update_fields=["updated"])
            if not latest:
                TrackedFile.objects.filter(pk=file_id).delete()
                return redirect("repository", pk=pk)
            TrackedFile.objects.filter(pk=file_id).exclude(status="Deleted").update(current_hash=latest.content_hash)
        elif action == "approve":
            if not version.approved:
                version.approved, version.approved_by = True, request.user
                version.save(update_fields=["approved", "approved_by"])
                service.record(request.user, repo, "Approved document changes")
        else:
            try:
                data = version.content
                base = None
                if action == "restore-selected":
                    from folio import excel
                    head = Version.objects.filter(file_id=file_id).order_by("-pk").first()
                    if str(head.pk) != request.POST.get("expected"):
                        raise ValidationError("The workbook changed. Refresh the comparison before restoring.")
                    previous = Version.objects.filter(file_id=file_id, pk__lt=version_id).order_by("-pk").first()
                    rows = excel.compare(previous.content if previous else None, version.content)
                    indices = json.loads(request.POST.get("selected", "[]"))
                    if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < len(rows) for i in indices):
                        raise ValueError("Invalid Excel selection.")
                    wanted = {(rows[i][1], rows[i][2]) for i in indices}
                    delta = excel.compare(head.content, version.content)
                    chosen = [r for r in delta if (r[1], r[2]) in wanted]
                    if request.POST.get("scope"):
                        from openpyxl.utils import range_boundaries
                        scope = request.POST["scope"]
                        ranges = []
                        if scope not in ("Worksheet", "Workbook"):
                            c1, r1, c2, r2 = range_boundaries(request.POST.get("range", "").upper())
                            if any(v is None for v in (c1, r1, c2, r2)):
                                raise ValueError("Enter a cell range such as B5:D10.")
                            ranges = [(min(r1,r2)-1, min(c1,c2)-1, max(r1,r2)-1, max(c1,c2)-1)]
                        chosen = excel.scoped_changes(delta, scope, request.POST.get("sheet"), ranges)
                    if not chosen:
                        raise ValidationError("The selected cells already match this version.")
                    data = excel.select(head.content, version.content, chosen)
                    base = head.pk
                if action == "merge":
                    upload = request.FILES.get("document")
                    if not upload:
                        raise ValidationError("Choose the merged document.")
                    data = upload.read(settings.DOCUMENT_BYTES+1)
                    base = version.pk
                service.commit(request.user, pk, version.file.file_name, bytes(data),
                               f"{action.title()} version {version.pk}", base,
                               "Merged document changes" if action == "merge" else "Restored version")
            except (ValidationError, ValueError) as error:
                messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else str(error))
    return redirect("history", pk=pk, file_id=file_id)


@login_required
@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def clone(request, pk):
    repo = service.access(request.user, pk)
    token = None
    if request.method == "POST":
        token = secrets.token_urlsafe(32)
        audit.info("Account %s requested a desktop token for repository %s", request.user.pk, pk)
        DesktopToken.objects.filter(expires__lte=timezone.now()).delete()
        DesktopToken.objects.create(digest=token_digest(token), account=request.user, repository=repo,
            expires=timezone.now()+timedelta(hours=1), session_hash=request.user.get_session_auth_hash())
    from .clone import context
    return render(request, "dashboard/clone.html", {"title": "Clone and synchronize", "repo": repo, "token": token, **context(request, repo)})
