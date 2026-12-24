import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils.crypto import salted_hmac
from django.utils import timezone

from folio.models import Repository, Snapshot


class Account(AbstractUser):
    class State(models.TextChoices):
        ACTIVE = "ACTIVE"
        DEACTIVATED = "DEACTIVATED"
        PENDING = "PENDING_DELETION"

    email = models.EmailField(unique=True)
    mobile = models.CharField(max_length=16, unique=True)
    status = models.CharField(max_length=20, choices=State, default=State.ACTIVE)
    bio = models.TextField(blank=True)
    timezone = models.CharField(max_length=64, default="UTC")
    updated_at = models.DateTimeField(auto_now=True)
    session_epoch = models.UUIDField(default=uuid.uuid4)
    picture = models.BinaryField(default=bytes, blank=True)
    picture_storage = models.JSONField(default=dict, blank=True)
    REQUIRED_FIELDS = ["email", "mobile"]

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("username"), name="account_login_name"),
            models.UniqueConstraint(Lower("email"), name="account_email"),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        old_name = type(self).objects.filter(pk=self.pk).values_list("username", flat=True).first() if self.pk else None
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"updated_at"}
        super().save(*args, **kwargs)
        from .namespaces import reserve
        reserve(self, self.username, "account")
        if old_name and old_name != self.username:
            from .object_store import rehome_owner
            rehome_owner(self)

    def _get_session_auth_hash(self, secret=None):
        return salted_hmac("user.Account.session", f"{self.password}:{self.session_epoch}",
                           secret=secret, algorithm="sha256").hexdigest()


class DeletionRequest(models.Model):
    account = models.OneToOneField(Account, on_delete=models.CASCADE)
    requested = models.DateTimeField()
    expires = models.DateTimeField(db_index=True)


class DeletedAccount(models.Model):
    status = models.CharField(max_length=8, default="DELETED")
    completed = models.DateTimeField(auto_now_add=True)


class ManagedRepository(Repository):
    clone_identity = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    owner = models.ForeignKey(Account, null=True, blank=True, on_delete=models.CASCADE, related_name="repositories")
    organization = models.ForeignKey("Organization", null=True, blank=True, on_delete=models.PROTECT, related_name="repositories")
    created_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name="created_repositories")
    visibility = models.CharField(max_length=8, default="private", choices=[(v, v.title()) for v in ("private", "public", "internal")])
    default_branch = models.CharField(max_length=100, default="main")
    name_key = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    public = models.BooleanField(default=False)
    status = models.CharField(max_length=16, default="ACTIVE")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "name_key"], name="owner_repo_name"),
            models.UniqueConstraint(fields=["organization", "name_key"], name="org_repo_name"),
            models.CheckConstraint(condition=(models.Q(owner__isnull=False, organization__isnull=True) | models.Q(owner__isnull=True, organization__isnull=False)), name="repo_exactly_one_owner"),
            models.CheckConstraint(condition=~models.Q(visibility="internal", organization__isnull=True), name="internal_requires_org")]

    @property
    def namespace(self):
        return self.organization.slug if self.organization_id else self.owner.username


class Collaborator(models.Model):
    class Role(models.TextChoices):
        READ = "read", "Reader"
        TRIAGE = "triage", "Triage"
        WRITE = "write", "Editor"
        MAINTAIN = "maintain", "Maintainer"
        ADMIN = "admin", "Administrator"

    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    role = models.CharField(max_length=8, choices=Role)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repository", "account"], name="repo_member")]


class RepositoryVisit(models.Model):
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    accessed = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repository", "account"], name="repository_visit")]


class Version(Snapshot):
    blob = models.ForeignKey("GraphObject", null=True, blank=True, on_delete=models.PROTECT, related_name="versions")
    data = models.BinaryField()
    size = models.PositiveBigIntegerField()
    message = models.CharField(max_length=240)
    author = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    approved_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name="+")
    approved = models.BooleanField(default=False)

    @property
    def content(self):
        if self.blob_id:
            from .object_store import read
            if self.blob.repository_id != self.file.repository_id or self.blob.digest != self.content_hash:
                raise ValueError("Document storage reference does not match its repository.")
            return read(self.blob)
        return bytes(self.data)


class Activity(models.Model):
    actor = models.ForeignKey(Account, on_delete=models.CASCADE)
    repository = models.ForeignKey(ManagedRepository, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["actor", "created"])]


class Verification(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    field = models.CharField(max_length=8)
    target = models.CharField(max_length=254)
    digest = models.CharField(max_length=128)
    expires = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["account", "field"], name="contact_challenge")]


class LoginWindow(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    attempts = models.PositiveIntegerField(default=0)
    expires = models.DateTimeField(db_index=True)


class DesktopToken(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    expires = models.DateTimeField()
    session_hash = models.CharField(max_length=64)


class DesktopSession(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    epoch = models.CharField(max_length=128)
    code = models.CharField(max_length=128, null=True, unique=True)
    challenge = models.CharField(max_length=64)
    access = models.CharField(max_length=128, null=True, unique=True)
    refresh = models.CharField(max_length=128, null=True, unique=True)
    access_expires = models.DateTimeField(null=True)
    expires = models.DateTimeField()


class RepositoryGraph(models.Model):
    repository = models.OneToOneField(ManagedRepository, on_delete=models.CASCADE)
    nodes = models.JSONField(default=dict)
    refs = models.JSONField(default=dict)


class GraphObject(models.Model):
    uploaded_at = models.DateTimeField(default=timezone.now, editable=False)
    storage_alias = models.CharField(max_length=100,blank=True)
    storage_name = models.TextField(blank=True)
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64)
    data = models.BinaryField()
    size = models.PositiveIntegerField()

    class Meta:
        unique_together = [("repository", "digest")]


class PendingObjectDeletion(models.Model):
    storage_alias = models.CharField(max_length=100)
    storage_name = models.TextField()


class PendingUpload(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    descriptor = models.JSONField()
    expires = models.DateTimeField(db_index=True)


class CommitMetadata(models.Model):
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    key = models.CharField(max_length=64)
    uploaded_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repository", "key"], name="repo_commit_metadata")]


class MergeRequest(models.Model):
    repository = models.ForeignKey(ManagedRepository,on_delete=models.CASCADE)
    author = models.ForeignKey(Account,null=True,on_delete=models.SET_NULL)
    source = models.CharField(max_length=100)
    target = models.CharField(max_length=100)
    source_head = models.CharField(max_length=64)
    target_head = models.CharField(max_length=64)
    status = models.CharField(max_length=12,default="Open")
    created = models.DateTimeField(auto_now_add=True)


class Organization(models.Model):
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=150, unique=True)
    email = models.EmailField()
    description = models.TextField(blank=True)
    logo = models.BinaryField(default=bytes, blank=True)
    logo_storage = models.JSONField(default=dict, blank=True)
    website = models.URLField(blank=True)
    visibility = models.CharField(max_length=8, default="private", choices=[("private", "Private"), ("public", "Public")])
    default_permission = models.CharField(max_length=8, blank=True, default="", choices=[("", "None"), *Collaborator.Role.choices])
    members_can_create = models.BooleanField(default=False)
    repository_limit = models.PositiveIntegerField(default=100)
    member_limit = models.PositiveIntegerField(default=100)
    storage_limit = models.PositiveBigIntegerField(default=2 * 1024**3)
    created_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("slug"), name="organization_slug_ci")]

    @transaction.atomic
    def save(self, *args, **kwargs):
        old_slug = type(self).objects.filter(pk=self.pk).values_list("slug", flat=True).first() if self.pk else None
        self.slug = self.slug.lower()
        super().save(*args, **kwargs)
        from .namespaces import reserve
        reserve(self, self.slug, "organization")
        if old_slug and old_slug != self.slug:
            from .object_store import rehome_owner
            rehome_owner(self)

    def __str__(self):
        return self.name


class OrganizationMembership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Member"
        OUTSIDE = "outside", "Outside collaborator"
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="organization_memberships")
    role = models.CharField(max_length=8, choices=Role, default=Role.MEMBER)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "account"], name="org_member_unique")]


class OrganizationTeam(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=150)
    description = models.TextField(blank=True)
    visibility = models.CharField(max_length=8, default="visible", choices=[("visible", "Visible"), ("secret", "Secret")])
    created_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "slug"], name="org_team_slug")]


class TeamMembership(models.Model):
    team = models.ForeignKey(OrganizationTeam, on_delete=models.CASCADE, related_name="memberships")
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    maintainer = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["team", "account"], name="team_member_unique")]


class TeamRepositoryPermission(models.Model):
    team = models.ForeignKey(OrganizationTeam, on_delete=models.CASCADE)
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    role = models.CharField(max_length=8, choices=Collaborator.Role)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["team", "repository"], name="team_repo_unique")]


class Invitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        CANCELLED = "cancelled", "Cancelled"
    email = models.EmailField(db_index=True)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    expires = models.DateTimeField()
    invited_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class OrganizationInvitation(Invitation):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE)
    role = models.CharField(max_length=8, choices=OrganizationMembership.Role, default="member")


class RepositoryInvitation(Invitation):
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    role = models.CharField(max_length=8, choices=Collaborator.Role, default="read")


class RepositoryTransfer(Invitation):
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    destination_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.CASCADE, related_name="incoming_transfers")
    destination_organization = models.ForeignKey(Organization, null=True, blank=True, on_delete=models.CASCADE)
    source_owner_id = models.PositiveBigIntegerField(null=True)
    source_organization_id = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(models.Q(destination_account__isnull=False, destination_organization__isnull=True) | models.Q(destination_account__isnull=True, destination_organization__isnull=False)), name="transfer_one_destination")]


class BranchProtectionRule(models.Model):
    repository = models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)
    pattern = models.CharField(max_length=100)
    prevent_direct_push = models.BooleanField(default=True)
    require_merge_request = models.BooleanField(default=True)
    minimum_approvals = models.PositiveSmallIntegerField(default=1)
    prevent_self_approval = models.BooleanField(default=True)
    prevent_deletion = models.BooleanField(default=True)
    allowed_pushers = models.ManyToManyField(Account, blank=True, related_name="+")
    allowed_mergers = models.ManyToManyField(Account, blank=True, related_name="+")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repository", "pattern"], name="branch_rule_unique")]


class MergeApproval(models.Model):
    request = models.ForeignKey(MergeRequest, on_delete=models.CASCADE, related_name="approvals")
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    source_head = models.CharField(max_length=64)
    target_head = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["request", "account"], name="merge_approval_unique")]


class AuditLog(models.Model):
    actor = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    organization = models.ForeignKey(Organization, null=True, on_delete=models.SET_NULL)
    repository = models.ForeignKey(ManagedRepository, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    resource = models.CharField(max_length=254)
    previous = models.JSONField(default=dict)
    updated = models.JSONField(default=dict)
    created = models.DateTimeField(auto_now_add=True, db_index=True)


class Notification(models.Model):
    account = models.ForeignKey(Account, on_delete=models.CASCADE)
    message = models.CharField(max_length=254)
    url = models.CharField(max_length=254, blank=True)
    read = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)


class OwnerNamespace(models.Model):
    """A shared unique index for personal and organization URL namespaces."""
    key = models.CharField(max_length=150, primary_key=True)
    account = models.OneToOneField(Account, null=True, blank=True, on_delete=models.CASCADE)
    organization = models.OneToOneField(Organization, null=True, blank=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.CheckConstraint(condition=(models.Q(account__isnull=False, organization__isnull=True) | models.Q(account__isnull=True, organization__isnull=False)), name="namespace_one_owner")]
