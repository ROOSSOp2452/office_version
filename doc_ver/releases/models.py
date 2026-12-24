from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q

version_validator = RegexValidator(r"\A(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})(?:-(?:alpha|beta|rc)\.[1-9][0-9]{0,3})?\Z", "Use a version such as 1.2.3 or 1.2.3-beta.1.")
PLATFORMS = [(p, p.title()) for p in ("windows", "linux")]
STATES = [(s, s.title()) for s in ("queued", "running", "succeeded", "failed", "cancelled")]


class ApplicationRelease(models.Model):
    version = models.CharField(max_length=40, unique=True, validators=[version_validator])
    title = models.CharField(max_length=160)
    notes = models.TextField(blank=True)
    channel = models.CharField(max_length=8, choices=[(s, s.title()) for s in ("stable", "beta", "alpha")], default="stable")
    status = models.CharField(max_length=12, choices=[(s, s.title()) for s in ("draft", "published", "withdrawn")], default="draft")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    is_latest = models.BooleanField(default=False)
    mandatory_update = models.BooleanField(default=False)
    manifest = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["channel"], condition=Q(is_latest=True), name="one_latest_per_channel"),
                       models.CheckConstraint(condition=Q(is_latest=False) | Q(status="published"), name="latest_is_published")]

    def __str__(self):
        return self.version


class ReleaseArtifact(models.Model):
    release = models.ForeignKey(ApplicationRelease, on_delete=models.CASCADE, related_name="artifacts")
    platform = models.CharField(max_length=8, choices=PLATFORMS)
    architecture = models.CharField(max_length=8, default="x64", choices=[("x64", "x64")])
    filename = models.CharField(max_length=100)
    relative_path = models.CharField(max_length=200)
    file_size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64, validators=[RegexValidator(r"\A[0-9a-f]{64}\Z")])
    update_key_sha256 = models.CharField(max_length=64, blank=True)
    download_count = models.PositiveBigIntegerField(default=0)
    build_status = models.CharField(max_length=12, default="succeeded", choices=STATES)
    packaging = models.CharField(max_length=8, default="onefile", choices=[("onefile", "Single file"), ("onedir", "Directory archive")])
    validation_notes = models.TextField(blank=True, help_text="Record native OS launch and workflow test results before publishing.")
    validated_at = models.DateTimeField(null=True, blank=True)
    validated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["release", "platform", "architecture"], name="release_platform_arch")]


class BuildJob(models.Model):
    release = models.ForeignKey(ApplicationRelease, on_delete=models.CASCADE, related_name="jobs")
    platform = models.CharField(max_length=8, choices=PLATFORMS)
    source_commit = models.CharField(max_length=40, validators=[RegexValidator(r"\A[0-9a-f]{40}\Z")])
    builder_image = models.CharField(max_length=255, blank=True)
    server_url = models.URLField(blank=True)
    packaging = models.CharField(max_length=8, default="onefile", choices=[("onefile", "Single file"), ("onedir", "Directory archive")])
    status = models.CharField(max_length=12, choices=STATES, default="queued", db_index=True)
    started_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    duration = models.DurationField(null=True)
    log_path = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)
    cancel_requested = models.BooleanField(default=False)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["release", "platform"], condition=Q(status__in=["queued", "running"]), name="one_active_platform_build")]
        ordering = ["created_at", "pk"]


class DownloadLog(models.Model):
    artifact = models.ForeignKey(ReleaseArtifact, on_delete=models.CASCADE)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=20, default="authorized")


class ReleaseOperation(models.Model):
    """Filesystem mutations requested by the web service, executed by the worker."""
    release = models.ForeignKey(ApplicationRelease, null=True, on_delete=models.SET_NULL, related_name="operations")
    action = models.CharField(max_length=12, choices=[("publish", "Publish"), ("delete", "Delete")])
    target_channel = models.CharField(max_length=8, choices=[("", "Current channel"), ("stable", "Stable"), ("beta", "Beta"), ("alpha", "Alpha")], blank=True, default="")
    status = models.CharField(max_length=12, choices=STATES, default="queued", db_index=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [models.UniqueConstraint(fields=["release"], condition=Q(status__in=["queued", "running"]), name="one_active_release_operation")]


class ReleaseActivity(models.Model):
    release = models.ForeignKey(ApplicationRelease, null=True, on_delete=models.SET_NULL)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
