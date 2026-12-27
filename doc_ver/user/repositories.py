import uuid
from hashlib import sha256

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404

from folio.models import TrackedFile
from .models import Account, Activity, Collaborator, ManagedRepository, Version
from .packages import validate_package


def can_write(account, repo):
    from .permissions import allows
    return allows(account, repo, "write")


def visible(account):
    from .permissions import visible as permitted
    return permitted(account)


def access(account, pk, role="read"):
    from .permissions import require
    repo = get_object_or_404(visible(account), pk=pk)
    if repo.status == "ARCHIVED" and role in ("write", "triage"):
        raise PermissionDenied("Unarchive this repository before changing repository content.")
    require(account, repo, "admin" if role == "owner" else role)
    return repo


def lock_owner(repo):
    from .models import Organization
    if repo.organization_id:
        Organization.objects.select_for_update().get(pk=repo.organization_id)
    else:
        Account.objects.select_for_update().get(pk=repo.owner_id)
    return ManagedRepository.objects.select_for_update().get(pk=repo.pk)


def record(account, repo, action, previous=None, updated=None):
    Activity.objects.create(actor=account, repository=repo, action=action)
    from .models import AuditLog
    AuditLog.objects.create(actor=account, repository=repo, organization_id=repo.organization_id,
                           action=action, resource=f"repository:{repo.pk}", previous=previous or {}, updated=updated or {})


@transaction.atomic
def save_repository(account, fields, pk=None, root_path=None):
    from folio.repository_urls import component
    try:
        component(fields['name'])
    except ValueError as error:
        raise ValidationError(str(error)) from None
    from .models import Organization
    from .permissions import can_create
    Account.objects.select_for_update().get(pk=account.pk, status=Account.State.ACTIVE)
    if pk:
        repo = lock_owner(access(account, pk, "maintain"))
        if repo.status == "ARCHIVED":
            raise ValidationError("Unarchive this repository before editing its settings.")
        scope = ManagedRepository.objects.filter(organization_id=repo.organization_id, owner_id=repo.owner_id)
    else:
        org = fields.get("organization")
        if org:
            org = Organization.objects.select_for_update().get(pk=getattr(org, "pk", org))
            if not can_create(account, org):
                raise PermissionDenied
            scope, limit = org.repositories, org.repository_limit
        else:
            scope, limit = account.repositories, settings.REPOSITORY_LIMIT
        if scope.count() >= limit:
            raise ValidationError("Repository limit reached.")
        repo = ManagedRepository(owner=None if org else account, organization=org, created_by=account,
            root_path=root_path or "remote/" + uuid.uuid4().hex)
    previous = {"name": repo.name, "visibility": repo.visibility, "description": repo.description} if pk else {}
    repo.name_key = fields["name"].casefold()
    if scope.filter(name_key=repo.name_key).exclude(pk=pk).exists():
        raise ValidationError("This owner already has a repository with this name.")
    visibility = fields.get("visibility") or ("public" if fields.get("public") else "private")
    if visibility not in ("private", "public", "internal") or (visibility == "internal" and not repo.organization_id):
        raise ValidationError("Internal visibility requires an organization.")
    if pk and visibility != repo.visibility:
        access(account, pk, "admin")
    repo.name, repo.description = fields["name"], fields.get("description", "")
    repo.visibility, repo.public = visibility, visibility == "public"
    repo.save()
    record(account, repo, "Updated repository" if pk else "Created repository", previous, {"name": repo.name, "visibility": repo.visibility, "description": repo.description})
    return repo


def bytes_used(versions):
    return versions.aggregate(total=Sum("size", default=0))["total"]


def usage(used, limit):
    percent = used * 100 // limit
    return {"used": used, "limit": limit, "free": max(0, limit-used), "percent": percent,
            "warning": next((n for n in (100, 90, 80) if percent >= n), None)}


def repo_versions(repo):
    return Version.objects.filter(file__repository=repo)


def owner_versions(owner):
    return Version.objects.filter(file__repository__managedrepository__owner=owner)


def storage_by_repository(owner):
    from .graph import branch_versions

    repos = list(owner.repositories.select_related("repositorygraph").annotate(
        used=Sum("trackedfile__snapshot__version__size", default=0),
        documents=Count("trackedfile", distinct=True), versions=Count("trackedfile__snapshot__version")))
    for repo in repos:
        graph = getattr(repo, "repositorygraph", None)
        if graph:
            revisions = branch_versions(repo, graph.nodes)
            repo.used += sum(sum(group.values()) for group in revisions.values())
            repo.versions += sum(len(group) for group in revisions.values())
            if revisions:
                repo.documents += len(revisions.keys() - set(repo.trackedfile_set.values_list("file_path", flat=True)))
        repo.commits = len(graph.nodes) if graph else repo.versions
    return repos


def owner_bytes(owner, current=None, current_extra=None):
    from .graph import extra_usage
    from .models import RepositoryGraph

    from .models import Organization
    if isinstance(owner, Organization):
        graphs = RepositoryGraph.objects.filter(repository__organization=owner)
        total = bytes_used(Version.objects.filter(file__repository__managedrepository__organization=owner))
    else:
        graphs = RepositoryGraph.objects.filter(repository__owner=owner)
        total = bytes_used(owner_versions(owner))
    if current is not None:
        graphs = graphs.exclude(repository=current)
        total += sum(current_extra.values())
    for repo_id, nodes in graphs.values_list("repository_id", "nodes"):
        total += sum(extra_usage(repo_id, nodes).values())
    return total


class Conflict(ValidationError):
    pass


@transaction.atomic
def commit(account, pk, name, data, message, base=None, action=None, update_graph=True):
    repo = lock_owner(access(account, pk, "write"))
    access(account, pk, "write")
    if not Account.objects.filter(pk=account.pk, status=Account.State.ACTIVE, is_active=True).exists():
        raise PermissionDenied
    if update_graph:
        from .permissions import check_branch
        check_branch(account, repo, repo.default_branch)
    validate_package(name, data)
    if len(message) > 240:
        raise ValidationError("Use a commit message of at most 240 characters.")
    file = TrackedFile.objects.filter(repository=repo, file_path=name.casefold()).first()
    history = Version.objects.filter(file=file)
    head = history.defer("data").order_by("-pk").first()
    if base is not None and base != (head.pk if head and file.status != "Deleted" else 0):
        raise Conflict("The remote version changed. Review the latest version before pushing.")
    size, digest = len(data), sha256(data).hexdigest()
    if head and file.status != "Deleted" and head.content_hash == digest:
        return head
    from .graph import extra_usage
    # This revision will become a stored Version even when it already exists on another branch.
    extra = extra_usage(repo, represented=[(name.casefold(), digest)])
    for used, limit, label in (
        (bytes_used(history) + extra.get(name.casefold(), 0), settings.DOCUMENT_BYTES, "Document"),
        (bytes_used(repo_versions(repo)) + sum(extra.values()), settings.REPOSITORY_BYTES, "Repository"),
        (owner_bytes(repo.organization or repo.owner, repo, extra), repo.organization.storage_limit if repo.organization_id else settings.ACCOUNT_BYTES, "Organization" if repo.organization_id else "Account"),
    ):
        if used + size > limit:
            raise ValidationError(f"{label} storage limit exceeded.")
    if file is None:
        file = TrackedFile(repository=repo, file_path=name.casefold(), file_name=name, status="Tracked")
    file.status = "Tracked"
    file.current_hash = digest
    file.save()
    blob = None
    if getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        from .object_store import persist
        blob = persist(repo, digest, data)
    version = Version.objects.create(file=file, snapshot_path="", content_hash=digest, data=b"" if blob else data, blob=blob,
                                     size=size, author=account, message=message or "Document update")
    repo.save(update_fields=["updated"])
    record(account, repo, action or ("Committed new version" if head else "Uploaded document"))
    if update_graph:
        from .graph import web_change
        web_change(repo,version.message,version.created_at,version)
    return version


@transaction.atomic
def remove_working_file(account, pk, name, base, update_graph=True):
    repo = lock_owner(access(account, pk, "write"))
    if update_graph:
        from .permissions import check_branch
        check_branch(account, repo, repo.default_branch)
    file = TrackedFile.objects.filter(repository=repo, file_path=name.casefold()).first()
    if not file or file.status == "Deleted":
        return
    if Version.objects.filter(file=file).order_by("-pk").values_list("pk", flat=True).first() != base:
        raise Conflict("The document changed before the deletion. Pull before pushing.")
    file.status, file.current_hash = "Deleted", ""
    file.save(update_fields=["status", "current_hash"])
    repo.save(update_fields=["updated"])
    record(account, repo, "Committed document removal")
    if update_graph:
        from .graph import web_change
        web_change(repo, "Remove " + name, repo.updated, uploader=account.pk)


@transaction.atomic
def delete_repository(repo):
    repo = lock_owner(repo)
    repo_versions(repo).delete()
    TrackedFile.objects.filter(repository=repo).delete()
    repo.delete()


def document_rows(repo):
    return TrackedFile.objects.filter(repository=repo).annotate(
        size=Sum("snapshot__version__size", default=0), versions=Count("snapshot")
    ).order_by("file_name")
