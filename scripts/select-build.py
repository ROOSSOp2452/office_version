"""Atomically select already prepared immutable inputs in both host environments."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def main():
    if os.geteuid() != 0 or len(sys.argv) != 3:
        raise SystemExit("Usage (root): python3 scripts/select-build.py FULL_COMMIT sha256:IMAGE_ID")
    commit, image = sys.argv[1:]
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise SystemExit("Use a full commit and immutable local image ID")
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, str(root / "scripts/verify-source.py"), "--commit", commit], check=True)
    tagged = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", "docver-builder:" + commit], text=True).strip()
    if tagged != image:
        raise SystemExit("Image ID does not match the commit tag")
    # Check exact committed key against the provisioned signer before accepting builds.
    from cryptography.hazmat.primitives.serialization import load_pem_private_key, load_pem_public_key, Encoding, PublicFormat
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    public = load_pem_public_key(subprocess.check_output(["git", "-C", str(root), "show", commit + ":desktop/update-public-key.pem"]))
    private = load_pem_private_key(Path("/opt/docver/secrets/release-signing.pem").read_bytes(), password=None)
    if not isinstance(public, Ed25519PublicKey) or public.public_bytes(Encoding.Raw, PublicFormat.Raw) != private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw):
        raise SystemExit("Committed public key does not match the provisioned signer")
    replacements = []
    for name in ("web.env", "worker.env"):
        path = Path("/opt/docver/config") / name
        metadata = path.stat()
        original = path.read_text()
        text = original
        for key, value in (("RELEASE_SOURCE_COMMIT", commit), ("BUILD_IMAGE", image)):
            text, count = re.subn(r"^" + key + r"=.*$", key + "=" + value, text, flags=re.MULTILINE)
            if count != 1:
                raise SystemExit("Expected one " + key + " in " + str(path))
        replacements.append((path, metadata, original, text))

    def replace(path, metadata, text):
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, metadata.st_uid, metadata.st_gid)
        os.chmod(temporary, 0o640)
        os.replace(temporary, path)

    # Validate both files before stopping consumers, and restore both on failure.
    subprocess.run(["systemctl", "stop", "docver-gunicorn", "docver-build-worker"], check=True)
    try:
        for path, metadata, original, text in replacements:
            replace(path, metadata, text)
    except Exception:
        for path, metadata, original, text in replacements:
            replace(path, metadata, original)
        raise
    finally:
        subprocess.run(["systemctl", "start", "docver-gunicorn", "docver-build-worker"], check=True)
    print("Selected", commit, image)


if __name__ == "__main__":
    main()
