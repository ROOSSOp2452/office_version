# Host-managed website, Docker-only desktop builds

For a completely fresh Ubuntu 24.04 server, use [the production setup guide](ubuntu-production.md).
The upgrade notes below apply to an existing deployment. Publication/deletion now run as queued worker operations.


Django, Gunicorn and Nginx remain host services; web and worker share host SQLite.
Use the SQLite rollout commands in [the production guide](ubuntu-production.md#deploy-to-the-existing-sqlite-host).
Nothing in
this deployment starts or migrates them into containers. Docker is used only to
prepare a desktop build environment and run desktop packaging jobs. Do not run
old Compose commands or remove existing Docker volumes as part of this upgrade.

## Architecture and supported targets

One `docker/Dockerfile` contains isolated `/opt/linux` Python and Windows Python
under Wine, PyInstaller, Qt and Inno Setup. Build with Docker Engine on an x86-64
Ubuntu host. `BUILD_PLATFORM=windows|linux` selects the runtime. Image preparation tags `docver-builder:<full_source_commit>` and reuses an identical toolchain for source-only changes; the worker exports an allowlist from a full Git
commit into a temporary read-only mount. No working tree, server settings, `.env`,
database, repository data or private signing key is mounted in the builder.

Every job stores its full source commit, immutable image ID/digest and public base
URL. The image contains a complete pinned Python dependency list installed with
`--no-deps`; `pip check` rejects an incomplete list. A digest-pinned Ubuntu base,
fixed APT snapshot and SHA-256-verified Python/Inno installers fix the other build
inputs. The image verifies the source dependency file matches its own before
packaging. Preserve the built image (`docker image save`) and its ID for rebuilds.
These are reproducible inputs, not a promise of byte-identical PyInstaller/Inno
output (timestamps and signing can differ).

Windows downloads are always `Doc-Ver-Setup.exe`, with a per-user graphical wizard,
shortcuts, protocol registration and uninstall. `--packaging onedir` embeds an
uncompressed directory payload before installer compression; `onefile` embeds a
PyInstaller executable. Both include Python, Qt plugins and desktop dependencies.
Existing user history and repositories are not installation-owned files.

Linux downloads are always `DocVer-linux-x64.zip`, containing a native executable
and its dependency directory. Extract the entire archive and retain that layout.
The support baseline is **Ubuntu 24.04 x86-64 desktop** (glibc 2.39); other Linux
distributions are not certified by this change. Qt needs the host graphics stack,
X11/Wayland and, for stored credentials, a Secret Service provider. See
[Qt supported platforms](https://doc.qt.io/qtforpython-6/overviews/qtdoc-supported-platforms.html)
and [PyInstaller platform notes](https://pyinstaller.org/en/stable/usage.html#gnu-linux).
Native acceptance is required; bundling does not remove the glibc compatibility floor.

## Upgrade without moving production data

1. Back up the existing database and release/repository storage with the current
   production backup procedure. Preserve all existing service configuration.
2. Deploy the reviewed source including **all** migrations. Previous ignore rules
   hid `user` migrations 0003–0011, `website/0001` and `releases/0001`; they are now
   included. Never regenerate them on production.
3. Stop only the old build worker and cancel queued legacy jobs before upgrading.
   Historical BuildJob rows remain intact; old queued jobs lack the new immutable
   inputs and fail closed. Retry them after configuration.
4. In the existing server virtualenv, run `python manage.py migrate --plan`, review
   the plan, then `python manage.py migrate --noinput`. Folio's two 0006 migrations
   now add only missing author columns and merge at 0007. Either historical branch
   can be upgraded without dropping author data. The new release migration adds
   `builder_image` and `server_url`; it does not remove release records. Do not fake
   migrations indiscriminately. Confirm your actual database history before deployment.
5. Keep existing release files and relative paths. If releases currently live
   elsewhere, **copy** them into `/opt/docver/data/releases/`, verify recorded
   sizes/checksums, then switch `RELEASE_ROOT` in both host services and the Nginx
   alias. Do not delete the old copy during rollout.
6. `DATA` in server settings is the explicit `DOCVER_INTERNAL_STORAGE` path.
   Desktop settings still use the user's existing Doc-Ver/FolioHistory profile.
   Repository initialization rejects the internal store, its descendants and its
   ancestors. This fixes shared service use under server settings without disabling
   the storage boundary or changing repository history.

## Accounts, storage and secrets

Use a dedicated trusted worker account. The public web account must **not** belong
to the `docker` group, read the Docker socket or write the source checkout, worker
environment, signer executable or image preparation scripts. Docker group access
is host-administrator equivalent. Do not expose the daemon TCP API or mount its
socket into any build. A rootless daemon is possible, but requires separately
validated UID mapping/cgroup resource controls; the supplied unit uses the host
Docker service. See [Docker rootless documentation](https://docs.docker.com/engine/security/rootless/).

The production setup script provisions these accounts and permissions idempotently.
For reference, the storage layout includes:

```sh
sudo groupadd --system docver-releases
sudo useradd --system --create-home --user-group --groups docver-releases docver-build
sudo usermod -aG docker docver-build
sudo install -d -o docver-build -g docver-releases -m 0750 /opt/docver/data/work /opt/docver/data/cache
sudo groupadd --system docver-logs
sudo groupadd --system docver-db
sudo install -d -o docver-build -g docver-releases -m 2750 /opt/docver/data/releases
sudo install -d -o docver-build -g docver-logs -m 2750 /opt/docver/data/logs
sudo install -d -o root -g root -m 0755 /opt/docver/config
sudo usermod -aG docver-releases,docver-logs YOUR_EXISTING_WEB_USER
sudo usermod -aG docver-db docver-build
sudo usermod -aG docver-db YOUR_EXISTING_WEB_USER
sudo install -d -o root -g docver-db -m 2770 /opt/docver/data/database
sudo usermod -aG docver-releases www-data
python3 -m venv /opt/docver/worker-venv
/opt/docver/worker-venv/bin/pip install -r /opt/docver/source/docker/requirements.backend.txt
```

Both environments must set `DOCVER_SQLITE_PATH=D:/git/office_version/doc_ver/db.sqlite3`.
The production setup preserves the existing database, sets 0660 permissions,
enables WAL and grants `docver-db` shared directory access in both units.
Use the supplied units and provisioning script for the complete configuration.
The worker needs read-only access to the trusted
Git repository including `.git`; use a root-owned checkout readable by the worker.
The worker unit supplies a process-local Git safe.directory setting for the
root-owned trusted checkout; no shared Git configuration is changed.
The worker cannot fetch commits: operators must deploy them first.

Merge release variables from `.env.example` into the existing host environment;
never replace existing secrets with the examples. Store the worker's copy
at `/opt/docver/config/worker.env` (root:docver-build, mode 0640, separate from
the docver-releases group used by download readers). The web
service needs its existing database settings plus release settings, but no Docker
access or private signing key. Keep DOCVER_RELEASE_WRITER=0 in the web service; only the worker unit enables writes. Shell wrappers load `.env` or `DOCVER_ENV_FILE`; this is an administrator-owned
file of shell assignments, also compatible with systemd EnvironmentFile. Quote
spaces and special characters. The application does not implicitly load `.env`.

`DOCVER_SERVER_URL` is required when queuing builds. The supplied production
value is `https://doc-ver.roosso.website`; configure your own HTTPS origin for other deployments.
The value is captured on the job and baked into `folio/build_config.py` in temporary
source. Only HTTP loopback is allowed; remote origins require HTTPS. Changing `.env`
later does not alter an existing executable. Users may still configure their own
server. Signed update fetching continues to require HTTPS.

## Prepare the unified image

Install Docker Engine on the Ubuntu build host using your existing operations
procedure. A Podman `docker` compatibility shim is not a validated substitute.
Set these operator-verified values in `.env`:

```dotenv
UBUNTU_IMAGE=ubuntu:24.04@sha256:REPLACE_WITH_VERIFIED_64_HEX_DIGEST
APT_SNAPSHOT=REPLACE_WITH_FIXED_UBUNTU_SNAPSHOT_TIMESTAMP
PYTHON_WINDOWS_VERSION=3.13.5
PYTHON_WINDOWS_SHA256=REPLACE_WITH_VERIFIED_INSTALLER_SHA256
INNO_VERSION=6.7.4
INNO_SHA256=a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c
```

Do not copy placeholder hashes into production. Obtain and verify the exact
official installer bytes and Ubuntu image digest before preparation. Snapshot
timestamps use Ubuntu's `YYYYMMDDTHHMMSSZ` format. Record these values with the image.

```sh
cd /opt/docver/source
sh scripts/prepare-builders.sh
# Copy the printed BUILD_IMAGE=sha256:... to both host environments.
git rev-parse HEAD
# Copy this reviewed full commit to RELEASE_SOURCE_COMMIT in both environments.
docker image save "docver-builder:$RELEASE_SOURCE_COMMIT" -o /your/backup/docver-builder.tar
```

Dependency or toolchain changes require image preparation. Source-only changes
require only a new reviewed commit and configuration reload. Do not prune an image
referenced by pending jobs. The Docker build context is only the allowlisted files
in `docker/`, so ordinary application changes do not invalidate dependency layers.
Commit the reviewed changes, including newly unignored migrations and your public
update key, before selecting `RELEASE_SOURCE_COMMIT`. Uncommitted source changes
are deliberately not included by the worker.

## Worker and downloads

```sh
sudo install -m 0644 docker/docver-build-worker.service /etc/systemd/system/docver-build-worker.service
sudo systemctl daemon-reload
sudo systemctl enable --now docver-build-worker
sudo systemctl status docver-build-worker
journalctl -u docver-build-worker -f
```

Reload/restart the existing Gunicorn service through its existing deployment
procedure to pick up release configuration. Do not change its process model,
database, routes or static configuration. Include `docker/nginx-releases.conf`
inside its **existing** Nginx `server` block, then run `sudo nginx -t` and
`sudo systemctl reload nginx`. The internal alias must match `RELEASE_ROOT`.
Django continues to authorize publication/download eligibility and emits
`X-Accel-Redirect`; direct `/_releases/...` requests must be denied by Nginx.
Downloads retain the application's existing public-published-release policy.
No Google Drive or external artifact storage is involved.

The worker locks one host work directory and executes jobs sequentially. CPU,
memory (BUILD_MEMORY, with the total RAM+swap ceiling set separately by BUILD_MEMORY_SWAP), PIDs and build timeout are constrained. It checks
free staging and release space, uses a non-root UID in containers, disables build
networking and drops capabilities. Source, output and per-platform PyInstaller
cache mounts are distinct. Temporary containers and job directories are removed;
cached dependencies and published release directories are retained. Restart
recovery removes abandoned containers and marks interrupted jobs for explicit
retry. Use one worker host and one work root for a queue.

## Build, validate and publish future releases

Run with the host operator's environment/venv, never inside a website container:

```sh
cd /opt/docver/source
sh scripts/build-all.sh 1.3.0 --packaging onedir
# Or select just one target:
sh scripts/build-windows.sh 1.3.0 --packaging onedir
sh scripts/build-linux.sh 1.3.0
# Failed/cancelled retry or explicit replacement of a draft artifact:
sh scripts/build-windows.sh 1.3.0 --rebuild --packaging onedir
sh scripts/cancel-build.sh 1.3.0 --platform windows
```

Select only the command appropriate to your request; do not queue duplicates.
The release dashboard (`/dashboard/releases/`) and Django admin links expose the
same controls, statuses and logs to active staff with release-change permission.
The management command is an OS-trusted operator interface. Jobs store logs under
`BUILD_LOG_ROOT/<job-id>.log`; logs never include the entire host environment.

Artifacts are imported to `/opt/docver/data/releases/v1.3.0/`. PE/ELF architecture,
archive paths and integrity are checked before import; SHA-256 is computed after
optional signing. Draft rebuilds keep the old artifact until validation succeeds,
archive old bytes under `history/<sha256>/` and clear acceptance approval. Published
and withdrawn versions cannot be rebuilt; use a new version. A new queued job uses
the currently configured immutable inputs; set them to the original values for an
identical-input retry.

On a disposable **actual Windows** account, copy the newly built installer into
this checkout and run:

```powershell
powershell -File scripts/check-windows-installer.ps1 -Installer build_work/Doc-Ver-Setup.exe
```

This exercises silent install, packaged startup, upgrade, uninstall and history
preservation. Separately inspect the graphical wizard and test document editing,
commits, branches, merge, selective changes, restore, Excel comparison and two-client
push/pull. Do not attest tests that were not performed.

On Ubuntu 24.04 desktop, extract the complete Linux ZIP, then:

```sh
unzip /opt/docver/data/releases/v1.3.0/DocVer-linux-x64.zip -d /tmp/docver-acceptance
chmod +x /tmp/docver-acceptance/DocVer-linux-x64/DocVer-linux-x64
cd /opt/docver/source/doc_ver
python3 -m tests.linux_packaged_check /tmp/docver-acceptance/DocVer-linux-x64/DocVer-linux-x64
# Also launch normally in a desktop session and exercise the document workflows.
```

After both native checks actually pass:

```sh
cd /opt/docver/source
sh scripts/release-command.sh validate 1.3.0 --platform windows --notes 'Actual OS/version and install/workflow results'
sh scripts/release-command.sh validate 1.3.0 --platform linux --notes 'Actual distro/session and startup/workflow results'
sh scripts/publish-release.sh 1.3.0
```

Stable publication requires native acceptance and verifies every checksum. Worker publication
writes `checksums.sha256` and `release.json`, then enables database-authorized downloads.
Verify `/`, login, repository listing and `/download/` on the real host, published
download SHA-256, byte-range downloads, and denial of a direct internal URL. No
production host was modified merely by applying this source change.

## Signing, rollback and cleanup

For signed manifests, generate an Ed25519 private key outside the checkout,
configure `RELEASE_SIGNING_KEY`, and commit **only its public key** to
`desktop/update-public-key.pem` before selecting a source commit. The current empty
placeholder does not enable signed desktop updates. Keep `RELEASE_REQUIRE_SIGNATURE=1`
for production; use `0` only for explicit unsigned local testing.

`RELEASE_WINDOWS_SIGNER` optionally names a root-owned executable taking one output
installer path. Implement it with your signing service or `osslsigncode`; it must
sign and verify Authenticode, replace the path atomically and return nonzero on any
failure. It runs on the host after packaging and before checksumming, with a
120-second timeout. No signing key reaches Wine or the distributed application.
This signs the outer installer; inner executable signing is not implemented.

```sh
sh scripts/rollback-release.sh 1.2.0
sh scripts/release-command.sh unpublish 1.3.0
sh scripts/cleanup-releases.sh            # preview only
sh scripts/cleanup-releases.sh --apply    # explicit deletion of eligible unpublished releases
```

Normal build cleanup never removes releases. Retention excludes published and
active releases; the explicit cleanup command can remove old withdrawn/draft data.
Do not run volume deletion, blanket Docker prune or recursive storage deletion
during deployment. Preserve old artifacts and database backups through rollback.

## Automated verification

```sh
python scripts/test-all.py
```

This runs Django checks, migration drift, the complete web suite (file-backed SQLite,
including concurrency) and desktop tests in a separate process with temporary stores.
It does not substitute for Docker output or native acceptance. See
[validation evidence](validation.md) for actual results and outstanding checks.
