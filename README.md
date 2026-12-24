# Doc-Ver document version control

See [desktop changes, build instructions and limitations](docs/desktop-improvements.md)
for the Doc-Ver rebranding, granular comparison, first-run setup and Windows wizard.

The existing Doc-Ver application remains in `doc_ver/`. Its desktop entry
point is `launch.py`, with PySide6 UI, a local Django/SQLite store, watchdog file
monitoring, Office document parsers, and existing remote authentication/sync.
The web project retains its accounts, repositories, dashboard and public website.

This implementation uses release records in the existing host database, a sequential trusted
Ubuntu host worker, one Docker image with Wine/Windows and native Linux Python,
persistent artifacts, administrator publication controls, Nginx downloads and
Ed25519-verified desktop updates. No external build, release or storage service is
used. Initial image preparation downloads base images, Python and packages from
their upstream registries; runtime builds have networking disabled.

Docker is exclusive to desktop builds. Django, Gunicorn and Nginx run on the host;
web and worker share SQLite at `/opt/docver/data/database/db.sqlite3` using WAL.
Each job records a full source commit and an
immutable builder image; the base URL from `.env` is embedded during packaging.
The environment template uses `https://doc-ver.roosso.website`.
Builder tags are `docver-builder:<full_source_commit>` and containers select `BUILD_PLATFORM=windows|linux`.

For a fresh Ubuntu 24.04 host, follow [production deployment](docs/ubuntu-production.md).

For private per-user Hugging Face Bucket document storage, migration and recovery,
follow [Hugging Face storage setup](docs/huggingface-storage.md).

See [Ubuntu deployment and operations](docs/self-hosted-releases.md) for setup,
signing, builds, acceptance testing, rollback, retention and troubleshooting.
See [existing application documentation](doc_ver/README.md) for document workflows.
See [validation results and remaining acceptance checks](docs/validation.md) for
what was actually exercised in this workspace.

Quick operator commands after deployment:

```sh
./scripts/build-all.sh 1.2.0
./scripts/build-windows.sh 1.2.0 --rebuild
./scripts/cancel-build.sh 1.2.0 --platform windows
# Record native test results in Dashboard → Desktop releases before publishing.
./scripts/publish-release.sh 1.2.0
./scripts/rollback-release.sh 1.1.0
./scripts/cleanup-releases.sh           # preview
./scripts/cleanup-releases.sh --apply   # delete eligible unpublished releases
```

The code and automated tests do not substitute for Wine builds on Ubuntu or
native acceptance on Windows 10/11 and Ubuntu 24.04. Release publication explicitly
requires an administrator to record native test results for each artifact.
