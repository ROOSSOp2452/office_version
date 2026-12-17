# Unified WineHQ 11 builder

One image builds Windows and Linux in separate sequential containers. Django,
Gunicorn, Nginx and SQLite remain native Ubuntu services. Signing, storage,
publication, the production URL and the public Ed25519 key remain unchanged.

## Inputs and validation gates

Retain the existing operator-verified Ubuntu 24.04 image digest and APT snapshot.
Neither has a concrete default in the repository. Provide the Python 3.13.5 AMD64
full-installer SHA256 and verified Inno Setup 6.7.4 installer SHA256. The existing
Inno hash in `.env.example` is retained. Authenticate hashes against upstream
release information before use; never bypass a mismatch.

WineHQ packages are pinned to 11.0.0.0~noble-1. Its dedicated signed-by keyring is
checked against SHA256 d965d646defe94b3dfba6d5b4406900ac6c81065428bf9d9303ad7a72ee8d1b8
and fingerprint D43F640145369C51D786DDEA76F1A20FF987672F. The fingerprint is independently
corroborated in the [WineHQ mailing-list archive](https://list.winehq.org/hyperkitty/list/wine-bugs%40list.winehq.org/2025/7/?count=200&page=14).
This historical corroboration does not attest current key validity: APT must
validate current signed repository metadata. Rotation or expiry fails closed.

ICU 74.2 source is checked against SHA256
68db082212a96d6f53e35d60f47d38b962e9f9d207a74cfac78029ae8ff5e08c.
Native and cross compilation use make -j1. The selected snapshot must provide
MinGW GCC 13.2.0 and Ubuntu Python 3.12.3. The MinGW Win32-thread variant avoids
an additional winpthread runtime. Compilers and ICU sources stay in a discarded
stage. Only the six specified runtime DLLs enter the final prefix.

The complete dependency lock is unchanged: PySide6 6.12.0, PyInstaller 6.22.3,
and all other pins install with binary wheels, --no-deps and pip check on both
platforms. Missing wheels or incompatible metadata fail without downgrades.
Qt must import exactly 20 ICU symbols, all verified against compiled exports
before forwarding-library generation. Full ICU data must report 232 converters.

Image preparation checks Python, pip, PyInstaller, Qt and document-library
imports; builds and runs a native Linux packaging smoke test; packages a Windows
Qt smoke executable; verifies qwindows.dll; and compiles an Inno smoke installer.
The Windows checks use a copied prefix under an unprivileged UID. No QApplication
is created under Wine: the reported Wine 11 mscms.dll.WcsCreateIccProfile failure
makes GUI behavior a mandatory native acceptance check instead.

The spec filters all six compatibility DLLs, and the driver checks the finished
onedir tree or onefile archive before Inno compilation. Installer exclusions add
another onedir safeguard. These DLLs are build-environment dependencies only.

All context files come from the selected Git commit and enter its toolchain
fingerprint. Preparation retains docver-builder:<full_commit> and immutable
sha256 image-ID selection. Changing inputs under an existing tag fails. Commit
reviewed source before image preparation.

## Deploy to the existing Ubuntu host

Use Ubuntu 24.04 AMD64 with Docker Engine. Transfer the reviewed commit through
your normal process first. Wait for active jobs/publications to finish and avoid
queuing work during deployment. Set DEPLOY_COMMIT to the full reviewed commit.
These commands affect only Doc-Ver services and preserve the existing database.
For a new host, first follow [Ubuntu provisioning](ubuntu-production.md).

```sh
set -eu
cd /opt/docver/source
export DEPLOY_COMMIT=REPLACE_WITH_REVIEWED_FULL_COMMIT
sudo git fetch origin
sudo git cat-file -e "$DEPLOY_COMMIT^{commit}"
sudo systemctl stop docver-gunicorn docver-build-worker
sudo install -d -o root -g root -m 0700 /opt/docver/backups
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
sudo git checkout --detach "$DEPLOY_COMMIT"
sudo /opt/docver/worker-venv/bin/pip check
sudo sh scripts/host-manage.sh migrate --plan
sudo sh scripts/host-manage.sh migrate --noinput
sudo sh scripts/host-manage.sh migrate --check
sudo sh scripts/host-manage.sh check --deploy
sudo systemctl start docver-gunicorn docver-build-worker
curl --fail --head https://doc-ver.roosso.website/
```

No new migrations are introduced. Preserve the existing signer and public key.
Do not regenerate secrets or modify the portfolio/Nginx configuration.

## Prepare and select the unified image

Use `sudoedit /opt/docver/config/builder.env` to create a root-owned shell input
file containing the existing verified values (replace the placeholders):

```sh
UBUNTU_IMAGE=ubuntu:24.04@sha256:REPLACE_WITH_VERIFIED_DIGEST
APT_SNAPSHOT=REPLACE_WITH_VERIFIED_SNAPSHOT
PYTHON_WINDOWS_VERSION=3.13.5
PYTHON_WINDOWS_SHA256=REPLACE_WITH_VERIFIED_HASH
INNO_VERSION=6.7.4
INNO_SHA256=a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c
```

Do not put RELEASE_SOURCE_COMMIT in that file; it is supplied below. Prepare with
no release jobs running on the small production host. Save the build output.
Make -j1 limits ICU concurrency but does not guarantee that 21 GB free space is
enough for every Docker cache state. Inspect disk and swap before starting.
Do not blanket-prune Docker or remove images referenced by queued jobs.

```sh
cd /opt/docver/source
COMMIT=$(git rev-parse HEAD)
df -h / /var/lib/docker
free -h
sudo docker system df
sudo env RELEASE_SOURCE_COMMIT="$COMMIT" DOCVER_ENV_FILE=/opt/docver/config/builder.env sh scripts/prepare-builders.sh
IMAGE=$(sudo docker image inspect --format '{{.Id}}' "docver-builder:$COMMIT")
sudo /opt/docver/worker-venv/bin/python scripts/select-build.py "$COMMIT" "$IMAGE"
sudo systemctl is-active docver-gunicorn docver-build-worker
```

## Generate artifacts without publication

Choose a new version. The existing worker executes both queued jobs sequentially
with BUILD_PLATFORM=windows and BUILD_PLATFORM=linux. Limits remain 0.75 CPU,
1 GiB RAM, 4 GiB total RAM+swap, 14,400 seconds and 12 GiB minimum free disk.

```sh
cd /opt/docver/source
VERSION=1.3.0
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-all.sh "$VERSION" --packaging onedir
sudo journalctl -u docver-build-worker -f
# After both jobs succeed, Ctrl-C exits only the journal viewer:
sudo ls -lh "/opt/docver/data/releases/v$VERSION/Doc-Ver-Setup.exe" "/opt/docver/data/releases/v$VERSION/DocVer-linux-x64.zip"
```

For a Windows single-file payload inside the same installer, use --packaging
onefile on another new version. Linux always contains an onedir bundle in its ZIP.
No publication is performed by these commands.

## Mandatory native acceptance

Transfer the exact artifacts through an authenticated operator channel and
compare SHA256 hashes at both ends. Use clean target machines without Python,
Wine or development tools. Record OS version, hash, test steps and outcomes.

On Windows 10/11 x64, use an isolated test account and a checkout with the
installer under build_work. Run:

```powershell
powershell -NoProfile -File scripts/check-windows-installer.ps1 -Installer build_work/Doc-Ver-Setup.exe
```

Then install interactively and launch the visible GUI. Test shortcuts, docver:
links, login to https://doc-ver.roosso.website, Word/Excel/PowerPoint opening and
previews, edits, commits, diffs, branches, sync and update signature verification.
Confirm startup without compatibility DLLs, upgrade from the previous release,
and uninstall preserving history. Repeat for each Windows payload mode shipped.

On native Ubuntu 24.04 x64 with a desktop session:

```sh
TEST_DIR=$(mktemp -d)
unzip DocVer-linux-x64.zip -d "$TEST_DIR"
chmod +x "$TEST_DIR/DocVer-linux-x64/DocVer-linux-x64"
python3 doc_ver/tests/linux_packaged_check.py "$TEST_DIR/DocVer-linux-x64/DocVer-linux-x64"
DOCVER_HOME="$TEST_DIR/gui-profile" "$TEST_DIR/DocVer-linux-x64/DocVer-linux-x64"
```

Perform the same document, login, sync and update workflows in the visible GUI;
check history across restarts. Only after actual testing record evidence:

```sh
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate "$VERSION" --platform windows --notes 'Actual OS, artifact SHA256, steps and results'
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate "$VERSION" --platform linux --notes 'Actual OS, artifact SHA256, steps and results'
```

The existing publication gate requires both acceptance records. Publication
remains a separate explicit operator action.

## Files and local verification

Changes cover Dockerfile/context, entrypoint, packaging driver, lock comments,
desktop spec/installer, preparation/source verification, worker export,
.env.example, regression tests and documentation. New Docker inputs are
build-icu.sh, icu-forwarder.py, bundle-policy.py, validate-toolchain.py and smoke.spec.

Run `python scripts/verify-clean-checkout.py` in the development environment with
desktop/test dependencies. It validates a separate candidate Git archive, real
worker export, fresh SQLite migrations, drift checks, Django checks, and complete
builder/web/desktop suites. Docker and native acceptance remain separate gates;
this workstation has no Docker executable. See unified-builder-validation.md
for the recorded local results and limitations.
