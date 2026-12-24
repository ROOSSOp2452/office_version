"""Release state transitions. HTTP and command-line callers share these checks."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import ApplicationRelease, BuildJob, ReleaseActivity, ReleaseOperation, version_validator


def build_configuration(image, server):
    from urllib.parse import urlsplit
    if not re.fullmatch(r"(?:sha256:|[a-zA-Z0-9./:_-]+@sha256:)[0-9a-f]{64}", image):
        raise ValidationError("Set BUILD_IMAGE to an immutable image ID or repository digest.")
    parts = urlsplit(server)
    if (not (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")))
            or not parts.hostname or parts.username or parts.password
            or parts.path not in ("", "/") or parts.query or parts.fragment
            ):
        raise ValidationError("Set DOCVER_SERVER_URL to HTTPS (or HTTP loopback), without credentials.")


def audit(release, actor, action, detail=""):
    ReleaseActivity.objects.create(release=release, actor=actor, action=action, detail=detail)


def release_path(relative):
    root = Path(settings.RELEASE_ROOT).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValidationError("Invalid release path.")
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(artifact):
    path = release_path(artifact.relative_path)
    if not path.is_file() or path.stat().st_size != artifact.file_size or digest(path) != artifact.sha256:
        raise ValidationError("Artifact is missing or its checksum has changed.")


@transaction.atomic
def enqueue(release, platforms, actor=None, rebuild=False, packaging="onefile"):
    # None denotes an authenticated operating-system operator using manage.py.
    if actor is not None and not (actor.is_active and actor.is_staff and actor.has_perm("releases.change_applicationrelease")):
        raise ValidationError("Only trusted release administrators can initiate builds.")
    release = ApplicationRelease.objects.select_for_update().get(pk=release.pk)
    version_validator(release.version)
    if release.operations.filter(status__in=["queued", "running"]).exists():
        raise ValidationError("Wait for the pending release operation before building.")
    commit = settings.RELEASE_SOURCE_COMMIT
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValidationError("Configure RELEASE_SOURCE_COMMIT with a trusted full Git commit first.")
    build_configuration(settings.BUILD_IMAGE, settings.DOCVER_SERVER_URL)
    if release.status != "draft" or packaging not in ("onefile", "onedir"):
        raise ValidationError("Only draft releases can be built; choose onefile or onedir.")
    platforms = list(dict.fromkeys(platforms))
    if not platforms or set(platforms) - {"windows", "linux"}:
        raise ValidationError("Select Windows, Linux, or both.")
    for platform in platforms:
        jobs = release.jobs.filter(platform=platform)
        if jobs.filter(status__in=["queued", "running"]).exists():
            raise ValidationError("This platform already has an active build.")
        if (release.artifacts.filter(platform=platform).exists() or jobs.filter(status="succeeded").exists()) and not rebuild:
            raise ValidationError("Explicit rebuild is required to replace a draft artifact.")
        if jobs.exists() and not rebuild:
            raise ValidationError("Explicit retry is required for a failed or cancelled build.")
        BuildJob.objects.create(release=release, platform=platform, source_commit=commit, requested_by=actor,
            packaging="onedir" if platform == "linux" else packaging,
            builder_image=settings.BUILD_IMAGE, server_url=settings.DOCVER_SERVER_URL.rstrip("/"))
    audit(release, actor, "build_requested", ", ".join(platforms))


@transaction.atomic
def cancel(job, actor=None):
    release = ApplicationRelease.objects.select_for_update().get(pk=job.release_id)
    job = BuildJob.objects.select_for_update().get(pk=job.pk)
    if job.status not in ("queued", "running"):
        raise ValidationError("This build is no longer active.")
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.completed_at = timezone.now()
    job.save()
    audit(release, actor, "cancel_requested", str(job.pk))


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def signed(payload):
    if settings.RELEASE_SIGNING_KEY:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = load_pem_private_key(Path(settings.RELEASE_SIGNING_KEY).read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValidationError("Manifest signing requires an Ed25519 private key.")
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return {**payload, "signature": base64.b64encode(key.sign(raw)).decode()}
    if settings.RELEASE_REQUIRE_SIGNATURE:
        raise ValidationError("Configure RELEASE_SIGNING_KEY before publishing.")
    return payload


def public_key_digest(data):
    from cryptography.hazmat.primitives.serialization import load_pem_public_key, Encoding, PublicFormat
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    key = load_pem_public_key(data)
    if not isinstance(key, Ed25519PublicKey):
        raise ValidationError("Desktop updates require an Ed25519 public key.")
    return hashlib.sha256(key.public_bytes(Encoding.Raw, PublicFormat.Raw)).hexdigest()


def signing_key_digest():
    from cryptography.hazmat.primitives.serialization import load_pem_private_key, Encoding, PublicFormat
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not settings.RELEASE_SIGNING_KEY:
        raise ValidationError("Configure RELEASE_SIGNING_KEY first.")
    key = load_pem_private_key(Path(settings.RELEASE_SIGNING_KEY).read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValidationError("Manifest signing requires an Ed25519 private key.")
    return hashlib.sha256(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).hexdigest()


def queue_operation(release, action, actor, target_channel=None):
    if actor is not None and not (actor.is_active and actor.is_staff and actor.has_perm("releases.change_applicationrelease")):
        raise ValidationError("Only release administrators can request release operations.")
    if release.operations.filter(status__in=["queued", "running"]).exists():
        raise ValidationError("A release operation is already pending.")
    operation = ReleaseOperation.objects.create(release=release, action=action, target_channel=target_channel or "", requested_by=actor)
    audit(release, actor, action + "_queued", f"Operation {operation.pk}")
    return operation


@transaction.atomic
def publish(release, actor=None, channel=None):
    # Serialize latest transitions using the existing channel rows, in a stable order.
    list(ApplicationRelease.objects.select_for_update().order_by("pk"))
    release.refresh_from_db()
    if channel is not None:
        if channel not in ("stable", "beta", "alpha"):
            raise ValidationError("Choose stable, beta, or alpha.")
        # Changing the channel changes update eligibility and the signed manifest.
        # Stable validation is checked below before any publication write occurs.
    if not settings.RELEASE_WRITE_ENABLED:
        if channel == "stable" and any(not a.validated_at or not a.validation_notes for a in release.artifacts.all()):
            raise ValidationError("Record native OS acceptance results for every artifact first.")
        return queue_operation(release, "publish", actor, channel)
    if channel is not None:
        release.channel = channel
    artifacts = list(release.artifacts.all())
    if not artifacts or release.jobs.filter(status__in=["queued", "running", "failed", "cancelled"]).exclude(
        platform__in=[a.platform for a in artifacts]).exists() or release.jobs.filter(status__in=["queued", "running"]).exists():
        raise ValidationError("All requested platforms must complete successfully before publication.")
    payloads = {}
    for artifact in artifacts:
        verify(artifact)
        if settings.RELEASE_REQUIRE_SIGNATURE and artifact.update_key_sha256 != signing_key_digest():
            raise ValidationError("Artifact update key does not match the manifest signer; build with the provisioned public key.")
        if release.channel == "stable" and (not artifact.validated_at or not artifact.validation_notes):
            raise ValidationError("Record native OS acceptance results for every artifact first.")
        payloads[artifact.platform] = signed({
            "version": release.version, "platform": artifact.platform, "architecture": artifact.architecture,
            "download_url": f"/download/{artifact.platform}/{release.version}/", "filename": artifact.filename,
            "file_size": artifact.file_size, "sha256": artifact.sha256, "release_notes": release.notes,
            "mandatory_update": release.mandatory_update, "packaging": artifact.packaging,
            "created_at": artifact.created_at.isoformat(),
        })
    folder = release_path("v" + release.version)
    atomic_write(folder / "checksums.sha256", "".join(f"{a.sha256}  {a.filename}\n" for a in artifacts).encode())
    manifest = {"version": release.version, "created_at": release.created_at.isoformat(), "artifacts": payloads}
    atomic_write(folder / "release.json", json.dumps(manifest, indent=2).encode())
    ApplicationRelease.objects.filter(channel=release.channel, is_latest=True).update(is_latest=False)
    release.status, release.is_latest = "published", True
    release.published_at = release.published_at or timezone.now()
    release.manifest = manifest
    release.save()
    audit(release, actor, "published_or_rollback")
    # DB is authoritative: no public symlink can bypass publication checks.


@transaction.atomic
def unpublish(release, actor=None):
    release = ApplicationRelease.objects.select_for_update().get(pk=release.pk)
    if release.operations.filter(status__in=["queued", "running"]).exists():
        raise ValidationError("Wait for the pending release operation before withdrawing.")
    release.status, release.is_latest = "withdrawn", False
    release.save(update_fields=["status", "is_latest"])
    audit(release, actor, "unpublished")


@transaction.atomic
def delete_release(release, actor=None):
    release = ApplicationRelease.objects.select_for_update().get(pk=release.pk)
    if release.status == "published" or release.is_latest or release.jobs.filter(status__in=["queued", "running"]).exists():
        raise ValidationError("Unpublish first; active builds and published releases cannot be deleted.")
    if not settings.RELEASE_WRITE_ENABLED:
        return queue_operation(release, "delete", actor)
    folder = release_path("v" + release.version)
    if folder.exists():
        shutil.rmtree(folder)
    for job in release.jobs.all():
        (Path(settings.BUILD_LOG_ROOT) / f"{job.pk}.log").unlink(missing_ok=True)
    audit(release, actor, "deleted", release.version)
    release.delete()


def cleanup(keep=None, dry_run=True):
    keep = settings.RELEASE_RETENTION if keep is None else keep
    if keep < 1:
        raise ValidationError("Retain at least one release.")
    protected = list(ApplicationRelease.objects.order_by("-created_at", "-pk").values_list("pk", flat=True)[:keep])
    candidates = ApplicationRelease.objects.exclude(pk__in=protected).exclude(status="published").exclude(
        jobs__status__in=["queued", "running"]).distinct()
    versions = list(candidates.values_list("version", flat=True))
    if not dry_run:
        for release in candidates:
            delete_release(release)
    return versions
