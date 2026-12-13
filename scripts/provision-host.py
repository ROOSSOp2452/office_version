"""Root-only, idempotent Doc-Ver environment/database/key provisioning.

Never prints credentials, overwrites environment files, or rotates existing keys.
"""
import os
from pathlib import Path
import grp
import secrets
import shlex
import subprocess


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
    config = Path("/opt/docver/config")
    web = config / "web.env"
    worker = config / "worker.env"
    if web.exists() != worker.exists():
        raise SystemExit("Only one environment exists; restore the matching environment before continuing")
    if not web.exists():
        # Refuse to adopt a database/role without its original credentials.
        query = "SELECT 1 FROM pg_database WHERE datname='docver' UNION ALL SELECT 1 FROM pg_roles WHERE rolname='docver';"
        existing = subprocess.check_output(["runuser", "-u", "postgres", "--", "psql", "-At", "-c", query], text=True)
        if existing.strip():
            raise SystemExit("Existing docver database/role detected without environment. Restore credentials; refusing replacement.")
        password = secrets.token_hex(32)
        shared = dict(DJANGO_SECRET_KEY=secrets.token_urlsafe(64), DJANGO_DEBUG="0",
            DJANGO_ALLOWED_HOSTS="doc-ver.roosso.website", CSRF_TRUSTED_ORIGINS="https://doc-ver.roosso.website",
            FOLIO_HTTPS="1", DOCVER_TRUST_PROXY="1", SECURE_HSTS_SECONDS="3600",
            POSTGRES_HOST="127.0.0.1", POSTGRES_PORT="5432", POSTGRES_DB="docver",
            POSTGRES_USER="docver", POSTGRES_PASSWORD=password,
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
    # Resume after interrupted provisioning without rotating credentials.
    def psql(query):
        return subprocess.check_output(["runuser", "-u", "postgres", "--", "psql", "-At", "-v", "ON_ERROR_STOP=1"],
                                       input=query, text=True).strip()
    values = dict(line.split("=", 1) for line in shlex.split(web.read_text(), comments=True))
    if values.get("POSTGRES_DB") != "docver" or values.get("POSTGRES_USER") != "docver":
        raise SystemExit("Custom database environment: provision it separately; this helper manages only docver")
    if not psql("SELECT 1 FROM pg_roles WHERE rolname='docver';"):
        password_sql = values["POSTGRES_PASSWORD"].replace("'", "''")
        psql(f"CREATE ROLE docver LOGIN PASSWORD '{password_sql}';")
    if not psql("SELECT 1 FROM pg_database WHERE datname='docver';"):
        psql("CREATE DATABASE docver OWNER docver;")
    private = Path("/opt/docver/secrets/release-signing.pem")
    public_path = config / "update-public-key.pem"
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption, load_pem_private_key
    if not private.exists():
        if public_path.exists():
            raise SystemExit("Public key already provisioned but signer missing; restore its private-key backup, do not rotate silently")
        key = Ed25519PrivateKey.generate()
        exclusive(private, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode(), "docver-build")
    key = load_pem_private_key(private.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("Existing signer is not Ed25519")
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    if public_path.exists() and public_path.read_text() != public:
        raise SystemExit("Public/private key mismatch; refusing key rotation")
    exclusive(public_path, public, "root", 0o644)
    print("Host environments and signing key provisioned. Commit config/update-public-key.pem as desktop/update-public-key.pem before preparing builds.")


if __name__ == "__main__":
    main()
