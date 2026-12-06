"""HTTPS, signed manifests and verified side-by-side update downloads.

Installation is user approved after closing the application. Never mutate the
running program, local history database, working copies, credentials or settings.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import build_opener

from packaging.version import Version
from .remote import NoRedirect
from .version import VERSION


def validate_manifest(payload, platform, public_key=None):
    data = dict(payload)
    signature = data.pop("signature", "")
    key_path = Path(__file__).with_name("update-public-key.pem")
    key = public_key if public_key is not None else (key_path.read_bytes() if key_path.exists() else b"")
    if not key or not signature:
        raise ValueError("Signed updates are not configured. Use the server's download page and verify its checksum.")
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    verifier = load_pem_public_key(key)
    if not isinstance(verifier, Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 update key.")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    verifier.verify(base64.b64decode(signature, validate=True), raw)
    if data.get("platform") != platform or data.get("architecture") != "x64":
        raise ValueError("Update targets another platform.")
    if not re.fullmatch(r"[0-9a-f]{64}", data.get("sha256", "")):
        raise ValueError("Invalid update checksum.")
    if not isinstance(data.get("file_size"), int) or not 0 < data["file_size"] <= 4 * 1024**3:
        raise ValueError("Invalid update size.")
    version = data.get("version", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?", version):
        raise ValueError("Invalid update version.")
    if data.get("download_url") != f"/download/{platform}/{version}/":
        raise ValueError("Unexpected download URL.")
    expected = f"DocVer-{platform}-x64" + (".exe" if platform == "windows" else "")
    if data.get("packaging") == "onedir":
        expected = f"DocVer-{platform}-x64.zip"
    elif data.get("packaging") != "onefile":
        raise ValueError("Unknown packaging format.")
    allowed = {expected}
    if platform == "windows":
        allowed.add("Doc-Ver.zip" if data.get("packaging") == "onedir" else "Doc-Ver-Setup.exe")
    if data.get("filename") not in allowed:
        raise ValueError("Unsafe update filename.")
    return data


def secure_origin(server):
    from .session import origin
    server = origin(server)
    if urlsplit(server).scheme != "https":
        raise ValueError("Updates require an HTTPS server. Configure it in Settings.")
    return server


def check(server, public_key=None):
    server = secure_origin(server)
    platform = "windows" if sys.platform == "win32" else "linux"
    with build_opener(NoRedirect()).open(server + f"/api/releases/latest/?platform={platform}&architecture=x64", timeout=15) as response:
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("Update manifest is too large.")
        payload = json.loads(raw)
    manifest = validate_manifest(payload, platform, public_key)
    return payload if Version(manifest["version"]) > Version(VERSION) else None


def download(server, payload, directory, public_key=None):
    server = secure_origin(server)
    platform = "windows" if sys.platform == "win32" else "linux"
    data = validate_manifest(payload, platform, public_key)
    if Version(data["version"]) <= Version(VERSION):
        raise ValueError("The update is not newer than this application.")
    directory = Path(directory) / data["version"]
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / data["filename"]
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".partial", delete=False) as output:
            temporary = Path(output.name)
            total, checksum = 0, hashlib.sha256()
            with build_opener(NoRedirect()).open(server + data["download_url"], timeout=30) as response:
                while block := response.read(1024 * 1024):
                    total += len(block)
                    if total > data["file_size"]:
                        raise ValueError("Download exceeds its signed size.")
                    checksum.update(block)
                    output.write(block)
            if total != data["file_size"] or checksum.hexdigest() != data["sha256"]:
                raise ValueError("Update integrity check failed; download discarded.")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        if platform == "linux" and data["packaging"] == "onefile":
            target.chmod(0o700)
        return target
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def show_update_dialog(window):
    from django.conf import settings
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    server = window.prefs.value("server", "")

    def checked(payload):
        if not payload:
            QMessageBox.information(window, "Updates", "You are using the latest available version.")
            return
        prompt = QMessageBox(window)
        prompt.setWindowTitle("Update available")
        prompt.setText(f"Doc-Ver {payload['version']} is available. Download it now?")
        prompt.setInformativeText("Your local repositories and settings will be preserved. You can postpone this update.")
        prompt.setDetailedText(payload.get("release_notes", ""))
        prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        if prompt.exec() != QMessageBox.StandardButton.Yes:
            return

        def downloaded(path):
            instructions = ("Save your documents and close Doc-Ver. Then move the downloaded executable to your application folder and launch it."
                            if payload["packaging"] == "onefile" else
                            "Save your documents and close Doc-Ver. Extract the complete ZIP into a new application folder, then launch its executable.")
            if sys.platform == "linux":
                instructions += " On Linux, ensure the new launcher has executable permission (chmod +x)."
            if path.name == "Doc-Ver-Setup.exe":
                instructions = "Save your documents, close Doc-Ver, and run the downloaded installation wizard. Your repositories and history are preserved."
            QMessageBox.information(window, "Verified update ready", f"Signature and SHA-256 verified.\n\n{path}\n\n{instructions}\n\nKeep your application data folder.")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

        window.run_job(lambda: download(server, payload, settings.DATA / "updates"), downloaded, "Downloading and verifying update...")

    window.run_job(lambda: check(server), checked, "Checking for updates...")
