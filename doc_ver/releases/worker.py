"""Trusted host worker. Never run this module in the public Django container."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time
import zipfile
import tarfile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction, close_old_connections
from django.db.models import Q
from django.utils import timezone

from .models import ApplicationRelease, BuildJob, ReleaseArtifact, ReleaseOperation
from .services import audit, digest, release_path, build_configuration, public_key_digest, signing_key_digest


def export_source(commit, destination):
    """Export only reviewed desktop inputs from Git, never the working tree or .env."""
    repository = str(settings.BUILD_SOURCE_REPOSITORY)
    archive = destination.parent / "source.tar"
    allow = ["doc_ver/folio", "doc_ver/launch.py", "doc_ver/packaging_hooks/hook-django.py",
             "desktop", "docker/build-desktop.py", "docker/requirements.desktop.txt", "docker/bundle-policy.py"]
    subprocess.run(["git", "-C", repository, "cat-file", "-e", commit + "^{commit}"], check=True, timeout=30,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    with archive.open("wb") as output:
        subprocess.run(["git", "-C", repository, "archive", "--format=tar", commit, "--", *allow],
                       check=True, timeout=120, stdout=output, stderr=subprocess.PIPE)
    destination.mkdir()
    try:
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                target = (destination / member.name).resolve()
                if (not target.is_relative_to(destination.resolve()) or member.issym() or member.islnk()
                        or not (member.isfile() or member.isdir())):
                    raise ValidationError("Unsafe source archive member.")
            bundle.extractall(destination, filter="data")
    finally:
        archive.unlink(missing_ok=True)


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, timeout=60, **kwargs)


def remove_container(name):
    result = subprocess.run(["docker", "rm", "-f", name], timeout=60, capture_output=True, text=True)
    if result.returncode and "No such container" not in result.stderr:
        # Do not process another job while an unmanageable builder might still run.
        raise RuntimeError(f"Cannot remove {name}: {result.stderr.strip()}")


def verify_image(job):
    expected = docker("image", "inspect", "--format", "{{.Id}}", job.builder_image, capture_output=True, text=True).stdout.strip()
    tagged = docker("image", "inspect", "--format", "{{.Id}}", "docver-builder:" + job.source_commit,
                    capture_output=True, text=True).stdout.strip()
    if expected != tagged:
        raise ValidationError("Source commit tag does not match the job's immutable builder image.")


def validate_executable(path, platform, installer=False):
    with path.open("rb") as stream:
        header = stream.read(64)
        if platform == "linux":
            if len(header) < 20 or header[:6] != b"\x7fELF\x02\x01" or struct.unpack("<H", header[18:20])[0] != 62:
                raise ValidationError("Expected an x86-64 ELF executable.")
        else:
            if len(header) < 64 or header[:2] != b"MZ":
                raise ValidationError("Expected a Windows executable.")
            stream.seek(struct.unpack("<I", header[60:64])[0])
            signature = stream.read(6)
            if signature not in ((b"PE\x00\x00\x64\x86", b"PE\x00\x00\x4c\x01") if installer else (b"PE\x00\x00\x64\x86",)):
                raise ValidationError("Expected an AMD64 PE executable.")


def validate_output(path, job):
    if path.is_symlink() or not path.is_file() or path.stat().st_size < 1024:
        raise ValidationError("Builder output is missing, unsafe or empty.")
    if job.platform == "windows" or job.packaging == "onefile":
        validate_executable(path, job.platform, installer=path.name == "Doc-Ver-Setup.exe")
    else:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            executable = "Doc-Ver.exe" if job.platform == "windows" else "DocVer-linux-x64"
            expected = executable.removesuffix(".exe") + "/" + executable
            if (len(names) != len(set(names)) or expected not in names
                    or any(n.startswith("/") or ":" in n or ".." in Path(n).parts or "\\" in n for n in names)
                    or any((i.external_attr >> 16) & 0o170000 == 0o120000 for i in archive.infolist())
                    or sum(i.file_size for i in archive.infolist()) > 8 * 1024**3):
                raise ValidationError("Invalid directory archive.")
            if archive.testzip():
                raise ValidationError("Corrupt archive.")
            temporary = path.parent / "validate-executable"
            try:
                with archive.open(expected) as source, temporary.open("wb") as target:
                    shutil.copyfileobj(source, target)
                validate_executable(temporary, job.platform)
            finally:
                temporary.unlink(missing_ok=True)


@transaction.atomic
def claim():
    job = BuildJob.objects.select_for_update().filter(status="queued", cancel_requested=False).first()
    if job:
        job.status, job.started_at = "running", timezone.now()
        job.log_path = f"{job.pk}.log"
        job.save()
    return job


def finish(job, status, error=""):
    now = timezone.now()
    BuildJob.objects.filter(pk=job.pk).update(status=status, error=error[:8000], completed_at=now,
        duration=now - job.started_at if job.started_at else None)
    audit(job.release, None, "build_" + status, f"Job {job.pk}: {error[:1000]}")


def run_job(job):
    name = f"docver-build-{job.pk}"
    stage = Path(settings.BUILD_WORK_ROOT).resolve() / str(job.pk)
    logfile = Path(settings.BUILD_LOG_ROOT) / f"{job.pk}.log"
    process = None
    launched = False
    try:
        if not re.fullmatch(r"[0-9a-f]{40}", job.source_commit) or job.platform not in ("windows", "linux") or job.packaging not in ("onefile", "onedir"):
            raise ValidationError("Invalid build parameters.")
        from .models import version_validator
        version_validator(job.release.version)
        stage.mkdir(parents=True, exist_ok=False)
        logfile.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(stage).free < settings.BUILD_MIN_FREE_BYTES:
            raise ValidationError("Insufficient free disk space for a build.")
        build_configuration(job.builder_image, job.server_url)
        verify_image(job)
        filename = "Doc-Ver-Setup.exe" if job.platform == "windows" else "DocVer-linux-x64.zip"
        image = job.builder_image
        with logfile.open("ab", buffering=0) as log:
            log.write(f"Building {job.release.version} {job.platform} from {job.source_commit}\n".encode())
            docker("image", "inspect", image, stdout=log, stderr=subprocess.STDOUT)
            source = stage / "source"
            export_source(job.source_commit, source)
            update_key_sha256 = public_key_digest((source / "desktop/update-public-key.pem").read_bytes())
            if settings.RELEASE_REQUIRE_SIGNATURE and update_key_sha256 != signing_key_digest():
                raise ValidationError("Committed desktop public key does not match the host signer.")
            output_dir = stage / "output"
            output_dir.mkdir()
            cache = Path(settings.BUILD_CACHE_ROOT).resolve() / job.platform
            cache.mkdir(parents=True, exist_ok=True)
            args = ["docker", "run", "--init", "--pull=never", "--platform=linux/amd64", "--name", name, "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                    "--pids-limit=512", "--cpus=" + str(settings.BUILD_CPUS), "--memory=" + settings.BUILD_MEMORY,
                    "--memory-swap=" + settings.BUILD_MEMORY_SWAP,
                    "--user", f"{os.getuid()}:{os.getgid()}",
                    "--mount", f"type=bind,src={output_dir},dst=/output",
                    "--mount", f"type=bind,src={source},dst=/source,readonly",
                    "--mount", f"type=bind,src={cache},dst=/cache",
                    "-e", "HOME=/tmp", "-e", "DOCVER_VERSION=" + job.release.version,
                    "-e", "BUILD_PLATFORM=" + job.platform,
                    "-e", "DOCVER_SOURCE_COMMIT=" + job.source_commit,
                    "-e", "DOCVER_SERVER_URL=" + job.server_url,
                    "-e", "DOCVER_PACKAGING=" + job.packaging, image]
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            launched = True
            deadline = time.monotonic() + settings.BUILD_TIMEOUT
            while process.poll() is None:
                close_old_connections()
                if BuildJob.objects.get(pk=job.pk).cancel_requested:
                    docker("rm", "-f", name, stdout=log, stderr=subprocess.STDOUT)
                    process.wait(timeout=30)
                    finish(job, "cancelled")
                    return
                if time.monotonic() > deadline:
                    raise TimeoutError("Build exceeded BUILD_TIMEOUT.")
                time.sleep(2)
            if process.returncode:
                raise RuntimeError(f"Builder exited with status {process.returncode}; see the build log.")
        output = output_dir / filename
        validate_output(output, job)
        # Optional operator-owned signing program: fixed executable, no shell, no web parameters.
        if job.platform == "windows" and settings.RELEASE_WINDOWS_SIGNER:
            with logfile.open("ab") as log:
                subprocess.run([settings.RELEASE_WINDOWS_SIGNER, str(output)], check=True,
                               timeout=120, stdout=log, stderr=subprocess.STDOUT)
            validate_output(output, job)
        with transaction.atomic():
            release = ApplicationRelease.objects.select_for_update().get(pk=job.release_id)
            locked_job = BuildJob.objects.select_for_update().get(pk=job.pk)
            if locked_job.cancel_requested:
                finish(job, "cancelled")
                return
            if release.status != "draft":
                raise ValidationError("Release is no longer a draft.")
            relative = f"v{release.version}/{filename}"
            destination = release_path(relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(destination.parent).free < output.stat().st_size * 2:
                raise ValidationError("Insufficient release storage space for atomic import.")
            previous = release.artifacts.filter(platform=job.platform).first()
            if previous:
                old_path = release_path(previous.relative_path)
                backup = destination.parent / "history" / previous.sha256 / previous.filename
                backup.parent.mkdir(parents=True, exist_ok=True)
                if old_path.is_file() and not backup.exists():
                    shutil.copyfile(old_path, backup)
            temporary = destination.with_suffix(destination.suffix + ".partial")
            shutil.copyfile(output, temporary)
            temporary.chmod(0o755 if job.platform == "linux" and job.packaging == "onefile" else 0o644)
            os.replace(temporary, destination)
            ReleaseArtifact.objects.update_or_create(release=release, platform=job.platform, defaults=dict(
                filename=filename, relative_path=relative, file_size=destination.stat().st_size, sha256=digest(destination),
                update_key_sha256=update_key_sha256,
                packaging="onefile" if job.platform == "windows" else "onedir", validated_at=None,
                validated_by=None, validation_notes=""))
            finish(job, "succeeded")
    except Exception as error:
        logfile.parent.mkdir(parents=True, exist_ok=True)
        with logfile.open("ab") as log:
            log.write(("\nERROR: " + str(error) + "\n").encode())
        finish(job, "failed", str(error))
    finally:
        cleanup_error = None
        if launched:
            try:
                remove_container(name)
            except (subprocess.SubprocessError, OSError, RuntimeError) as error:
                cleanup_error = error
        if process and process.poll() is None:
            process.terminate()
            process.wait(timeout=30)
        if cleanup_error:
            BuildJob.objects.filter(pk=job.pk).update(error="Container cleanup pending: " + str(cleanup_error)[:7000])
            raise cleanup_error
        if stage.exists():
            shutil.rmtree(stage)


@transaction.atomic
def claim_operation():
    operation = ReleaseOperation.objects.select_for_update().filter(status="queued").first()
    if operation:
        operation.status = "running"
        operation.save(update_fields=["status"])
    return operation


def run_operation(operation):
    from . import services
    try:
        if not settings.RELEASE_WRITE_ENABLED:
            raise RuntimeError("Only the release writer may execute operations.")
        if not operation.release_id or operation.action not in ("publish", "delete"):
            raise ValidationError("Invalid release operation.")
        action = services.publish if operation.action == "publish" else services.delete_release
        if operation.action == "publish":
            action(operation.release, operation.requested_by, channel=operation.target_channel or None)
        else:
            action(operation.release, operation.requested_by)
        status, error = "succeeded", ""
    except Exception as exc:
        status, error = "failed", str(exc)[:8000]
        audit(operation.release, operation.requested_by, operation.action + "_failed", error)
    ReleaseOperation.objects.filter(pk=operation.pk).update(status=status, error=error, completed_at=timezone.now())


def work(once=False):
    if not settings.RELEASE_WRITE_ENABLED:
        raise RuntimeError("Set DOCVER_RELEASE_WRITER=1 only in the worker service.")
    # One worker per host; SQLite IMMEDIATE transactions serialize queue claims.
    import fcntl
    root = Path(settings.BUILD_WORK_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ReleaseOperation.objects.filter(status="running").update(status="failed",
            error="Worker interrupted; inspect release state and explicitly retry.", completed_at=timezone.now())
        # Recover after worker/server crashes; never silently publish interrupted output.
        for job in BuildJob.objects.filter(Q(status="running") | Q(error__startswith="Container cleanup pending:")):
            remove_container(f"docver-build-{job.pk}")
            finish(job, "failed" if job.status == "running" else job.status,
                   "Worker restarted during build; explicit retry required." if job.status == "running" else "Container cleanup recovered.")
            abandoned = root.resolve() / str(job.pk)
            if abandoned.exists():
                shutil.rmtree(abandoned)
        while True:
            close_old_connections()
            operation = claim_operation()
            if operation:
                run_operation(operation)
            else:
                job = claim()
                if job:
                    run_job(job)
                elif not once:
                    time.sleep(3)
            if once:
                return
