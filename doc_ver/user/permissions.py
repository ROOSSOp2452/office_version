"""One source of truth for repository and branch authorization."""
from fnmatch import fnmatchcase
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from .models import (Account, ManagedRepository, OrganizationMembership,
                     TeamRepositoryPermission, BranchProtectionRule)

ROLES = {"": 0, "read": 1, "triage": 2, "write": 3, "maintain": 4, "admin": 5}


def active(account):
    return account.is_authenticated and account.is_active and account.status == Account.State.ACTIVE


def organization_role(account, organization):
    if not active(account):
        return ""
    return OrganizationMembership.objects.filter(organization=organization, account=account).values_list("role", flat=True).first() or ""


def can_create(account, organization):
    role = organization_role(account, organization)
    return role in ("owner", "admin") or (role == "member" and organization.members_can_create)


def effective_role(account, repo):
    roles = ["read" if repo.public else ""]
    if not active(account):
        return roles[0] if not account.is_authenticated else ""
    if repo.owner_id == account.pk:
        return "admin"
    org_role = organization_role(account, repo.organization_id) if repo.organization_id else ""
    if org_role in ("owner", "admin"):
        return "admin"
    if org_role == "member":
        roles.append(repo.organization.default_permission)
        if repo.visibility == "internal":
            roles.append("read")
        roles.extend(TeamRepositoryPermission.objects.filter(repository=repo,
            team__organization_id=repo.organization_id, team__memberships__account=account).values_list("role", flat=True))
    roles.extend(repo.collaborator_set.filter(account=account).values_list("role", flat=True))
    return max(roles, key=lambda role: ROLES.get(role, 0))


def allows(account, repo, role="read"):
    return ROLES[effective_role(account, repo)] >= ROLES[role]


def require(account, repo, role):
    if not allows(account, repo, role):
        raise PermissionDenied("Insufficient repository permission.")


def visible(account):
    repos = ManagedRepository.objects.filter(status__in=("ACTIVE", "ARCHIVED"))
    if not active(account):
        return repos.filter(status="ACTIVE", public=True) if not account.is_authenticated else repos.none()
    memberships = OrganizationMembership.objects.filter(account=account)
    admins = memberships.filter(role__in=["owner", "admin"]).values("organization_id")
    members = memberships.filter(role="member").values("organization_id")
    teams = TeamRepositoryPermission.objects.filter(team__memberships__account=account,
        team__organization_id__in=members, repository__organization_id__in=members).values("repository_id")
    active_access = (Q(public=True) | Q(owner=account) | Q(collaborator__account=account) |
        Q(organization_id__in=admins) | Q(pk__in=teams) |
        (Q(organization_id__in=members) & (Q(visibility="internal") | ~Q(organization__default_permission=""))))
    admin_access = Q(owner=account) | Q(collaborator__account=account, collaborator__role="admin") | Q(organization_id__in=admins)
    return repos.filter((Q(status="ACTIVE") & active_access) | (Q(status="ARCHIVED") & admin_access)).distinct()


def branch_rules(repo, branch):
    return [r for r in BranchProtectionRule.objects.filter(repository=repo) if fnmatchcase(branch, r.pattern)]


def check_branch(account, repo, branch, operation="push", review=None):
    require(account, repo, "write")
    for rule in branch_rules(repo, branch):
        if operation == "delete" and rule.prevent_deletion:
            raise PermissionDenied("Protected branches cannot be deleted or renamed.")
        allowed = rule.allowed_mergers if operation == "merge" else rule.allowed_pushers
        if allowed.exists() and not allowed.filter(pk=account.pk).exists():
            raise PermissionDenied("This branch restricts who may push or merge.")
        if operation == "push" and (rule.prevent_direct_push or rule.require_merge_request):
            raise PermissionDenied("Use an approved merge request for this protected branch.")
        if operation == "merge":
            if not review or review.status != "Open" or review.repository_id != repo.pk or review.target != branch:
                raise PermissionDenied("An open merge request is required.")
            approvals = review.approvals.filter(source_head=review.source_head, target_head=review.target_head)
            if rule.prevent_self_approval:
                approvals = approvals.exclude(account_id=review.author_id)
            count = sum(allows(a.account, repo, "triage") for a in approvals.select_related("account"))
            if count < rule.minimum_approvals:
                raise PermissionDenied("More approvals are required before merging.")
