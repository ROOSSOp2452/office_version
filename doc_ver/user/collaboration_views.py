"""Collaboration API and authenticated dashboard adapters."""
import json
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_http_methods
from . import collaboration as service, permissions, repositories
from .models import (Account, Organization, OrganizationMembership, OrganizationTeam,
    OrganizationInvitation, RepositoryInvitation, RepositoryTransfer, TeamMembership,
    TeamRepositoryPermission, BranchProtectionRule, Notification, AuditLog, ManagedRepository)


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ["name", "slug", "email", "description", "website", "visibility", "default_permission", "members_can_create"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class TeamForm(forms.ModelForm):
    class Meta:
        model = OrganizationTeam
        fields = ["name", "slug", "description", "visibility"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}


class ProtectionForm(forms.ModelForm):
    class Meta:
        model = BranchProtectionRule
        fields = ["pattern", "prevent_direct_push", "require_merge_request", "minimum_approvals", "prevent_self_approval", "prevent_deletion", "allowed_pushers", "allowed_mergers"]


def desktop_listing(actor):
    from folio.repository_urls import repository_path
    rows = []
    for repo in repositories.visible(actor).select_related("owner", "organization"):
        rows.append(dict(pk=repo.pk, name=repo.name, public=repo.public, namespace=repo.namespace,
            visibility=repo.visibility, organization=repo.organization_id,
            role=permissions.effective_role(actor, repo),
            category="personal" if repo.owner_id == actor.pk else "organization" if repo.organization_id else "shared",
            api_url=f"/api/repositories/{repo.pk}/", settings_url=f"/repositories/{repo.pk}/collaboration/"))
        try:
            rows[-1]['clone_path'] = repository_path(repo.namespace, repo.name)
        except ValueError:
            pass  # Old names remain accessible via the legacy API.
    return {"repositories": rows, "organizations": [dict(organization_id=m.organization_id,
        organization__name=m.organization.name, organization__slug=m.organization.slug,
        role=m.role, can_create=permissions.can_create(actor, m.organization))
        for m in OrganizationMembership.objects.filter(account=actor).select_related("organization")]}


def pending(actor):
    result = []
    for kind, model in service.INVITATIONS.items():
        model.objects.filter(email__iexact=actor.email, status="pending", expires__lte=timezone.now()).update(status="expired")
        for invitation in model.objects.filter(email__iexact=actor.email).order_by("-created")[:100]:
            result.append(dict(kind=kind, token=str(invitation.token), status=invitation.status,
                name=invitation.organization.name if kind == "organization" else invitation.repository.name,
                role=getattr(invitation, "role", "owner"), expires=invitation.expires))
    return result


def boolean(data, name):
    return data.get(name) in (True, "true", "1", "on")


def dispatch(actor, action, data, org_id=None, repo_id=None):
    """Every mutation enters a service or performs an explicit scoped permission check."""
    if action == "repository.save":
        from .forms import RepositoryForm
        form = RepositoryForm(data, account=actor)
        if not form.is_valid():
            raise ValidationError(form.errors.as_text())
        return {"id": repositories.save_repository(actor, form.cleaned_data, repo_id).pk}
    if action == "repository.delete":
        repo = repositories.access(actor, repo_id, "admin")
        service.log(actor, "repository.deleted", repo.organization, repo, previous={"namespace": repo.namespace, "name": repo.name})
        repositories.delete_repository(repo)
        return {"ok": True}
    if action == "organization.save":
        form = OrganizationForm(data, instance=service.org_access(actor, org_id, manage=True) if org_id else None)
        if not form.is_valid():
            raise ValidationError(form.errors.as_text())
        return {"id": service.save_organization(actor, form.cleaned_data, org_id).pk}
    if action == "organization.delete":
        service.delete_organization(actor, org_id)
    elif action == "organization.transfer":
        service.transfer_organization(actor, org_id, data["account"])
    elif action == "member.save":
        service.change_member(actor, org_id, int(data["account"]), data.get("role") or None)
    elif action == "organization.leave":
        service.change_member(actor, org_id, actor.pk)
    elif action == "invitation.create":
        kind = "organization" if org_id else "repository"
        item = service.invite(actor, kind, org_id or repo_id, data["identifier"], data["role"])
        return {"token": str(item.token), "status": item.status}
    elif action == "invitation.respond":
        item = service.invitation_action(actor, data["kind"], data["token"], data["response"])
        return {"status": item.status, "token": str(item.token)}
    elif action == "team.save":
        service.org_access(actor, org_id, manage=True)
        team = get_object_or_404(OrganizationTeam, pk=data["team"], organization_id=org_id) if data.get("team") else None
        form = TeamForm(data, instance=team)
        if not form.is_valid():
            raise ValidationError(form.errors.as_text())
        return {"id": service.save_team(actor, org_id, form.cleaned_data, team.pk if team else None).pk}
    elif action == "team.delete":
        org = service.org_access(actor, org_id, manage=True)
        team = get_object_or_404(OrganizationTeam, pk=data["team"], organization=org)
        service.log(actor, "team.deleted", org, previous={"team": team.pk})
        team.delete()
    elif action == "team.member":
        team = get_object_or_404(OrganizationTeam, pk=data["team"], organization_id=org_id)
        service.team_member(actor, team.pk, data["account"], boolean(data, "remove"), boolean(data, "maintainer"))
    elif action == "team.access":
        service.team_access(actor, repo_id, data["team"], data.get("role") or None)
    elif action == "collaborator.save":
        service.collaborator(actor, repo_id, data["account"], data.get("role") or None)
    elif action == "repository.transfer":
        item = service.request_transfer(actor, repo_id, data["destination"], boolean(data, "organization"))
        return {"token": str(item.token)}
    elif action in ("protection.save", "protection.delete"):
        repo = repositories.lock_owner(repositories.access(actor, repo_id, "admin"))
        rule = get_object_or_404(BranchProtectionRule, repository=repo, pk=data["rule"]) if data.get("rule") else None
        if action == "protection.delete":
            if not rule:
                raise ValidationError("Choose a protection rule.")
            rule.delete()
        else:
            form = ProtectionForm(data, instance=rule)
            if not form.is_valid():
                raise ValidationError(form.errors.as_text())
            rule = form.save(commit=False)
            rule.repository = repo
            rule.save()
            form.save_m2m()
        service.log(actor, action, repo.organization, repo)
    elif action == "notification.read":
        Notification.objects.filter(account=actor, pk=data["notification"]).update(read=True)
    else:
        raise ValidationError("Unknown operation.")
    return {"ok": True}


def org_data(actor, org_id):
    org = service.org_access(actor, org_id)
    role = permissions.organization_role(actor, org)
    internal = role in ("owner", "admin", "member")
    manage = role in ("owner", "admin")
    teams = org.teams.all() if internal else org.teams.none()
    if not manage:
        teams = teams.filter(Q(visibility="visible") | Q(memberships__account=actor)).distinct() if internal else teams
    for team in teams:
        team.can_manage = manage or team.memberships.filter(account=actor, maintainer=True).exists()
        team.edit_form = TeamForm(instance=team)
    return dict(organization=org, role=role, manage=manage,
        members=org.memberships.select_related("account") if internal else org.memberships.none(),
        teams=teams, repos=repositories.visible(actor).filter(organization=org),
        invitations=OrganizationInvitation.objects.filter(organization=org).order_by("-created")[:100] if manage else [],
        events=AuditLog.objects.filter(organization=org).order_by("-created")[:50] if manage else [],
        storage=repositories.owner_bytes(org) if manage else None)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def api(request, org_id=None, repo_id=None):
    from .desktop_auth import bearer
    actor = bearer(request) if request.headers.get("Authorization") else request.user
    if not actor or not permissions.active(actor):
        return JsonResponse({"error": "Authentication required."}, status=401)
    if not request.headers.get("Authorization"):
        return csrf_protect(_api)(request, actor, org_id, repo_id)
    return _api(request, actor, org_id, repo_id)


def _api(request, actor, org_id, repo_id):
    try:
        if request.method == "POST":
            data = json.loads(request.body) if request.content_type == "application/json" else request.POST
            if not isinstance(data, dict) and not hasattr(data, "getlist"):
                raise ValidationError("Supply an object.")
            with transaction.atomic():
                result = dispatch(actor, data["action"], data, org_id, repo_id)
            return JsonResponse(result)
        if request.GET.get("q"):
            # Search is authenticated and limited, only for authorized access managers.
            if org_id:
                service.org_access(actor, org_id, manage=True)
            elif repo_id:
                repositories.access(actor, repo_id, "admin")
            else:
                raise PermissionDenied
            q = request.GET["q"][:150]
            return JsonResponse({"users": list(Account.objects.filter(Q(username__icontains=q) | Q(email__iexact=q),
                status="ACTIVE", is_active=True).values("id", "username")[:20])})
        if org_id:
            data = org_data(actor, org_id)
            org = data["organization"]
            return JsonResponse(dict(id=org.pk, name=org.name, slug=org.slug, role=data["role"],
                description=org.description, website=org.website,
                repositories=list(data["repos"].values("pk", "name", "visibility")),
                members=list(data["members"].values("account_id", "account__username", "role")),
                teams=[dict(id=t.pk, name=t.name, slug=t.slug, visibility=t.visibility,
                    memberships=list(t.memberships.values("account_id", "maintainer"))) for t in data["teams"]],
                invitations=[dict(token=i.token, email=i.email, role=i.role, status=i.status, expires=i.expires) for i in data["invitations"]],
                audit=[dict(action=e.action, created=e.created, previous=e.previous, updated=e.updated) for e in data["events"]]))
        if repo_id:
            repo = repositories.access(actor, repo_id)
            result = dict(id=repo.pk, namespace=repo.namespace, role=permissions.effective_role(actor, repo), visibility=repo.visibility)
            if permissions.allows(actor, repo, "admin"):
                result.update(collaborators=list(repo.collaborator_set.values("account_id", "account__username", "role")),
                    invitations=list(RepositoryInvitation.objects.filter(repository=repo).values("token", "email", "role", "status", "expires")),
                    teams=list(TeamRepositoryPermission.objects.filter(repository=repo).values("team_id", "role")),
                    protection=list(BranchProtectionRule.objects.filter(repository=repo).values("id", "pattern", "prevent_direct_push", "require_merge_request", "minimum_approvals")))
            return JsonResponse(result)
        result = desktop_listing(actor)
        result.update(invitations=pending(actor), notifications=list(Notification.objects.filter(account=actor).order_by("-created").values()[:100]))
        return JsonResponse(result)
    except Http404:
        return JsonResponse({"error": "Resource unavailable."}, status=404)
    except PermissionDenied:
        return JsonResponse({"error": "Permission denied."}, status=403)
    except (repositories.Conflict, IntegrityError):
        return JsonResponse({"error": "The operation conflicts with existing data."}, status=409)
    except (ValidationError, ValueError, KeyError, TypeError) as error:
        return JsonResponse({"error": str(error)}, status=400)


@login_required
@require_http_methods(["GET", "POST"])
def dashboard(request, org_id=None, repo_id=None, section=None):
    if section and section not in ("overview", "repositories", "members", "teams", "invitations", "activity", "settings"):
        raise Http404
    if request.method == "POST":
        try:
            with transaction.atomic():
                if request.POST.get("action") == "organization.logo":
                    org = service.org_access(request.user, org_id, manage=True)
                    from .pictures import thumbnail
                    from .object_store import save_image
                    save_image(org, "logo", thumbnail(request.FILES.get("logo")))
                    result = {"ok": True}
                else:
                    result = dispatch(request.user, request.POST.get("action"), request.POST, org_id, repo_id)
            messages.success(request, "Changes saved.")
            if request.POST.get("action") == "organization.save" and not org_id:
                return redirect("organization", org_id=result["id"])
            if request.POST.get("action") in ("organization.delete", "organization.leave"):
                return redirect("collaboration")
        except (ValidationError, IntegrityError, ValueError, KeyError) as error:
            if request.POST.get("action") == "organization.save" and not org_id:
                form = OrganizationForm(request.POST)
                form.add_error(None, str(error))
                return render(request, "dashboard/collaboration.html", collaboration_context(request.user, form))
            messages.error(request, str(error))
        return redirect(request.path)
    context = collaboration_context(request.user, section=section)
    if org_id:
        context.update(org_data(request.user, org_id))
        context.update(title=context["organization"].name, organization_form=OrganizationForm(instance=context["organization"]))
        return render(request, "dashboard/organization.html", context)
    if repo_id:
        repo = repositories.access(request.user, repo_id, "admin")
        context.update(title="Collaborators and Teams", repo=repo, repo_tab="settings", can_manage=True,
            collaborators=repo.collaborator_set.select_related("account"),
            invitations=RepositoryInvitation.objects.filter(repository=repo).order_by("-created")[:100],
            teams=repo.organization.teams.all() if repo.organization_id else [],
            grants=TeamRepositoryPermission.objects.filter(repository=repo).select_related("team"),
            rules=[dict(rule=r, form=ProtectionForm(instance=r)) for r in BranchProtectionRule.objects.filter(repository=repo)])
        return render(request, "dashboard/collaborators.html", context)
    return render(request, "dashboard/collaboration.html", context)


def collaboration_context(actor, organization_form=None, section=None):
    return dict(
        title="Collaboration", active_section=section,
        org_roles=OrganizationMembership.Role.choices,
        repo_roles=[(role, role.title()) for role in permissions.ROLES if role],
        organization_form=organization_form or OrganizationForm(),
        team_form=TeamForm(), protection_form=ProtectionForm(),
        memberships=OrganizationMembership.objects.filter(account=actor).select_related("organization"),
        invitations=pending(actor),
        teams=TeamMembership.objects.filter(account=actor).select_related("team__organization"),
        notifications=Notification.objects.filter(account=actor).order_by("-created")[:100],
    )


def namespace_repository(request, namespace, name):
    repo = get_object_or_404(repositories.visible(request.user).filter(
        Q(owner__username__iexact=namespace) | Q(organization__slug__iexact=namespace)), name_key=name.casefold())
    from .repo_views import detail
    return detail(request, repo.pk)


@login_required
def organization_logo(request, org_id):
    org = service.org_access(request.user, org_id)
    from .object_store import read_image
    if not org.logo and not org.logo_storage:
        raise Http404
    return HttpResponse(read_image(org, "logo"), content_type="image/png")
