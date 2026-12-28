import shutil

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import BigIntegerField, Count, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from folio.models import TrackedFile
from releases.models import ApplicationRelease, BuildJob, ReleaseArtifact
from user import accounts
from user import forms as user_forms
from user.models import (Account, Activity, Collaborator, DeletionRequest, GraphObject, ManagedRepository,
                         Organization, OrganizationMembership, PendingObjectDeletion,
                         PendingUpload, Version)
from .models import AdminAuditEvent


SECTIONS = {
    "users": "Users", "repositories": "Repositories", "organisations": "Organisations",
    "documents": "Documents & Versions", "storage": "Storage", "releases": "Builds & Releases",
    "health": "System Health", "audit": "Audit Logs",
}


def superuser_required(user):
    return bool(user.is_authenticated and user.is_active and user.is_superuser)


admin_required = user_passes_test(superuser_required, login_url="superadmin:login")


@never_cache
@require_http_methods(["GET", "POST"])
def login_view(request):
    if superuser_required(request.user):
        return redirect("superadmin:overview")
    form = user_forms.Login(request.POST or None)
    if request.method == "POST" and form.is_valid():
        account = authenticate(request, username=form.cleaned_data["identifier"], password=form.cleaned_data["password"])
        if account and account.is_superuser and account.is_active and account.status == Account.State.ACTIVE:
            with transaction.atomic():
                locked = Account.objects.select_for_update().filter(
                    pk=account.pk, password=account.password, is_active=True,
                    is_superuser=True, status=Account.State.ACTIVE,
                ).first()
                if locked and not DeletionRequest.objects.filter(account=locked, expires__gt=timezone.now()).exists():
                    login(request, locked, backend=account.backend)
                    request.session.set_expiry(settings.SESSION_COOKIE_AGE if request.POST.get("remember") else 0)
                    target = request.GET.get("next", "")
                    if (target.startswith("/super-admin/") and
                            url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()})):
                        return redirect(target)
                    return redirect("superadmin:overview")
        form.add_error(None, "Unable to sign in. Check your credentials or try again later.")
    return render(request, "superadmin/login.html", {"form": form, "title": "Super Admin sign in"})


def _audit(request, action, resource, reason="", previous=None, updated=None):
    AdminAuditEvent.objects.create(
        actor=request.user, action=action, resource=resource, reason=reason,
        previous=previous or {}, updated=updated or {},
        ip_address=request.META.get("REMOTE_ADDR"), result="success",
    )


def _page(request, queryset, per_page=30):
    return Paginator(queryset, per_page).get_page(request.GET.get("page"))


@admin_required
@require_safe
def overview(request):
    files = TrackedFile.objects.count()
    versions = Version.objects.count()
    usage = GraphObject.objects.aggregate(total=Sum("size"))["total"] or 0
    release = ApplicationRelease.objects.filter(status="published", is_latest=True, channel="stable").first()
    free_disk = None
    try:
        if settings.MEDIA_ROOT.exists():
            free_disk = shutil.disk_usage(settings.MEDIA_ROOT).free
    except OSError:
        pass
    try:
        connection.ensure_connection()
        database_ok = True
    except Exception:
        database_ok = False
    context = {
        "title": "Super Admin Overview", "section": "overview",
        "stats": {
            "users": Account.objects.count(),
            "active_users": Account.objects.filter(status=Account.State.ACTIVE, is_active=True).count(),
            "inactive_users": Account.objects.exclude(status=Account.State.ACTIVE).count(),
            "repositories": ManagedRepository.objects.count(),
            "public_repositories": ManagedRepository.objects.filter(public=True).count(),
            "private_repositories": ManagedRepository.objects.filter(public=False).count(),
            "personal_repositories": ManagedRepository.objects.filter(owner__isnull=False).count(),
            "organisation_repositories": ManagedRepository.objects.filter(organization__isnull=False).count(),
            "organisations": Organization.objects.count(), "documents": files,
            "versions": versions, "storage": usage,
        },
        "users": Account.objects.order_by("-date_joined")[:8],
        "activities": Activity.objects.select_related("actor", "repository").order_by("-created")[:10],
        "release": release,
        "downloads": ReleaseArtifact.objects.aggregate(total=Sum("download_count"))["total"] or 0,
        "failed_jobs": BuildJob.objects.filter(status="failed").count(),
        "pending_uploads": PendingUpload.objects.filter(expires__gt=timezone.now()).count(),
        "pending_deletions": PendingObjectDeletion.objects.count(),
        "database_ok": database_ok, "free_disk": free_disk,
    }
    return render(request, "superadmin/overview.html", context)


@admin_required
@require_safe
def section(request, name):
    title = SECTIONS.get(name)
    if not title:
        return redirect("superadmin:overview")
    q = request.GET.get("q", "").strip()[:120]
    if name == "users":
        items = Account.objects.prefetch_related("repositories", "organization_memberships").order_by("-date_joined")
        if q:
            items = items.filter(username__icontains=q) | items.filter(email__icontains=q)
    elif name == "repositories":
        object_usage = GraphObject.objects.filter(repository_id=OuterRef("pk")).values("repository_id").annotate(total=Sum("size")).values("total")
        items = ManagedRepository.objects.select_related("owner", "organization").annotate(
            document_count=Count("trackedfile", distinct=True), version_count=Count("trackedfile__snapshot", distinct=True),
            storage_bytes=Coalesce(Subquery(object_usage, output_field=BigIntegerField()), Value(0))).order_by("-updated")
        if q:
            items = items.filter(name__icontains=q) | items.filter(owner__username__icontains=q) | items.filter(organization__name__icontains=q)
    elif name == "organisations":
        items = Organization.objects.annotate(member_count=Count("memberships", distinct=True), repository_count=Count("repositories", distinct=True)).order_by("name")
        if q:
            items = items.filter(name__icontains=q) | items.filter(slug__icontains=q)
    elif name == "documents":
        items = TrackedFile.objects.select_related("repository").annotate(version_count=Count("snapshot", distinct=True)).order_by("file_name")
        if q:
            items = items.filter(file_name__icontains=q) | items.filter(file_path__icontains=q)
    elif name == "storage":
        items = GraphObject.objects.select_related("repository", "repository__owner", "repository__organization").order_by("-size")
        if q:
            items = items.filter(digest__icontains=q) | items.filter(repository__name__icontains=q)
    elif name == "releases":
        items = ApplicationRelease.objects.prefetch_related("artifacts", "jobs").order_by("-created_at")
        if q:
            items = items.filter(version__icontains=q) | items.filter(title__icontains=q)
    elif name == "health":
        items = []
    else:
        items = AdminAuditEvent.objects.select_related("actor").order_by("-created_at")
        if q:
            items = items.filter(action__icontains=q) | items.filter(resource__icontains=q) | items.filter(reason__icontains=q)
    page = _page(request, items)
    section_metrics = []
    if name == "users":
        section_metrics = [("Accounts", Account.objects.count()),
                           ("Active", Account.objects.filter(is_active=True, status=Account.State.ACTIVE).count()),
                           ("Super Admins", Account.objects.filter(is_superuser=True, is_active=True).count())]
    elif name == "repositories":
        section_metrics = [("Repositories", ManagedRepository.objects.count()),
                           ("Public", ManagedRepository.objects.filter(public=True).count()),
                           ("Archived", ManagedRepository.objects.filter(status="ARCHIVED").count())]
    elif name == "organisations":
        section_metrics = [("Organisations", Organization.objects.count()),
                           ("Memberships", OrganizationMembership.objects.count()),
                           ("Repositories", ManagedRepository.objects.filter(organization__isnull=False).count())]
    elif name == "documents":
        section_metrics = [("Documents", TrackedFile.objects.count()), ("Versions", Version.objects.count())]
    elif name == "storage":
        section_metrics = [("Recorded objects", GraphObject.objects.count()),
                           ("Recorded usage", GraphObject.objects.aggregate(total=Sum("size"))["total"] or 0),
                           ("Pending deletions", PendingObjectDeletion.objects.count())]
    elif name == "releases":
        section_metrics = [("Releases", ApplicationRelease.objects.count()),
                           ("Published", ApplicationRelease.objects.filter(status="published").count()),
                           ("Failed builds", BuildJob.objects.filter(status="failed").count())]
    elif name == "audit":
        section_metrics = [("Audit events", AdminAuditEvent.objects.count())]
    return render(request, "superadmin/section.html", {
        "title": title, "section": name, "page_obj": page, "query": q,
        "section_metrics": section_metrics,
        "collaborators": Collaborator.objects.count(),
        "memberships": OrganizationMembership.objects.count(),
        "pending_uploads": PendingUpload.objects.filter(expires__gt=timezone.now()).count(),
        "pending_deletions": PendingObjectDeletion.objects.count(),
        "downloads": ReleaseArtifact.objects.aggregate(total=Sum("download_count"))["total"] or 0,
        "failed_jobs": BuildJob.objects.filter(status="failed").count(),
    })


@admin_required
@require_safe
def user_detail(request, pk):
    account = get_object_or_404(Account, pk=pk)
    object_usage = GraphObject.objects.filter(repository_id=OuterRef("pk")).values("repository_id").annotate(total=Sum("size")).values("total")
    repositories = ManagedRepository.objects.filter(owner=account).annotate(
        documents=Count("trackedfile", distinct=True), versions=Count("trackedfile__snapshot", distinct=True),
        storage_bytes=Coalesce(Subquery(object_usage, output_field=BigIntegerField()), Value(0)),
    ).order_by("name")
    memberships = OrganizationMembership.objects.select_related("organization").filter(account=account).order_by("organization__name")
    return render(request, "superadmin/user_detail.html", {
        "title": f"Account · {account.username}", "section": "users", "account": account,
        "repositories": repositories, "memberships": memberships,
    })


@admin_required
@require_http_methods(["POST"])
@transaction.atomic
def user_action(request, pk):
    account = get_object_or_404(Account.objects.select_for_update(), pk=pk)
    action = request.POST.get("action", "")
    reason = request.POST.get("reason", "").strip()[:500]
    if action not in {"suspend", "restore", "revoke"} or not reason:
        messages.error(request, "Choose a supported action and provide a reason.")
        return redirect("superadmin:section", name="users")
    if account.pk == request.user.pk and action in {"suspend", "revoke"}:
        messages.error(request, "You cannot suspend or revoke your own administrator session here.")
        return redirect("superadmin:section", name="users")
    if account.is_superuser and action == "suspend" and account.is_active:
        active_admins = Account.objects.select_for_update().filter(is_superuser=True, is_active=True, status=Account.State.ACTIVE).count()
        if active_admins <= 1:
            messages.error(request, "The last active Super Admin cannot be suspended.")
            return redirect("superadmin:section", name="users")
    before = {"status": account.status, "is_active": account.is_active}
    if action == "suspend":
        account.status = Account.State.DEACTIVATED
        account.is_active = False
        account.save(update_fields=["status", "is_active"])
        accounts.revoke(account)
    elif action == "restore":
        account.status = Account.State.ACTIVE
        account.is_active = True
        account.save(update_fields=["status", "is_active"])
    else:
        accounts.revoke(account)
    _audit(request, f"user.{action}", f"user:{account.pk}", reason, before,
           {"status": account.status, "is_active": account.is_active})
    messages.success(request, f"Account {account.username}: {action} completed.")
    return redirect("superadmin:section", name="users")

