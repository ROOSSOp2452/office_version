"""Root-only, idempotent Doc-Ver environment/database/key provisioning.

Updates only database settings in existing environments; never rotates secrets.
"""
import os
from pathlib import Path
import grp
import secrets
import shlex
import re
import sqlite3
import tempfile


DATABASE = Path("/opt/docver/data/database/db.sqlite3")


def sqlite_environment(path):
    """Preserve unrelated lines verbatim, including quoting and operator secrets."""
    original = path.read_text()
    lines = [line for line in original.splitlines(keepends=True)
             if not re.match(r"^\s*(?:export\s+)?(?:POSTGRES_\w+|DOCVER_SQLITE_PATH)\s*=", line)]
    text = "".join(lines).rstrip("\n") + f"\nDOCVER_SQLITE_PATH={DATABASE}\n"
    if original == text:
        return
    metadata = path.stat()
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.chown(temporary, metadata.st_uid, metadata.st_gid)
        os.chmod(temporary, metadata.st_mode & 0o777)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def provision_database(path=None):
    """Run with consumers stopped. Never truncate/copy/unlink a database or WAL."""
    path = DATABASE if path is None else path
    group = grp.getgrnam("docver-db").gr_gid
    if path.parent.is_symlink() or path.is_symlink():
        raise SystemExit("Refusing a symlinked database directory/file")
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chown(path.parent, 0, group)
    path.parent.chmod(0o2770)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    for item in [path, *(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))]:
        if item.is_symlink():
            raise SystemExit("Refusing a symlinked SQLite sidecar")
        if item.exists():
            os.chown(item, 0, group)
            item.chmod(0o660)
    # URI rw prevents accidental replacement if the file disappears.
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=30)
    try:
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SystemExit("SQLite integrity check failed; restore/inspect explicitly")
        if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise SystemExit("Could not enable SQLite WAL mode")
    finally:
        connection.close()


def exclusive(path, data, group, mode=0o640):
    path = Path(path)
    if path.exists():
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w") as stream:
        stream.write(data)
    os.chown(path, 0, grp.getgrnam(group).gr_gid)
    os.chmod(path, mode)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run through setup-ubuntu.sh as root")
    os.umask(0o007)
    config = Path("/opt/docver/config")
    web = config / "web.env"
    worker = config / "worker.env"
    if web.exists() != worker.exists():
        raise SystemExit("Only one environment exists; restore the matching environment before continuing")
    existing_environment = worker.exists()
    if not web.exists():
        shared = dict(DJANGO_SECRET_KEY=secrets.token_urlsafe(64), DJANGO_DEBUG="0",
            DJANGO_ALLOWED_HOSTS="doc-ver.roosso.website", CSRF_TRUSTED_ORIGINS="https://doc-ver.roosso.website",
            FOLIO_HTTPS="1", DOCVER_TRUST_PROXY="1", SECURE_HSTS_SECONDS="3600",
            DOCVER_SQLITE_PATH=str(DATABASE),
            DOCVER_INTERNAL_STORAGE="/opt/docver/data/internal-history", DOCVER_MEDIA_ROOT="/opt/docver/data/media",
            DOCVER_STATIC_ROOT="/opt/docver/data/static", FOLIO_GRAPH_STORAGE_DIR="/opt/docver/data/graphs",
            RELEASE_ROOT="/opt/docver/data/releases", BUILD_LOG_ROOT="/opt/docver/data/logs",
            BUILD_WORK_ROOT="/opt/docver/data/work", BUILD_CACHE_ROOT="/opt/docver/data/cache",
            BUILD_SOURCE_REPOSITORY="/opt/docver/source", RELEASE_SOURCE_COMMIT="", BUILD_IMAGE="",
            DOCVER_SERVER_URL="https://doc-ver.roosso.website", DOCVER_PYTHON="/opt/docver/worker-venv/bin/python",
            BUILD_CPUS="0.75", BUILD_MEMORY="1g", BUILD_MEMORY_SWAP="4g", BUILD_TIMEOUT="14400",
            BUILD_MIN_FREE_BYTES="12884901888", RELEASE_REQUIRE_SIGNATURE="1", RELEASE_RETENTION="3")
        encode = lambda values: "".join(f"{key}={shlex.quote(value)}\n" for key, value in values.items())
        exclusive(web, encode(shared), "docver-web")
        exclusive(worker, encode({**shared, "RELEASE_SIGNING_KEY": "/opt/docver/secrets/release-signing.pem"}), "docver-build")
    values = dict(line.split("=", 1) for line in shlex.split(worker.read_text(), comments=True))
    private = Path(values.get("RELEASE_SIGNING_KEY") or "/opt/docver/secrets/release-signing.pem")
    public_path = config / "update-public-key.pem"
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption, load_pem_private_key
    if not private.exists():
        if public_path.exists() or existing_environment:
            raise SystemExit("Existing deployment signer missing; restore its private-key backup, do not rotate silently")
        key = Ed25519PrivateKey.generate()
        exclusive(private, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode(), "docver-build")
    key = load_pem_private_key(private.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("Existing signer is not Ed25519")
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    if public_path.exists() and public_path.read_text() != public:
        raise SystemExit("Public/private key mismatch; refusing key rotation")
    exclusive(public_path, public, "root", 0o644)
    provision_database()
    for path in (web, worker):
        sqlite_environment(path)
    print("Host environments and signing key provisioned. Commit config/update-public-key.pem as desktop/update-public-key.pem before preparing builds.")


if __name__ == "__main__":
    main()
