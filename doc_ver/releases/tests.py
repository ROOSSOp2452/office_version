import base64
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
from unittest.mock import patch, MagicMock

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, SimpleTestCase, Client
from django.utils import timezone

from .models import ApplicationRelease, ReleaseArtifact, BuildJob, DownloadLog
from . import services, worker


class ReleaseTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        keyfile = root / "private.pem"
        keyfile.write_bytes(self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.config = self.settings(RELEASE_ROOT=root / "releases", BUILD_WORK_ROOT=root / "work", BUILD_LOG_ROOT=root / "logs",
            BUILD_CACHE_ROOT=root / "cache", RELEASE_SOURCE_COMMIT="a" * 40, RELEASE_SIGNING_KEY=str(keyfile),
            BUILD_IMAGE="sha256:" + "b" * 64, DOCVER_SERVER_URL="https://docver.example.com",
            RELEASE_REQUIRE_SIGNATURE=True, BUILD_MIN_FREE_BYTES=0)
        self.config.enable()
        self.addCleanup(self.config.disable)
        self.admin = get_user_model().objects.create_user(username="releaseadmin", email="admin@example.com", mobile="+15555550101",
                                                         is_staff=True, is_superuser=True)
        self.release = ApplicationRelease.objects.create(version="2.0.0", title="Test", notes="Test release")
        def export(commit, destination):
            destination.mkdir()
        self.export = patch.object(worker, "export_source", side_effect=export)
        self.export.start()
        self.addCleanup(self.export.stop)
        # The host worker runs outside TestCase's enclosing transaction. Closing a
        # file-backed SQLite connection here would destroy that test transaction.
        self.connections = patch.object(worker, "close_old_connections")
        self.connections.start()
        self.addCleanup(self.connections.stop)

    def artifact(self, release=None, platform="linux", accepted=True):
        release = release or self.release
        filename = f"DocVer-{platform}-x64" + (".exe" if platform == "windows" else "")
        relative = f"v{release.version}/{filename}"
        path = services.release_path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"release artifact fixture")
        return ReleaseArtifact.objects.create(release=release, platform=platform, filename=filename, relative_path=relative,
            file_size=path.stat().st_size, sha256=services.digest(path),
            validated_at=timezone.now() if accepted else None, validation_notes="Ubuntu native workflows passed" if accepted else "")

    def test_version_and_traversal_rejected(self):
        for version in ("../../secret", "1.2", "01.2.3", "1.2.3\n"):
            self.release.version = version
            with self.assertRaises(ValidationError):
                self.release.full_clean()
        with self.assertRaises(ValidationError):
            services.release_path("../private.pem")

    def test_build_inputs_are_captured_and_only_trusted_admin_can_enqueue(self):
        self.admin.is_staff = False
        with self.assertRaises(ValidationError):
            services.enqueue(self.release, ["linux"], self.admin)
        self.admin.is_staff = True
        with self.settings(DOCVER_SERVER_URL="http://127.0.0.1:8000"):
            services.enqueue(self.release, ["windows", "linux"], self.admin)
        for job in self.release.jobs.all():
            self.assertEqual(job.builder_image, "sha256:" + "b" * 64)
            self.assertEqual(job.server_url, "http://127.0.0.1:8000")
        self.assertEqual(self.release.jobs.get(platform="linux").packaging, "onedir")

    def test_mutable_images_and_credential_urls_are_rejected(self):
        for image, url in [("builder:latest", "https://example.com"),
                           ("sha256:" + "b" * 64, "https://user:secret@example.com"),
                           ("sha256:" + "b" * 64, "http://example.com")]:
            with self.assertRaises(ValidationError):
                services.build_configuration(image, url)

    def test_draft_rebuild_keeps_artifact_until_replacement_and_published_is_immutable(self):
        artifact = self.artifact()
        services.enqueue(self.release, ["linux"], rebuild=True)
        services.verify(artifact)
        with self.assertRaises(ValidationError):
            services.publish(self.release)
        services.cancel(self.release.jobs.get())
        services.publish(self.release)
        with self.assertRaises(ValidationError):
            services.enqueue(self.release, ["linux"], rebuild=True)

    def test_disk_pressure_fails_before_container_launch(self):
        services.enqueue(self.release, ["linux"])
        job = worker.claim()
        with self.settings(BUILD_MIN_FREE_BYTES=2**63), patch.object(worker, "docker") as docker:
            worker.run_job(job)
        docker.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIn("disk space", job.error)

    def test_queue_duplicate_retry_and_cancel(self):
        services.enqueue(self.release, ["linux"], self.admin)
        with self.assertRaises(ValidationError):
            services.enqueue(self.release, ["linux"], self.admin, rebuild=True)
        job = self.release.jobs.get()
        services.cancel(job, self.admin)
        job.refresh_from_db()
        self.assertEqual(job.status, "cancelled")
        with self.assertRaises(ValidationError):
            services.enqueue(self.release, ["linux"])
        services.enqueue(self.release, ["linux"], rebuild=True)
        self.assertEqual(self.release.jobs.count(), 2)

    def test_multi_platform_request_is_atomic(self):
        services.enqueue(self.release, ["linux"])
        with self.assertRaises(ValidationError):
            services.enqueue(self.release, ["windows", "linux"])
        self.assertFalse(self.release.jobs.filter(platform="windows").exists())

    def test_database_prevents_duplicate_active_jobs(self):
        services.enqueue(self.release, ["linux"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            BuildJob.objects.create(release=self.release, platform="linux", source_commit="a" * 40)

    def test_native_validation_and_integrity_required(self):
        artifact = self.artifact(accepted=False)
        with self.assertRaises(ValidationError):
            services.publish(self.release)
        artifact.validated_at, artifact.validation_notes = timezone.now(), "Native tests passed"
        artifact.save()
        services.release_path(artifact.relative_path).write_bytes(b"tampered")
        with self.assertRaises(ValidationError):
            services.publish(self.release)
        self.release.refresh_from_db()
        self.assertEqual(self.release.status, "draft")

    def test_failed_second_platform_blocks_publication(self):
        self.artifact()
        BuildJob.objects.create(release=self.release, platform="windows", source_commit="a" * 40, status="failed")
        with self.assertRaises(ValidationError):
            services.publish(self.release)

    def test_publish_signed_api_download_and_unpublish(self):
        artifact = self.artifact()
        url = "/download/linux/2.0.0/"
        self.assertEqual(self.client.get(url).status_code, 404)
        services.publish(self.release, self.admin)
        payload = self.client.get("/api/releases/latest/?platform=linux&architecture=x64").json()
        signature = payload.pop("signature")
        self.key.public_key().verify(base64.b64decode(signature), json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
        response = self.client.get(url)
        self.assertEqual(response["X-Accel-Redirect"], "/_releases/" + artifact.relative_path)
        self.assertFalse(response.content)
        self.assertEqual(DownloadLog.objects.get().status, "authorized")
        self.client.head(url)
        artifact.refresh_from_db()
        self.assertEqual(artifact.download_count, 1)
        self.assertTrue(services.release_path("v2.0.0/release.json").exists())
        services.unpublish(self.release)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/api/releases/latest/?platform=linux").status_code, 404)

    def test_rollback_preserves_previous_releases(self):
        self.artifact()
        services.publish(self.release)
        newer = ApplicationRelease.objects.create(version="2.0.1", title="Newer")
        self.artifact(newer)
        services.publish(newer)
        services.publish(self.release)
        self.assertEqual(ApplicationRelease.objects.get(is_latest=True).version, "2.0.0")
        self.assertEqual(self.client.get("/download/linux/2.0.1/").status_code, 200)

    def test_permissions_csrf_and_templates(self):
        self.assertEqual(self.client.get("/dashboard/releases/").status_code, 302)
        regular = get_user_model().objects.create_user(username="regular", email="regular@example.com", mobile="+15555550102")
        self.client.force_login(regular)
        self.assertEqual(self.client.post(f"/dashboard/releases/{self.release.pk}/", {"action": "build", "platform": "linux"}).status_code, 302)
        self.assertFalse(BuildJob.objects.exists())
        self.client.force_login(self.admin)
        self.assertTemplateUsed(self.client.get("/dashboard/releases/"), "dashboard/base.html")
        self.assertTemplateUsed(self.client.get(f"/dashboard/releases/{self.release.pk}/"), "releases/detail.html")
        secure_client = Client(enforce_csrf_checks=True)
        secure_client.force_login(self.admin)
        self.assertEqual(secure_client.post(f"/dashboard/releases/{self.release.pk}/", {"action": "publish"}).status_code, 403)
        self.assertTemplateUsed(self.client.get("/download/"), "website/base.html")

    def test_log_tail_and_authorization(self):
        services.enqueue(self.release, ["linux"])
        job = self.release.jobs.get()
        from django.conf import settings
        Path(settings.BUILD_LOG_ROOT).mkdir()
        (Path(settings.BUILD_LOG_ROOT) / f"{job.pk}.log").write_text("x" * 200000)
        url = f"/dashboard/releases/jobs/{job.pk}/logs/"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertEqual(len(response.content), 128 * 1024)

    def test_retention_never_deletes_published_or_active(self):
        self.artifact()
        services.publish(self.release)
        draft = ApplicationRelease.objects.create(version="2.1.0", title="Draft")
        services.enqueue(draft, ["linux"])
        ApplicationRelease.objects.create(version="2.2.0", title="Newest")
        self.assertEqual(services.cleanup(keep=1, dry_run=False), [])
        with self.assertRaises(ValidationError):
            services.delete_release(self.release)

    def test_worker_missing_image_fails_and_cleans_staging(self):
        services.enqueue(self.release, ["linux"])
        job = worker.claim()
        with patch.object(worker, "docker", side_effect=RuntimeError("Image unavailable")):
            worker.run_job(job)
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIn("Image unavailable", job.error)
        from django.conf import settings
        self.assertFalse((Path(settings.BUILD_WORK_ROOT) / str(job.pk)).exists())
        services.enqueue(self.release, ["linux"], rebuild=True)

    def test_worker_success_and_cancel_before_import(self):
        services.enqueue(self.release, ["linux"])
        job = worker.claim()
        from django.conf import settings
        header = bytearray(2048)
        header[:6] = b"\x7fELF\x02\x01"
        header[18:20] = struct.pack("<H", 62)
        def start(*args, **kwargs):
            import zipfile
            output = Path(settings.BUILD_WORK_ROOT) / str(job.pk) / "output/DocVer-linux-x64.zip"
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("DocVer-linux-x64/DocVer-linux-x64", header)
            process = MagicMock(returncode=0)
            process.poll.return_value = 0
            return process
        with patch.object(worker, "docker"), patch.object(worker, "remove_container"), patch.object(worker.os, "getuid", return_value=10001, create=True), patch.object(
                worker.os, "getgid", return_value=10001, create=True), patch.object(worker.subprocess, "Popen", side_effect=start):
            worker.run_job(job)
        job.refresh_from_db()
        self.assertEqual(job.status, "succeeded", job.error)
        services.verify(self.release.artifacts.get())
        with self.assertRaises(ValidationError):
            services.publish(self.release)

    def test_running_cancel_removes_container_without_artifact(self):
        services.enqueue(self.release, ["linux"])
        job = worker.claim()
        services.cancel(job)
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(worker, "docker") as docker, patch.object(worker, "remove_container") as remove, patch.object(
                worker.os, "getuid", return_value=10001, create=True), patch.object(worker.os, "getgid", return_value=10001, create=True), patch.object(
                worker.subprocess, "Popen", return_value=process):
            worker.run_job(job)
        job.refresh_from_db()
        self.assertEqual(job.status, "cancelled")
        remove.assert_called_once_with(f"docver-build-{job.pk}")
        self.assertFalse(self.release.artifacts.exists())
        self.assertTrue(any(call.args[:3] == ("rm", "-f", f"docver-build-{job.pk}") for call in docker.call_args_list))

    def test_timeout_fails_and_removes_container(self):
        services.enqueue(self.release, ["linux"])
        job = worker.claim()
        process = MagicMock()
        process.poll.return_value = None
        with patch.object(worker, "docker"), patch.object(worker, "remove_container") as remove, patch.object(
                worker.os, "getuid", return_value=10001, create=True), patch.object(worker.os, "getgid", return_value=10001, create=True), patch.object(
                worker.subprocess, "Popen", return_value=process), patch.object(worker.time, "monotonic", side_effect=[0, 999999]):
            worker.run_job(job)
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIn("BUILD_TIMEOUT", job.error)
        remove.assert_called_once()
        self.assertFalse(self.release.artifacts.exists())


class BuildInputSafetyTests(SimpleTestCase):
    def test_source_export_uses_commit_allowlist_and_rejects_symlinks(self):
        import tarfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            destination = root / "source"
            def run(args, **kwargs):
                if "archive" in args:
                    self.assertIn("a" * 40, args)
                    self.assertNotIn(".env", args)
                    self.assertNotIn("doc_ver/doc_ver", args)
                    with tarfile.open(fileobj=kwargs["stdout"], mode="w") as archive:
                        item = tarfile.TarInfo("desktop/unsafe")
                        item.type, item.linkname = tarfile.SYMTYPE, "/etc/passwd"
                        archive.addfile(item)
            with patch.object(worker.subprocess, "run", side_effect=run), self.assertRaises(ValidationError):
                worker.export_source("a" * 40, destination)
            self.assertFalse((destination / "desktop/unsafe").exists())
            self.assertFalse((root / "source.tar").exists())

    def test_archive_traversal_rejected_before_extraction(self):
        import zipfile
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "DocVer-linux-x64.zip"
            with zipfile.ZipFile(output, "w") as archive:
                archive.writestr("DocVer-linux-x64/DocVer-linux-x64", b"x" * 2048)
                archive.writestr("../escape", b"bad")
            with self.assertRaises(ValidationError):
                worker.validate_output(output, BuildJob(platform="linux", packaging="onedir"))
            self.assertFalse((Path(folder) / "validate-executable").exists())


class UpdateTests(SimpleTestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.content = b"verified update bytes"
        self.manifest = {"version": "9.0.0", "platform": "windows", "architecture": "x64", "file_size": len(self.content),
            "sha256": hashlib.sha256(self.content).hexdigest(), "filename": "DocVer-windows-x64.exe", "packaging": "onefile",
            "download_url": "/download/windows/9.0.0/", "release_notes": "New version", "mandatory_update": False}

    def signed(self, **changes):
        data = {**self.manifest, **changes}
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        return {**data, "signature": base64.b64encode(self.key.sign(raw)).decode()}

    def test_signature_and_path_validation(self):
        from folio.updates import validate_manifest
        payload = self.signed()
        self.assertEqual(validate_manifest(payload, "windows", self.public), self.manifest)
        payload["sha256"] = "0" * 64
        with self.assertRaises(InvalidSignature):
            validate_manifest(payload, "windows", self.public)
        with self.assertRaises(ValueError):
            validate_manifest(self.signed(filename="../bad.exe"), "windows", self.public)
        with self.assertRaises(ValueError):
            validate_manifest(self.signed(), "windows", b"")

    def test_download_integrity_and_no_running_file_replacement(self):
        from folio import updates
        with tempfile.TemporaryDirectory() as directory, patch.object(updates.sys, "platform", "win32"), patch.object(updates, "build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(self.content)
            result = updates.download("https://docver.example.com", self.signed(), directory, self.public)
            self.assertEqual(result.read_bytes(), self.content)
            self.assertEqual(result.parent.name, "9.0.0")
            opener.return_value.open.return_value = io.BytesIO(b"tampered")
            with self.assertRaises(ValueError):
                updates.download("https://docver.example.com", self.signed(), directory, self.public)
            self.assertEqual(result.read_bytes(), self.content)
            self.assertFalse(list(Path(directory).rglob("*.partial")))

    def test_update_check_and_https_required(self):
        from folio import updates
        with self.assertRaises(ValueError):
            updates.check("http://localhost")
        with patch.object(updates.sys, "platform", "win32"), patch.object(updates, "build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(self.signed()).encode())
            self.assertEqual(updates.check("https://docver.example.com", self.public)["version"], "9.0.0")

    def test_executable_architecture_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "program"
            path.write_bytes(b"not executable")
            with self.assertRaises(ValidationError):
                worker.validate_executable(path, "linux")
            header = bytearray(2048)
            header[:2] = b"MZ"
            header[60:64] = struct.pack("<I", 128)
            header[128:134] = b"PE\x00\x00\x64\x86"
            path.write_bytes(header)
            worker.validate_executable(path, "windows")
