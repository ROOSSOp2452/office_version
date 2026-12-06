# Current desktop packaging

See [desktop improvements](desktop-improvements.md) for the new Windows wizard, Inno compiler checksum, artifact names, and compatibility limits. New Windows releases use `Doc-Ver-Setup.exe` or `Doc-Ver.zip`; older published artifacts remain supported.

# Ubuntu deployment and release operations

## Existing project and implementation choices

- `doc_ver/launch.py` starts the desktop. `folio/settings.py` puts local SQLite
  history under `%LOCALAPPDATA%/FolioHistory` or `$XDG_DATA_HOME/FolioHistory`
  (default `~/.local/share/FolioHistory`). Desktop authentication uses Windows
  Credential Manager or Secret Service on Linux. The watchdog observer already
  selects the platform implementation; periodic scans remain its fallback.
- `folio` contains document parsing, staging, commits, branches, merges, working
  copies and remote graph sync. These workflows are retained.
- `user` provides accounts, repository/collaboration APIs and dashboard views.
  The new app uses the existing Account model, authentication and dashboard base.
  Thumbnail generation uses Pillow, already required by python-pptx, so the
  production web server does not need Qt libraries.
- `website` remains the separate public showcase. Downloads now use release
  records instead of streaming a hard-coded executable through Django. Existing
  route names and the homepage OS selector still work.
- `doc_ver/settings.py` retains SQLite for development and switches to PostgreSQL
  only when `POSTGRES_HOST` is set. Desktop settings always keep local SQLite.
  Existing database blobs remain supported; new graph objects can use the mounted
  private repository storage via `FOLIO_GRAPH_STORAGE_DIR`.
- Original `build_exe.py`, `build_linux.py` and installer sources remain available.
  Docker builds use the new shared `desktop/build.spec` and explicit source
  allowlist. Windows uses Windows Python under Wine; Linux uses native Python.

## Boundaries and supported targets

Production host: Ubuntu 24.04 x86-64 with Docker Engine and Compose v2, systemd,
Python 3.12+, Git, OpenSSL and enough disk for images, Wine, Qt, caches and retained
releases. Budget at least 20 GB free for image preparation, plus artifacts; runtime
builds require 8 GiB free by default. A 4–6 GB RAM host needs conservative worker
limits and swap; measure production load before building. Image preparation is an
operator maintenance task, sequential by default in the preparation script.

Targets: Windows 10/11 x64, and Ubuntu 24.04 x86-64 with a graphical session,
glibc 2.39+, OpenGL and X11/XWayland runtime libraries. Other Linux distributions
are not claimed compatible until tested. Qt's prebuilt binaries have their own
glibc requirements; building an older Python bootloader alone cannot lower them.
See [Qt Linux requirements](https://doc.qt.io/qt-6/linux.html) and
[PyInstaller platform guidance](https://pyinstaller.org/en/stable/usage.html).

The default outputs are `DocVer-windows-x64.exe` and `DocVer-linux-x64`. Directory
mode produces `DocVer-windows-x64.zip` or `DocVer-linux-x64.zip`; it cannot be
distributed as a single standalone executable. Extract the complete ZIP. AppImage
and deb packages are not implemented. The UI keeps the established Doc-Ver
branding while file names use DocVer as requested. After placing a portable app
in its permanent folder, use Tools → Register desktop links to associate
`foliohistory://` links with that copy for your user account. On Linux this uses
`xdg-mime` and a per-user desktop entry following the
[Desktop Entry specification](https://specifications.freedesktop.org/desktop-entry/latest-single/).
Register again if the executable moves; File → Clone repository also works directly.

## Initial installation

1. Install Docker Engine and its Compose plugin using Docker's Ubuntu instructions.
   Keep the daemon private. Create an operator-controlled checkout at
   `/opt/docver/source`. Never allow website users to modify it or builder images.
   Create a service account with UID/GID 10001, matching the backend container.
   Check that this UID/GID is unused before creating it; adapt both Dockerfile and
   host configuration if your server already assigns it.

   ```sh
   sudo groupadd --gid 10001 docver
   sudo useradd --uid 10001 --gid docver --create-home --shell /usr/sbin/nologin docver
   sudo usermod -aG docker docver
   sudo install -d -o docver -g docver -m 0755 /opt/docver/data
   sudo install -d -o docver -g docver -m 0755 /opt/docver/data/releases /opt/docver/data/logs /opt/docver/data/work /opt/docver/data/cache /opt/docver/data/repositories /opt/docver/data/media /opt/docver/data/static
   sudo install -d -o docver -g docver -m 0700 /opt/docver/secrets
   ```

   Docker group membership is host-root-equivalent. Only the trusted worker gets
   it. The web container gets neither Docker CLI nor a socket. Builders have no
   network, credentials or source mounts and run under the service account UID,
   with dropped capabilities, PID/memory/CPU limits and no privilege escalation.

2. Generate a manifest signing key and export only its public key to the desktop
   build context. Keep a secure offline backup of the private key.

   ```sh
   sudo -u docver openssl genpkey -algorithm ED25519 -out /opt/docver/secrets/release-signing.pem
   sudo chmod 0400 /opt/docver/secrets/release-signing.pem
   cd /opt/docver/source
   sudo -u docver openssl pkey -in /opt/docver/secrets/release-signing.pem -pubout > desktop/update-public-key.pem
   chmod +x scripts/*.sh
   ```

   Commit the public key and reviewed implementation. Never commit the private
   key. Empty/missing public keys disable desktop update verification; the updater
   fails closed. Replacing the key requires a deliberate migration of client trust,
   not simply rotating it on the server. Keep the same key across routine releases.

3. Copy `.env.example` to `.env`. Set strong unique Django/database secrets, your
   hostname and HTTPS CSRF origin, all host paths, and `RELEASE_SOURCE_COMMIT` to
   the trusted full 40-character Git commit. Set `PYTHON_WINDOWS_SHA256` to the
   verified SHA-256 of the official Python 3.13.5 AMD64 full Windows installer at
   `https://www.python.org/ftp/python/3.13.5/python-3.13.5-amd64.exe`.
   Verify upstream provenance before recording that checksum; image construction
   intentionally fails if it is missing or incorrect. Do not substitute a Linux
   Python installation in the Windows image.

   Mount valid certificate/full-chain and private-key files from your own server
   using `TLS_CERTIFICATE` and `TLS_PRIVATE_KEY`. Certificate acquisition/renewal is
   managed by your existing server certificate tooling. Reload Nginx after renewal.
   Compose serves HTTP redirects on 80 and HTTPS on 443. Do not expose backend 8000
   or database 5432 publicly; the DB mapping is loopback-only for the host worker.
   HSTS defaults to one hour in `.env.example`, without subdomains/preload. Increase
   it only after validating your HTTPS deployment and certificate renewal.

   Make `.env` readable only to your operator and service account. Systemd reads
   it as an EnvironmentFile; use simple `KEY=value` assignments. Compose overrides
   host paths and DB hostname inside the backend. Never set `DJANGO_DEBUG=1` in
   production. `DOCVER_TRUST_PROXY` is enabled only in the private backend container.

4. Prepare and start the backend. Schema migrations are explicit and are not run
   on every process restart. Back up an existing database first.

   ```sh
   docker compose build docver-backend
   docker compose up -d docver-db
   docker compose run --rm docver-backend python manage.py migrate --noinput
   docker compose run --rm docver-backend python manage.py collectstatic --noinput
   docker compose run --rm docver-backend python manage.py createsuperuser
   docker compose up -d docver-backend docver-nginx
   docker compose exec docver-nginx nginx -t
   ```

   For existing SQLite production data, rehearse migration into an empty PostgreSQL
   database using Django `dumpdata --natural-foreign --natural-primary` and
   `loaddata`, excluding contenttypes and auth permissions. Preserve all custom
   accounts, repositories, namespaces, binary graph objects and desktop sessions;
   compare counts and run workflow tests before switching traffic. Copy private
   graph storage too. Do not point production at an empty PostgreSQL database and
   assume SQLite data was migrated automatically.

5. Prepare builder images from the clean, trusted checkout:

   ```sh
   ./scripts/prepare-builders.sh
   ```

   The script checks for uncommitted files and a public signing key, and tags images
   by full source commit. Dependencies are installed and `pip check` runs during
   image preparation, benefiting from Docker layers and pip cache where available.
   The runtime job uses the immutable source snapshot in that operator-built image;
   it never runs arbitrary submitted code or accepts a shell command through HTTP.
   Ensure `.env` contains the printed commit, then recreate the backend so queued
   jobs reference the matching images. Keep old image tags until their jobs finish.
   Images must be rebuilt explicitly after dependency or source changes; restarting
   the backend never rebuilds an executable.

6. Install the trusted worker on the host:

   ```sh
   sudo python3 -m venv /opt/docver/worker-venv
   sudo /opt/docver/worker-venv/bin/pip install -r /opt/docver/source/docker/requirements.backend.txt
   sudo cp docker/docver-build-worker.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now docver-build-worker
   sudo systemctl status docver-build-worker
   ```

   Adapt the service WorkingDirectory, EnvironmentFile and ReadWritePaths if you
   use other locations. Start only one worker for this deployment. A host `flock`
   and atomic job claiming enforce sequential builds. A second worker exits. The
   host environment must use loopback `POSTGRES_HOST`, the correct published DB
   port, and the same `RELEASE_ROOT`/log paths mounted by Compose. It needs no Qt.
   Containers run only for jobs and are removed afterward. Image preparation is
   separate, never executed inside a web request.

## Build, validate, publish and roll back

Administrators use `/dashboard/releases/` (also linked from the account menu).
Access requires active staff status and `releases.change_applicationrelease`;
superusers qualify. Normal users cannot queue builds or read logs. All mutations
are POST requests with CSRF checks. Django admin exposes read-only records; use
the release dashboard for state changes so validation cannot be bypassed.

Create a release with a version such as `1.2.0` or `1.3.0-beta.1`, notes and channel.
Queue Windows, Linux or both. Both means two sequential jobs. The current source
commit, start/end times, duration, error and log location are recorded. The log
viewer shows the last 128 KiB; the complete log persists in `BUILD_LOG_ROOT/ID.log`.
Refresh to monitor it. CPU/RAM limits apply to runtime builds; allow extra headroom
for operator image preparation, or prepare images during a maintenance window.

```sh
./scripts/build-all.sh 1.2.0
./scripts/build-windows.sh 1.2.0 --rebuild
./scripts/build-linux.sh 1.3.0-beta.1 --channel beta --packaging onedir
./scripts/cancel-build.sh 1.2.0 --platform windows
```

Duplicate active/successful platform builds are rejected. `--rebuild` retries only
failed/cancelled jobs; a successful artifact is immutable. Use a new version for
changed code. Cancel signals the worker to remove the container; queued builds
cancel immediately. Timeouts fail the job. On worker restart, any interrupted job
is marked failed and its named container is removed before processing new work.

Files are imported into `RELEASE_ROOT/vVERSION/` only after validating ELF/PE x64
headers (and ZIP integrity in directory mode). Store draft artifacts privately.
Copy them over your administrative SSH connection to native test machines; they
are not downloadable through public HTTP before publication. Record the target OS,
Office/WPS version, workflow outcomes and tester details in each artifact's native
acceptance notes. Windows-through-Wine build success is not native acceptance.

```sh
./scripts/release-command.sh validate 1.2.0 --platform windows --notes 'Windows 11 x64: launch, login, clone, branch, push/pull, Word and WPS saves, monitor and restart tested by ...'
./scripts/release-command.sh validate 1.2.0 --platform linux --notes 'Ubuntu 24.04 x86-64: graphical launch, keyring, local workflows and WPS saves tested by ...'
./scripts/publish-release.sh 1.2.0
./scripts/rollback-release.sh 1.1.0
```

Publishing requires all requested platforms to succeed, native acceptance notes,
unchanged file sizes/checksums and the signing key. `checksums.sha256` and
`release.json` are atomically replaced before the database transaction makes the
release available. Public availability and latest selection are database-backed;
there is intentionally no public `latest/` symlink that could expose drafts or
bypass authorization. Previous published versions remain downloadable. Rollback
rechecks integrity and makes an earlier version latest within its channel. It
does not force installed clients to downgrade or modify their local data.

Unpublish prevents subsequent requests; an already authorized in-flight download
cannot be revoked. Deletion requires an unpublished release with no active jobs.
Retention protects all published releases, latest releases, active jobs and the
newest `RELEASE_RETENTION` records. Unpublish obsolete versions deliberately first.
Cleanup deletes eligible version directories, job logs and associated metadata;
administrative deletion activity survives without a release foreign key.

```sh
./scripts/release-command.sh unpublish 1.0.0
./scripts/cleanup-releases.sh
./scripts/cleanup-releases.sh --apply
```

Run cleanup from your host scheduler if desired. No cron jobs are installed
automatically. Docker image/dependency caches are outside release retention;
inspect and prune obsolete image tags during maintenance, never during builds.
Back up PostgreSQL, repository storage, release storage, media, signing keys and
configuration together. Do not use `docker compose down -v` on production.

## Downloads and update security

`/download/` and `/releases/` show published releases. Existing Windows/Linux routes
select the latest stable release. `/download/PLATFORM/VERSION/` selects a particular
published version. Django checks publication and file availability, then sends an
internal `X-Accel-Redirect`; Nginx serves bytes with range requests and no directory
listing. The internal storage route is inaccessible directly. No source, logs or
environment files are mounted in that location. Download rate is 8 MiB/s and four
connections per IP by default; adjust `docker/nginx.conf` for your users.

Download counters measure authorized GET requests, not proven completed installs;
retries/ranges can count more than once. HEAD does not count. Nginx access logs
record status, bytes and ranges for transfer diagnostics. The Django DownloadLog
does not claim it knows when a client finishes receiving a file.

`/api/releases/latest/?platform=windows&architecture=x64` returns the current
stable signed manifest (optional `channel=beta` or `alpha`). No release returns
404. The signed fields include version, platform, architecture, relative download
URL, filename, size, SHA-256, notes, packaging and creation time. JSON is encoded
with sorted keys and compact separators; an Ed25519 signature is appended as
base64 `signature`. The embedded public key must match the server private key.

Help → Check for updates uses the HTTPS server configured in desktop Settings.
Users see notes and choose download or postpone. There are no startup network
requirements; local history works when the server is offline. The updater refuses
HTTP, redirects, invalid signatures, wrong architectures, unsafe names, older
versions, wrong sizes and checksum mismatches. Verified files are staged under
the existing data folder's `updates/VERSION/`; partial downloads are deleted.

Installation is deliberately user-driven after closing the application: Windows
users move the new EXE into an application folder; Linux users move the new binary
and ensure executable permission. Directory archives must be fully extracted into
a new folder. The app never overwrites its running executable, runs an untrusted
installer or migrates/deletes user working copies, preferences or credentials as
part of download. Existing local DB migrations still run on next normal startup.
`mandatory_update` is informational; offline work is not forcibly blocked.

Manifest signatures are enabled by default. Optional Windows Authenticode signing
is supported by `RELEASE_WINDOWS_SIGNER`, an absolute operator-owned executable on
the host accepting exactly one artifact path. It must sign and verify in place
and exit nonzero on failure. Configure that variable in the worker environment,
never with user input; store signing credentials outside images. Signing currently
requires onefile mode. Checksums are calculated after signing. Without a certificate,
Windows may display an unknown-publisher warning even with a signed update manifest.

## Tests and acceptance checklist

Local automated checks:

```sh
python -m pip install -r docker/requirements.backend.txt -r doc_ver/requirements.txt
cd doc_ver
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python -m unittest tests.test_linux
python -m unittest tests.test_workflow tests.test_office_branches
python -m unittest tests.test_desktop
```

The desktop suite bootstraps separate local settings and should run in a separate
process from web and workflow tests (the latter leave history rows pointing to
temporary folders). Linux GUI smoke tests can use a graphical session or
`QT_QPA_PLATFORM=offscreen` for widget checks; offscreen does not validate real
editor integration or a native user's desktop session.

On the Ubuntu server and real client machines, record these results before release:

1. `docker compose config`, all three Dockerfile builds, `nginx -t`, migrations
   against PostgreSQL, account creation and real HTTPS backend connectivity.
2. Queue Windows/Linux/both, inspect resource limits, full logs, a forced missing
   dependency failure, explicit retry, timeout, cancel and worker restart recovery.
3. Launch the actual Wine-produced EXE on Windows 10 and Windows 11. Launch the
   Linux artifact on Ubuntu 24.04 in a normal graphical session. Test both packaging
   modes when distributing both. A synthetic PE/ELF header test is not a launch test.
4. Login, local repository creation, clone, push, pull, fetch, branching, merge,
   uncommitted edits, rename/atomic saves, watchdog monitoring and offline operation.
   Test Word/Excel/PowerPoint and WPS on Windows; supported WPS/editor saves on Linux.
5. Native update notification, postpone, release notes, verified download, corrupt
   download rejection, installation after close, and preserved repositories,
   credentials, preferences and uncommitted changes after relaunch.
6. Draft and withdrawn downloads return 404; non-admin actions are refused; missing
   CSRF tokens are refused. Direct `/_releases/...` requests return 404. Traversal
   and unexpected platforms/architectures must not serve files.
7. Use `curl -I` and `curl -H 'Range: bytes=0-1023'` against a published artifact;
   confirm the latter returns 206/Content-Range and 1024 bytes. Compare full SHA-256.
8. Restart/recreate application containers and verify releases/repositories remain;
   publish and roll back without restarting the backend. Confirm old URLs still
   work and latest metadata changes atomically. Test backup restoration separately.

## Troubleshooting

- Missing image: run `prepare-builders.sh` from the exact reviewed commit, compare
  the job commit with the local Docker tag, then explicitly retry. Do not retag
  unrelated images to make a job run.
- Permission denied on output or signing: host service account and backend must
  share UID/GID 10001; directories must be writable by that account. Nginx only
  needs read/traverse permission on final artifacts. Never fix this with world-
  writable secrets or a socket mounted in the backend.
- Wine/pip failure: inspect the image-build output and per-job log. Confirm full
  AMD64 Windows Python, installer checksum, xvfb and available memory. The image
  installs dependencies using Windows Python, not Linux pip. Qt/Wine combinations
  still require validation on the actual server.
- Linux launch failure: check glibc version and graphical libraries. On Ubuntu,
  install `libgl1 libegl1 libopengl0 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0
  libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-randr0
  libxcb-render-util0 libdbus-1-3 libnss3 libasound2t64`. Start the desktop user's
  Secret Service provider for saved online login. Do not run the GUI as root.
- Empty download through Django development server: downloads require Nginx's
  internal redirect handling. There is intentionally no large-file Python fallback.
- Signature error: compare the embedded public key with the private key used at
  publication. Do not disable verification to bypass a mismatch; distribute a
  correctly configured, independently verified client.
- A failed publish may leave private manifest files on disk, but DB state remains
  unpublished. Resolve the error and retry. Interrupted imports may leave private
  partial files inside that version directory; explicit retry replaces them and
  deletion of the unpublished release removes the directory.
- Disk pressure: preview retention, unpublish versions you no longer need, apply
  cleanup and inspect Docker caches. Published releases are never pruned silently.
- Source rollback and release rollback differ: release rollback changes download
  selection. Backend rollback requires a compatible database and a tested backup;
  never reverse destructive schema migrations blindly.
