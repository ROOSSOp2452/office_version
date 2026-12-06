"""Trusted host worker. Never run this module in the public Django container."""
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time
import zipfile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction, close_old_connections
from django.db.models import Q
from django.utils import timezone

from .models import ApplicationRelease, BuildJob, ReleaseArtifact
from .services import audit, digest, release_path


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, timeout=60, **kwargs)


def remove_container(name):
    result = subprocess.run(["docker", "rm", "-f", name], timeout=60, capture_output=True, text=True)
    if result.returncode and "No such container" not in result.stderr:
        # Do not process another job while an unmanageable builder might still run.
        raise RuntimeError(f"Cannot remove {name}: {result.stderr.strip()}")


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
    if job.packaging == "onefile":
        validate_executable(path, job.platform, installer=path.name == "Doc-Ver-Setup.exe")
    else:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            executable = "Doc-Ver.exe" if job.platform == "windows" else "DocVer-linux-x64"
            expected = executable.removesuffix(".exe") + "/" + executable
            if expected not in names or any(n.startswith("/") or ".." in Path(n).parts or "\\" in n for n in names):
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
        filename = "Doc-Ver-Setup.exe" if job.platform == "windows" else "DocVer-linux-x64"
        if job.packaging == "onedir":
            filename = "Doc-Ver.zip" if job.platform == "windows" else "DocVer-linux-x64.zip"
        image = f"docver-{job.platform}-builder:{job.source_commit}"
        with logfile.open("ab", buffering=0) as log:
            log.write(f"Building {job.release.version} {job.platform} from {job.source_commit}\n".encode())
            docker("image", "inspect", image, stdout=log, stderr=subprocess.STDOUT)
            cache = Path(settings.BUILD_CACHE_ROOT).resolve() / job.platform
            cache.mkdir(parents=True, exist_ok=True)
            args = ["docker", "run", "--name", name, "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                    "--pids-limit=512", "--cpus=" + str(settings.BUILD_CPUS), "--memory=" + settings.BUILD_MEMORY,
                    "--user", f"{os.getuid()}:{os.getgid()}",
                    "--mount", f"type=bind,src={stage},dst=/output",
                    "--mount", f"type=bind,src={cache},dst=/cache",
                    "-e", "HOME=/tmp", "-e", "DOCVER_VERSION=" + job.release.version,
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
        output = stage / filename
        validate_output(output, job)
        # Optional operator-owned signing program: fixed executable, no shell, no web parameters.
        if job.platform == "windows" and settings.RELEASE_WINDOWS_SIGNER:
            if job.packaging != "onefile":
                raise ValidationError("Executable signing currently requires onefile packaging.")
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
            # No replacement of an already recorded successful artifact.
            if release.artifacts.filter(platform=job.platform).exists():
                raise ValidationError("Artifact already exists.")
            temporary = destination.with_suffix(destination.suffix + ".partial")
            shutil.copyfile(output, temporary)
            temporary.chmod(0o755 if job.platform == "linux" and job.packaging == "onefile" else 0o644)
            os.replace(temporary, destination)
            ReleaseArtifact.objects.create(release=release, platform=job.platform, filename=filename, relative_path=relative,
                file_size=destination.stat().st_size, sha256=digest(destination), packaging=job.packaging)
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


def work(once=False):
    # One worker per host, including SQLite deployments. PostgreSQL still uses row locks.
    import fcntl
    root = Path(settings.BUILD_WORK_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
            job = claim()
            if job:
                run_job(job)
            elif not once:
                time.sleep(3)
            if once:
                return
