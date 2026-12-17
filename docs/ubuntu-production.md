# Ubuntu 24.04 deployment with shared SQLite

For the WineHQ 11 unified builder, use [the current toolchain and release runbook](unified-builder.md).

Target: **https://doc-ver.roosso.website**, Ubuntu 24.04 **amd64**. Django,
Gunicorn and Nginx run on the host, sharing SQLite at
`/opt/docver/data/database/db.sqlite3` with the build worker. Docker is used only
for desktop toolchain preparation and sequential packaging. Setup adopts the
existing, migrated SQLite database without replacing it; fresh installs create
it only when absent. Do not treat this procedure as executed
production acceptance: see `sqlite-deployment-validation.md` for evidence.

## Capacity and prerequisites

The supplied starting limits target a 2 GB RAM / 4 GB swap server: one Gunicorn
worker with two threads, one desktop build at a time, 0.75 CPU, 1 GB container RAM
and **4 GB total RAM+swap**, a four-hour timeout and a 12 GB free-space floor.
These are conservative starting limits, not a demonstrated capacity guarantee.
Wine/PyInstaller and initial toolchain preparation may need more memory. Docker
image preparation does not inherit packaging-container limits. Run preparation in
a maintenance window, monitor `free -h`, `df -h`, `docker system df` and the kernel
journal, and increase capacity if an OOM occurs. Do not automatically delete old
images or releases. Forty GB can fill quickly with Qt images and release history.

Point the domain's A/AAAA records at this host and allow inbound TCP 80/443 using
the host's existing firewall policy. Do not expose Docker or port 8013.
Do not change the host's swap/firewall/shared Nginx configuration automatically.
Replace `REPOSITORY_URL` with your actual GitHub repository URL.

## Clone and provision

After reviewing and committing this change, on a fresh server:

```sh
sudo apt-get update
sudo apt-get install -y git
sudo install -d -o root -g root -m 0755 /opt/docver
sudo git clone REPOSITORY_URL /opt/docver/source
cd /opt/docver/source
python3 scripts/verify-source.py
sudo sh scripts/setup-ubuntu.sh
sudo sh scripts/host-manage.sh createsuperuser
sudo sh scripts/enable-https.sh YOUR_CERTIFICATE_CONTACT_EMAIL
sudo certbot renew --dry-run
sudo systemctl status docver-gunicorn docver-build-worker
curl --fail --head https://doc-ver.roosso.website/
```

The setup script installs Docker Engine from Docker's Ubuntu repository if Docker
is absent, installs Python/backend dependencies, creates dedicated
accounts/directories, generates a Django secret and an Ed25519 signing key, applies
committed migrations, collects static files and installs both systemd services.
It does not remove conflicting Docker packages or replace the SQLite file.
Repeat runs preserve environment secrets and signing keys, remove obsolete
`POSTGRES_*` assignments, and set `DOCVER_SQLITE_PATH` in both environments.
Only existing Doc-Ver services are stopped before provisioning and migrations;
failures leave them stopped for inspection. Do this when no build is running.
An existing environment with a missing signer fails closed: restore the original
key backup rather than generating a new signing identity. A partial environment
pair also requires restoration before continuing.

Nginx changes are limited to `/etc/nginx/sites-available/docver.conf`, its own
`sites-enabled` link and `/etc/nginx/docver-releases.conf`. The installer refuses
an existing unowned file or another vhost already declaring this domain, validates
with `nginx -t` and restores its files if validation fails. It retains an existing
Doc-Ver HTTPS configuration on a repeated bootstrap. It never removes the default
site or edits other websites. Certbot uses **certonly --webroot**, not the Nginx
rewriter. It installs only a domain-specific renewal reload hook.

Static files are public. Application media is private (`/media/` returns 404);
`/_media/` is internal-only for any application-authorized media serving. Private
repository graph objects live separately in `/opt/docver/data/graphs` and are
served by the existing authenticated application endpoints. Releases use the
existing Django download authorization and internal `/_releases/` alias.

## Environment and ownership

Setup creates `/opt/docver/config/web.env` (root:docver-web, 0640) and
`worker.env` (root:docver-build, 0640). They contain a matching Django secret,
production origin and storage paths. Do not commit or print them.
Use `.env.example` as the variable inventory, not as a replacement for these files.

| Configuration | Value / requirement |
| --- | --- |
| `DJANGO_SECRET_KEY` | Generated once, retained on reruns |
| `DOCVER_SQLITE_PATH` | `/opt/docver/data/database/db.sqlite3` in both environments |
| `DJANGO_DEBUG` | `0` |
| `DJANGO_ALLOWED_HOSTS` | `doc-ver.roosso.website` |
| `CSRF_TRUSTED_ORIGINS`, `DOCVER_SERVER_URL` | `https://doc-ver.roosso.website` |
| `FOLIO_HTTPS`, `DOCVER_TRUST_PROXY` | `1`; Nginx replaces forwarded headers |
| `RELEASE_SOURCE_COMMIT`, `BUILD_IMAGE` | Initially empty; select only after preparation |
| `RELEASE_REQUIRE_SIGNATURE` | `1` |
| `RELEASE_SIGNING_KEY` | Worker environment only; `/opt/docver/secrets/release-signing.pem` |
| `DOCVER_RELEASE_WRITER` | Set to `1` by worker unit, forced `0` by Gunicorn unit; do not put in shared environments |
| `BUILD_MEMORY`, `BUILD_MEMORY_SWAP`, `BUILD_CPUS` | `1g`, `4g`, `0.75` |
| `BUILD_TIMEOUT`, `BUILD_MIN_FREE_BYTES` | `14400`, `12884901888` |
| `RELEASE_RETENTION` | `3`; cleanup still excludes published/active releases |
| `SMTP_HOST/PORT/USER/PASSWORD/TLS`, `DEFAULT_FROM_EMAIL` | Configure your mail provider for registration/recovery; no credentials are supplied |
| SMS gateway settings | Configure separately if mobile delivery is required |

The worker owns release and log roots, mode 2750. The web account reads releases
and logs; Nginx reads releases only. Neither has directory write permission.
Both service accounts belong to `docver-db`. The database directory is
root:docver-db, mode **2770** (setgid); the database and existing WAL/SHM/journal
files are root:docver-db, mode **0660**. New sidecars inherit the directory group.
Both units allow this directory in `ReadWritePaths` and use **UMask=0007**;
operator management/release wrappers use the same mask. Never run ad hoc SQLite
tools with a restrictive mask that prevents the other service from writing.
The web account also writes media, internal history and private graph storage.
Source, venvs, environment files and service definitions are operator-owned.
The worker alone joins the Docker group, which is administrator-equivalent.
No Docker socket or signing key is mounted in a build container. The Gunicorn
unit explicitly hides the socket, secrets and builder work/cache directories.

Publication, rollback and deletion requests now run asynchronously in the worker.
The web account updates DB requests/acceptance notes but never writes artifact
storage or reads the private signer. Operation status/errors appear on the release
page and in the read-only Django admin. Worker crashes fail active operations for
explicit operator inspection/retry; they are not silently replayed.

## Provision the desktop public key

Setup generates the private key once, with root:docver-build 0640 permissions,
outside the checkout. Back it up securely; do not rotate it on a routine deployment.
Only the corresponding PUBLIC file `/opt/docver/config/update-public-key.pem`
must be copied to the maintainer's checkout as `desktop/update-public-key.pem`.

For example, on the maintainer workstation:

```sh
scp SERVER:/opt/docver/config/update-public-key.pem desktop/update-public-key.pem
git add desktop/update-public-key.pem
git diff --cached -- desktop/update-public-key.pem
git commit -m "Provision Doc-Ver public update verification key"
# Review, then push yourself. No script pushes.
```

After reviewing and pushing that public-key-only change yourself, deploy it:

```sh
cd /opt/docver/source
sudo git fetch origin
sudo git checkout --detach REVIEWED_FULL_PUBLIC_KEY_COMMIT
python3 scripts/verify-source.py
```

Never copy the private key
into the checkout. Before a build, the worker loads the committed public key and
requires it to match the host signer. Packaging also rejects missing, empty,
malformed or non-Ed25519 keys. Artifact records retain the key fingerprint;
publication refuses a mismatching signer. Existing published downloads are not
removed by the schema update, but artifacts lacking a fingerprint cannot be
republished as signed releases until rebuilt under a new version. Plan key
rotation separately: clients containing the old key cannot trust a new signer.

## Prepare the unified image

Image preparation needs internet access to official upstream distribution sources.
Runtime packaging is offline. Set verified values in the root-owned
`/opt/docver/config/builder.env` (0600):

```dotenv
UBUNTU_IMAGE=ubuntu:24.04@sha256:VERIFIED_64_HEX_DIGEST
APT_SNAPSHOT=VERIFIED_YYYYMMDDTHHMMSSZ
PYTHON_WINDOWS_VERSION=3.13.5
PYTHON_WINDOWS_SHA256=VERIFIED_64_HEX_INSTALLER_SHA256
INNO_VERSION=6.7.4
INNO_SHA256=VERIFIED_64_HEX_INSTALLER_SHA256
```

These placeholders deliberately fail validation. Obtain an Ubuntu manifest digest
for amd64, select a real Ubuntu snapshot timestamp, and independently verify the
official Python/Inno installer checksums. The example Inno hash in `.env.example`
must also be verified against the selected installer. Do not treat calculating a
hash from an unauthenticated download as independent provenance verification.

```sh
cd /opt/docver/source
COMMIT="$(git rev-parse HEAD)"
python3 scripts/verify-source.py --commit "$COMMIT"
sudo env DOCVER_ENV_FILE=/opt/docver/config/builder.env \
  RELEASE_SOURCE_COMMIT="$COMMIT" sh scripts/prepare-builders.sh

IMAGE="$(sudo docker image inspect --format '{{.Id}}' "docver-builder:$COMMIT")"
sudo /opt/docver/worker-venv/bin/python scripts/select-build.py "$COMMIT" "$IMAGE"
sudo docker image inspect "docver-builder:$COMMIT"
```

Preparation exports only the committed Dockerfile, entrypoint, dependency file
and Docker ignore file into a temporary context. The image is tagged
`docver-builder:<full_source_commit>`. A label fingerprints those files plus every
toolchain build argument. A source-only change reuses the matching existing image
and adds the new commit tag; it does not reinstall Wine/Qt/Python. A toolchain
change prepares a new image. An existing commit tag with different inputs is
rejected rather than overwritten. Jobs store immutable image IDs and the worker
checks the commit tag resolves to the captured ID before launching.

`select-build.py` validates the source/image/key, briefly stops only the two
Doc-Ver services, updates their selected inputs, and restarts them. Use it when
there are no running builds; stopping a worker marks an interrupted build failed
on recovery. It does not update schema/source automatically.

The effective image build command is:

```sh
docker build --platform linux/amd64 \
  --label "io.docver.toolchain=COMPUTED_INPUT_SHA256" \
  --tag "docver-builder:$COMMIT" \
  --build-arg "UBUNTU_IMAGE=$UBUNTU_IMAGE" \
  --build-arg "APT_SNAPSHOT=$APT_SNAPSHOT" \
  --build-arg "PYTHON_WINDOWS_VERSION=$PYTHON_WINDOWS_VERSION" \
  --build-arg "PYTHON_WINDOWS_SHA256=$PYTHON_WINDOWS_SHA256" \
  --build-arg "INNO_VERSION=$INNO_VERSION" \
  --build-arg "INNO_SHA256=$INNO_SHA256" COMMITTED_TEMPORARY_DOCKER_CONTEXT
```

Use the preparation wrapper to compute the fingerprint/context correctly.

## Build, accept and publish

```sh
cd /opt/docver/source
# Queue both platforms with the same immutable image, sequentially:
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-all.sh 1.3.0 --packaging onedir
# Alternatively, use these two commands instead of build-all:
# sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-windows.sh 1.3.0 --packaging onedir
# sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-linux.sh 1.3.0
journalctl -u docver-build-worker -f
```

The public container selector is `BUILD_PLATFORM=windows` or `BUILD_PLATFORM=linux`.
The worker supplies it along with version, commit, public origin and packaging mode.
Windows always produces `Doc-Ver-Setup.exe`; either Windows payload mode is allowed.
Linux always produces `DocVer-linux-x64.zip` with the complete directory bundle.
Temporary containers are removed on success/failure/cancellation; crash recovery
removes abandoned containers before another job. Work directories are ephemeral;
release files and per-platform PyInstaller caches persist.

```sh
RELEASE_DIR=/opt/docver/data/releases/v1.3.0
sudo test -s "$RELEASE_DIR/Doc-Ver-Setup.exe"
sudo file "$RELEASE_DIR/Doc-Ver-Setup.exe"
sudo unzip -t "$RELEASE_DIR/DocVer-linux-x64.zip"
sudo sha256sum "$RELEASE_DIR/Doc-Ver-Setup.exe" "$RELEASE_DIR/DocVer-linux-x64.zip"
```

Copy the new artifacts to real target OS acceptance machines. On Windows, use an
isolated account with no existing Doc-Ver install/protocol registration:

```powershell
powershell -File scripts/check-windows-installer.ps1 -Installer build_work/Doc-Ver-Setup.exe
```

On Ubuntu 24.04 desktop, with the ZIP copied to the working directory:

```sh
ACCEPTANCE_DIR="$(mktemp -d)"
unzip DocVer-linux-x64.zip -d "$ACCEPTANCE_DIR"
chmod +x "$ACCEPTANCE_DIR/DocVer-linux-x64/DocVer-linux-x64"
cd /path/to/source/doc_ver
python3 -m tests.linux_packaged_check "$ACCEPTANCE_DIR/DocVer-linux-x64/DocVer-linux-x64"
```

Also test the graphical UI and Word/Excel/PowerPoint comparisons, branches,
restore/revert, clone/push/pull/merge, permissions, browser desktop authentication
and two-client sync. Do not attest native workflows based on mocked compiler tests.

```sh
cd /opt/docver/source
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate 1.3.0 --platform windows --notes 'ACTUAL Windows installer and workflow results'
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate 1.3.0 --platform linux --notes 'ACTUAL Ubuntu startup and workflow results'
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/publish-release.sh 1.3.0
# Wait for the publication operation to succeed in the dashboard.
sudo sh -c 'cd /opt/docver/data/releases/v1.3.0 && sha256sum --check checksums.sha256'
```

Verify HTTP downloads and their bytes on the server:

```sh
VERIFY_DIR="$(mktemp -d)"
ORIGIN=https://doc-ver.roosso.website
curl --fail --location "$ORIGIN/download/windows/1.3.0/" -o "$VERIFY_DIR/Doc-Ver-Setup.exe"
curl --fail --location "$ORIGIN/download/linux/1.3.0/" -o "$VERIFY_DIR/DocVer-linux-x64.zip"
sudo cp /opt/docver/data/releases/v1.3.0/checksums.sha256 "$VERIFY_DIR/checksums.sha256"
(cd "$VERIFY_DIR" && sha256sum --check checksums.sha256)
curl --fail --range 0-1023 --dump-header - --output /dev/null "$ORIGIN/download/windows/1.3.0/"
# Expect 206 / Content-Range above and 404 below.
curl --silent --output /dev/null --write-out '%{http_code}\n' "$ORIGIN/_releases/v1.3.0/Doc-Ver-Setup.exe"
curl --fail "$ORIGIN/api/releases/latest/?platform=windows&architecture=x64"
```

Cancellation/retry/rollback retain the existing scripts. Set
`DOCVER_ENV_FILE=/opt/docver/config/web.env` when invoking them through sudo.
`cleanup-releases.sh` previews; `--apply` queues worker-owned deletions. Monitor
release operations for failures. Back up SQLite, releases, private graph/media
storage, environments and signer independently. Preserve image IDs referenced by
queued jobs; do not use blanket Docker pruning on this host.

## Verification and upgrades

Run `python scripts/test-all.py` in an environment containing desktop/test
dependencies, and `python scripts/verify-clean-checkout.py` to test a temporary
candidate Git commit/archive independently of ignored working files. The latter
does not commit or push your branch. On the Ubuntu deployment, run
`sudo sh scripts/host-manage.sh check --deploy` and native acceptance separately.

For existing deployments, back up first; retain both folio 0006 branches and the
0007 merge. Review `migrate --plan`, apply committed migrations, restart the worker
and web service, and reconcile existing artifact ownership explicitly. Do not
regenerate migrations, fake schema state, replace secrets, or run the bootstrap
over an unrelated deployment. No migration history is changed by the SQLite switch.

## Deploy to the existing SQLite host

Place the reviewed source changes at `/opt/docver/source` first, retaining its
root ownership. No commit or push is performed by these commands. Wait for active
builds/publications to finish before stopping the two Doc-Ver services. The
existing portfolio website and unrelated Nginx configurations are untouched.

```sh
cd /opt/docver/source
sudo systemctl stop docver-gunicorn docver-build-worker
sudo test -f /opt/docver/data/database/db.sqlite3
sudo install -d -o root -g root -m 0700 /opt/docver/backups
# SQLite backup API includes committed WAL contents; never copy only a live DB.
sudo python3 - <<'PY'
import datetime, os, sqlite3
from pathlib import Path
os.umask(0o077)
target = Path('/opt/docver/backups') / (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.sqlite3')
source = sqlite3.connect('file:/opt/docver/data/database/db.sqlite3?mode=ro', uri=True)
backup = sqlite3.connect(target)
try:
    source.backup(backup)
    assert backup.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
finally:
    backup.close()
    source.close()
print(target)
PY
# Preserve secrets/signers separately in a root-only, uniquely named backup.
sudo sh -c 'umask 077; tar -czf "/opt/docver/backups/config-$(date -u +%Y%m%dT%H%M%S%N).tgz" -C /opt/docver config secrets'
sudo sh scripts/setup-ubuntu.sh
sudo sh scripts/host-manage.sh migrate --check
sudo sh scripts/host-manage.sh check --deploy
sudo systemd-analyze verify /etc/systemd/system/docver-gunicorn.service /etc/systemd/system/docver-build-worker.service
sudo systemctl is-active docver-gunicorn docver-build-worker
sudo -u docver-web id
sudo -u docver-build id
sudo stat -c '%U:%G %a %n' /opt/docver/data/database /opt/docver/data/database/db.sqlite3
sudo /opt/docver/worker-venv/bin/python scripts/test-sqlite-deployment.py
curl --fail --head https://doc-ver.roosso.website/
sudo journalctl -u docver-gunicorn -u docver-build-worker -n 100 --no-pager
```

The integration test uses temporary databases, applies all committed migrations,
and exercises both real service identities, including concurrent writes and
WAL/SHM/rollback journal creation. It never writes production application data.
On test hosts only, missing test accounts/group are created and cleaned up.
For the complete backend/desktop suites, run `python scripts/test-all.py` in the
development environment with desktop dependencies installed.

SQLite uses WAL, a **30-second busy timeout** on every Django connection and
**IMMEDIATE** transactions. Writers serialize before reading mutable state;
readers can continue during a write. The worker's host lock still guarantees one
sequential build processor. Builds run outside database transactions. Keep write
transactions short: a writer held beyond the timeout can still produce a lock
error. Store this database on local disk, shared by these host services, never
inside the builder or on a network filesystem. Do not delete WAL/SHM files to
resolve locks. Investigate long transactions and service logs instead.

The database group grants both services full database access, not per-table
authorization. Docker, release storage writes and signing remain confined to the
worker. Existing PostgreSQL packages/services are neither needed nor removed or
stopped automatically, since another website may use them.

Installation references: [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
and [Certbot webroot and renewal](https://eff-certbot.readthedocs.io/en/stable/using.html).
