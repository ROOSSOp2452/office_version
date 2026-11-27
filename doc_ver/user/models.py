import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower
from django.utils.crypto import salted_hmac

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
    REQUIRED_FIELDS = ["email", "mobile"]

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("username"), name="account_login_name"),
            models.UniqueConstraint(Lower("email"), name="account_email"),
        ]

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"updated_at"}
        super().save(*args, **kwargs)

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
    owner = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="repositories")
    name_key = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    public = models.BooleanField(default=False)
    status = models.CharField(max_length=16, default="ACTIVE")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["owner", "name_key"], name="owner_repo_name")]


class Collaborator(models.Model):
    class Role(models.TextChoices):
        READ = "read", "Reader"
        WRITE = "write", "Editor"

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
    data = models.BinaryField()
    size = models.PositiveBigIntegerField()
    message = models.CharField(max_length=240)
    author = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    approved_by = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name="+")
    approved = models.BooleanField(default=False)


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


class MergeRequest(models.Model):
    repository = models.ForeignKey(ManagedRepository,on_delete=models.CASCADE)
    author = models.ForeignKey(Account,null=True,on_delete=models.SET_NULL)
    source = models.CharField(max_length=100)
    target = models.CharField(max_length=100)
    source_head = models.CharField(max_length=64)
    target_head = models.CharField(max_length=64)
    status = models.CharField(max_length=12,default="Open")
    created = models.DateTimeField(auto_now_add=True)
