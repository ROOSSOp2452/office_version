"""Transactional collaboration operations shared by dashboard and API."""
import uuid
from datetime import timedelta
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email, validate_slug
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from .models import (Account, Organization, OrganizationMembership, OrganizationInvitation,
    OrganizationTeam, TeamMembership, TeamRepositoryPermission, RepositoryInvitation,
    RepositoryTransfer, Collaborator, AuditLog, Notification, BranchProtectionRule)
from . import permissions, repositories


def log(actor, action, org=None, repo=None, previous=None, updated=None, resource=""):
    AuditLog.objects.create(actor=actor, action=action, organization=org, repository=repo,
        resource=resource or (f"repository:{repo.pk}" if repo else f"organization:{org.pk}"),
        previous=previous or {}, updated=updated or {})


def notify(account, message, url="/dashboard/collaboration/"):
    Notification.objects.create(account=account, message=message[:254], url=url)


def org_access(actor, pk, manage=False, owner=False):
    org = get_object_or_404(Organization, pk=pk)
    role = permissions.organization_role(actor, org)
    if not role or role == "outside":
        from django.http import Http404
        if org.visibility != "public" or manage or owner:
            raise Http404
    if (manage and role not in ("owner", "admin")) or (owner and role != "owner"):
        raise PermissionDenied
    return org


@transaction.atomic
def save_organization(actor, data, pk=None):
    if not permissions.active(actor):
        raise PermissionDenied
    Account.objects.select_for_update().get(pk=actor.pk)
    org = org_access(actor, pk, manage=True) if pk else Organization(created_by=actor,
        repository_limit=getattr(settings, "ORGANIZATION_REPOSITORY_LIMIT", 100),
        member_limit=getattr(settings, "ORGANIZATION_MEMBER_LIMIT", 100),
        storage_limit=getattr(settings, "ORGANIZATION_STORAGE_BYTES", 2 * 1024**3))
    slug = str(data.get("slug", org.slug)).lower().strip()
    validate_slug(slug)
    if not slug or Account.objects.filter(username__iexact=slug).exists():
        raise ValidationError("Choose an organization slug distinct from all usernames.")
    if Organization.objects.filter(slug__iexact=slug).exclude(pk=pk).exists():
        raise ValidationError("This organization slug is already in use.")
    org.slug = slug
    for key in ("name", "email", "description", "website", "visibility", "default_permission", "members_can_create"):
        if key in data:
            setattr(org, key, data[key])
    org.full_clean(exclude=["logo"])
    org.save()
    if not pk:
        OrganizationMembership.objects.create(organization=org, account=actor, role="owner")
    log(actor, "organization.updated" if pk else "organization.created", org, updated={"slug": slug})
    return org


@transaction.atomic
def change_member(actor, org_id, account_id, role=None):
    if int(account_id) == actor.pk and role is None:
        org = get_object_or_404(Organization, pk=org_id, memberships__account=actor)
    else:
        org = org_access(actor, org_id, manage=True)
    Organization.objects.select_for_update().get(pk=org.pk)
    member = get_object_or_404(OrganizationMembership, organization=org, account_id=account_id)
    own_leave = member.account_id == actor.pk and role is None
    actor_role = permissions.organization_role(actor, org)
    if not own_leave and actor_role not in ("owner", "admin"):
        raise PermissionDenied
    if not own_leave and (member.role == "owner" or role == "owner") and actor_role != "owner":
        raise PermissionDenied("Only owners can manage ownership.")
    if member.role == "owner" and role != "owner" and org.memberships.filter(role="owner").count() == 1:
        raise ValidationError("Transfer ownership before removing or demoting the sole owner.")
    if role and role not in OrganizationMembership.Role.values:
        raise ValidationError("Invalid organization role.")
    previous = member.role
    if role:
        member.role = role
        member.save()
    else:
        member.delete()
    if role not in ("owner", "admin", "member"):
        TeamMembership.objects.filter(team__organization=org, account_id=account_id).delete()
    log(actor, "member.role" if role else "member.removed", org, previous={"role": previous},
        updated={"role": role, "account": account_id})
    notify(member.account, f"Your access to {org.name} changed to {role or 'removed'}.")


@transaction.atomic
def transfer_organization(actor, org_id, account_id):
    org = org_access(actor, org_id, owner=True)
    Organization.objects.select_for_update().get(pk=org.pk)
    if actor.pk == int(account_id):
        raise ValidationError("Choose another member.")
    member = get_object_or_404(org.memberships, account_id=account_id, account__is_active=True, account__status="ACTIVE")
    member.role = "owner"
    member.save()
    change_member(actor, org_id, actor.pk, "admin")
    log(actor, "organization.ownership_transferred", org, updated={"owner": member.account_id})


def email_for(identifier):
    account = Account.objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier),
        status="ACTIVE", is_active=True).first()
    email = account.email if account else identifier.strip().lower()
    validate_email(email)
    return email, account


def deliver(invitation, name):
    account = Account.objects.filter(email__iexact=invitation.email).first()
    if account:
        notify(account, f"Invitation to {name}")
    # A failed mail delivery must not roll back a valid invitation; resend is supported.
    transaction.on_commit(lambda: send_mail("Doc-Ver collaboration invitation",
        f"You have been invited to {name}. Sign in with {invitation.email} and open Dashboard > Invitations. "
        f"This invitation expires on {invitation.expires:%Y-%m-%d}.",
        settings.DEFAULT_FROM_EMAIL, [invitation.email], fail_silently=True))


@transaction.atomic
def invite(actor, kind, resource_id, identifier, role):
    if kind == "organization":
        org = org_access(actor, resource_id, manage=True)
        Organization.objects.select_for_update().get(pk=org.pk)
        if role not in OrganizationMembership.Role.values or (role == "owner" and permissions.organization_role(actor, org) != "owner"):
            raise PermissionDenied
        model, scope, name = OrganizationInvitation, {"organization": org}, org.name
    elif kind == "repository":
        repo = repositories.lock_owner(repositories.access(actor, resource_id, "admin"))
        if role not in Collaborator.Role.values:
            raise ValidationError("Invalid repository role.")
        model, scope, name = RepositoryInvitation, {"repository": repo}, repo.name
        org = repo.organization
    else:
        raise ValidationError("Invalid invitation type.")
    email, account = email_for(identifier)
    model.objects.filter(**scope, email__iexact=email, status="pending").update(status="cancelled")
    invitation = model.objects.create(**scope, email=email, role=role, invited_by=actor,
        expires=timezone.now() + timedelta(days=7))
    log(actor, "invitation.created", org, repo=scope.get("repository"), updated={"email": email, "role": role})
    deliver(invitation, name)
    return invitation


INVITATIONS = {"organization": OrganizationInvitation, "repository": RepositoryInvitation, "transfer": RepositoryTransfer}


@transaction.atomic
def invitation_action(actor, kind, token, action):
    if not permissions.active(actor) or kind not in INVITATIONS:
        raise PermissionDenied
    item = get_object_or_404(INVITATIONS[kind].objects.select_for_update(), token=token)
    if action in ("cancel", "resend"):
        if kind == "organization":
            org_access(actor, item.organization_id, manage=True)
            if item.role == "owner":
                org_access(actor, item.organization_id, owner=True)
        else:
            repositories.access(actor, item.repository_id, "admin")
    elif item.email.casefold() != actor.email.casefold():
        from django.http import Http404
        raise Http404
    if action == "resend" and item.status == "expired":
        item.status = "pending"
        item.expires = timezone.now() + timedelta(days=7)
    if item.status != "pending":
        raise repositories.Conflict("This invitation has already been used.")
    if item.expires <= timezone.now():
        item.status = "expired"
        item.save()
        return item
    if action == "resend":
        item.token, item.expires = uuid.uuid4(), timezone.now() + timedelta(days=7)
        item.save()
        deliver(item, "Doc-Ver collaboration")
        return item
    if action not in ("accept", "decline", "cancel"):
        raise ValidationError("Unknown invitation operation.")
    if action == "accept":
        if kind == "organization":
            if not item.invited_by or permissions.organization_role(item.invited_by, item.organization_id) not in ("owner", "admin"):
                raise PermissionDenied("The inviter no longer has permission.")
            if item.role == "owner" and permissions.organization_role(item.invited_by, item.organization_id) != "owner":
                raise PermissionDenied
        elif kind == "repository":
            if not item.invited_by or not permissions.allows(item.invited_by, item.repository, "admin"):
                raise PermissionDenied("The inviter no longer has permission.")
        if kind == "organization":
            org = Organization.objects.select_for_update().get(pk=item.organization_id)
            existing = org.memberships.filter(account=actor).first()
            if not existing and org.memberships.count() >= org.member_limit:
                raise ValidationError("Organization member limit reached.")
            if not existing:
                OrganizationMembership.objects.create(organization=org, account=actor, role=item.role)
            log(actor, "invitation.accepted", org)
        elif kind == "repository":
            repo = repositories.lock_owner(item.repository)
            Collaborator.objects.update_or_create(repository=repo, account=actor, defaults={"role": item.role})
            log(actor, "repository.access_granted", repo=repo, org=repo.organization, updated={"role": item.role})
        else:
            accept_transfer(actor, item)
    item.status = {"accept": "accepted", "decline": "declined", "cancel": "cancelled"}[action]
    item.save()
    return item


@transaction.atomic
def save_team(actor, org_id, data, pk=None):
    org = org_access(actor, org_id, manage=True)
    team = get_object_or_404(OrganizationTeam, pk=pk, organization=org) if pk else OrganizationTeam(organization=org, created_by=actor)
    for key in ("name", "slug", "description", "visibility"):
        if key in data:
            setattr(team, key, data[key])
    team.slug = team.slug.lower()
    team.full_clean()
    team.save()
    log(actor, "team.updated" if pk else "team.created", org, updated={"team": team.pk})
    return team


@transaction.atomic
def team_member(actor, team_id, account_id, remove=False, maintainer=False):
    team = get_object_or_404(OrganizationTeam, pk=team_id)
    org_access(actor, team.organization_id)
    if permissions.organization_role(actor, team.organization_id) not in ("owner", "admin") and not team.memberships.filter(account=actor, maintainer=True).exists():
        raise PermissionDenied
    Organization.objects.select_for_update().get(pk=team.organization_id)
    get_object_or_404(OrganizationMembership, organization=team.organization, account_id=account_id, role__in=["owner", "admin", "member"])
    if remove:
        team.memberships.filter(account_id=account_id).delete()
    else:
        team.memberships.update_or_create(account_id=account_id, defaults={"maintainer": maintainer})
    log(actor, "team.membership_changed", team.organization, updated={"team": team.pk, "account": account_id, "removed": remove})


@transaction.atomic
def team_access(actor, repository_id, team_id, role=None):
    repo = repositories.lock_owner(repositories.access(actor, repository_id, "admin"))
    team = get_object_or_404(OrganizationTeam, pk=team_id, organization_id=repo.organization_id)
    if not repo.organization_id:
        raise ValidationError("Teams require an organization repository.")
    if role:
        if role not in Collaborator.Role.values:
            raise ValidationError("Invalid role.")
        TeamRepositoryPermission.objects.update_or_create(repository=repo, team=team, defaults={"role": role})
    else:
        TeamRepositoryPermission.objects.filter(repository=repo, team=team).delete()
    log(actor, "team.repository_access", repo.organization, repo, updated={"team": team.pk, "role": role})


@transaction.atomic
def collaborator(actor, repository_id, account_id, role=None):
    repo = repositories.lock_owner(repositories.access(actor, repository_id, "admin"))
    member = get_object_or_404(Collaborator, repository=repo, account_id=account_id)
    previous = member.role
    if role:
        if role not in Collaborator.Role.values:
            raise ValidationError("Invalid role.")
        member.role = role
        member.save()
    else:
        member.delete()
    notify(member.account, f"Your access to {repo.name} changed to {role or 'removed'}.")
    log(actor, "repository.access_changed", repo.organization, repo,
        previous={"role": previous}, updated={"account": account_id, "role": role})


@transaction.atomic
def request_transfer(actor, repository_id, destination, organization=False):
    repo = repositories.lock_owner(repositories.access(actor, repository_id, "admin"))
    if organization:
        org = get_object_or_404(Organization.objects.filter(
            Q(visibility="public") | Q(memberships__account=actor)).distinct(), slug__iexact=destination)
        owner = org.memberships.filter(role="owner", account__is_active=True, account__status="ACTIVE").select_related("account").first()
        if not owner:
            raise ValidationError("Destination has no active owner.")
        target, email = {"destination_organization": org}, owner.account.email
    else:
        user = get_object_or_404(Account, username__iexact=destination, is_active=True, status="ACTIVE")
        target, email = {"destination_account": user}, user.email
    RepositoryTransfer.objects.filter(repository=repo, status="pending").update(status="cancelled")
    item = RepositoryTransfer.objects.create(repository=repo, invited_by=actor, email=email,
        source_owner_id=repo.owner_id, source_organization_id=repo.organization_id,
        expires=timezone.now()+timedelta(days=7), **target)
    deliver(item, f"ownership of {repo.name}")
    return item


def accept_transfer(actor, item):
    from .graph import extra_usage
    repo = repositories.lock_owner(item.repository)
    if (repo.owner_id, repo.organization_id) != (item.source_owner_id, item.source_organization_id):
        raise repositories.Conflict("Repository ownership changed; request a new transfer.")
    if not item.invited_by or not permissions.allows(item.invited_by, repo, "admin"):
        raise PermissionDenied("The initiator no longer has transfer permission.")
    org = item.destination_organization
    if org:
        org_access(actor, org.pk, owner=True)
        Organization.objects.select_for_update().get(pk=org.pk)
        scope, limit, storage = org.repositories, org.repository_limit, org.storage_limit
        owner = org
    else:
        if actor.pk != item.destination_account_id:
            raise PermissionDenied
        Account.objects.select_for_update().get(pk=actor.pk)
        scope, limit, storage, owner = actor.repositories, settings.REPOSITORY_LIMIT, settings.ACCOUNT_BYTES, actor
    if scope.filter(name_key=repo.name_key).exclude(pk=repo.pk).exists() or scope.exclude(pk=repo.pk).count() >= limit:
        raise repositories.Conflict("Destination name or repository quota conflicts.")
    size = repositories.bytes_used(repositories.repo_versions(repo)) + sum(extra_usage(repo).values())
    if size > settings.REPOSITORY_BYTES or repositories.owner_bytes(owner) + size > storage:
        raise ValidationError("Destination storage quota exceeded.")
    previous = {"owner": repo.owner_id, "organization": repo.organization_id}
    repo.owner, repo.organization = (None if org else actor), org
    if not org and repo.visibility == "internal":
        repo.visibility = "private"
    repo.save()
    from .object_store import rehome_repository
    rehome_repository(repo)
    TeamRepositoryPermission.objects.filter(repository=repo).delete()
    RepositoryInvitation.objects.filter(repository=repo, status="pending").update(status="cancelled")
    log(actor, "repository.transferred", org, repo, previous=previous,
        updated={"owner": repo.owner_id, "organization": repo.organization_id})


@transaction.atomic
def delete_organization(actor, org_id):
    org = org_access(actor, org_id, owner=True)
    Organization.objects.select_for_update().get(pk=org.pk)
    if org.repositories.exists():
        raise ValidationError("Transfer or delete the organization's repositories first.")
    log(actor, "organization.deleted", org, previous={"slug": org.slug})
    org.delete()
