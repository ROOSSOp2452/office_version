# SQLite deployment validation — 2026-12-13

The production target remains `https://doc-ver.roosso.website`, with Gunicorn on
`127.0.0.1:8013`. Both services now use `/opt/docver/data/database/db.sqlite3`.
The existing database is adopted in place, not copied, replaced or recreated.
No migration files changed. No commit, push or production deployment was performed.

## Results

| Check | Result |
| --- | --- |
| Django system checks | Passed, no issues |
| Migration drift (`makemigrations --check --dry-run`) | Passed, no changes |
| Complete backend suite | 93 passed |
| Complete desktop suite | 65 passed |
| Linux SQLite deployment integration suite | 6 passed |
| Fresh database and all committed migrations | Passed in disposable Linux storage |
| Repeated provisioning | Environment contents, Django secret and signing keys unchanged |
| Existing database preservation | Original inode and sentinel row preserved |
| Existing environment update | Non-database secrets retained; PostgreSQL assignments removed |
| Missing/mismatched signing keys | Rejected without replacement |
| Both service accounts | Read/write access and cross-account sidecar creation passed |
| Concurrent writes | 40 increments through independent Django processes, no lost updates |
| Busy timeout and WAL readers | 30,000 ms timeout verified; reads succeeded while write lock held |
| WAL/SHM and rollback journals | Shared group and write permissions verified |
| Shell scripts | All `scripts/*.sh` and `docker/*.sh` passed `sh -n` |
| Both systemd definitions | `systemd-analyze verify` passed in a disposable root with executable/Docker stubs |
| Diff whitespace | Passed with `core.whitespace=cr-at-eol`, preserving existing CRLF files |

Backend/desktop tests ran in the Windows development virtualenv. Linux integration
checks ran in local Ubuntu WSL using actual `docver-web` and `docver-build`
identities, temporary databases and the Linux virtualenv. The integration test
does not touch `/opt/docver` or production data. The test fixture explicitly
provisions a 0660 database before testing sidecar inheritance: SQLite's default
new-file permissions plus umask alone do not grant group write access.

Commands used:

```sh
python scripts/test-all.py
# On Linux, as root, with backend dependencies available:
sudo /path/to/test-venv/bin/python scripts/test-sqlite-deployment.py
git -c core.whitespace=cr-at-eol diff --check
```

These checks do not claim an actual apt/Docker/Nginx bootstrap on a fresh VM,
systemd service startup under its complete sandbox, new native installer builds,
or production HTTP acceptance. The immutable-image, packaging, signing,
publication and download tests passed in the existing backend/desktop suites;
the builder implementation and Nginx configurations were not changed.
Run the [exact existing-host deployment and acceptance commands](ubuntu-production.md#deploy-to-the-existing-sqlite-host)
on Ubuntu after reviewing and transferring the source changes.

## Complete changed-file inventory

| File | Change |
| --- | --- |
| `.env.example` | Shared SQLite path; remove PostgreSQL credentials |
| `README.md` | Document host SQLite architecture |
| `deploy/docver-gunicorn.service` | Remove PostgreSQL ordering; shared DB group/path/mask |
| `doc_ver/doc_ver/settings.py` | Enable WAL; retain 30-second timeout/IMMEDIATE transactions; remove PostgreSQL override |
| `doc_ver/releases/worker.py` | Update locking comment only; sequential processing unchanged |
| `docker/docver-build-worker.service` | Shared DB group/path/mask; retain worker-only Docker |
| `docker/requirements.backend.txt` | Remove psycopg dependency |
| `docs/self-hosted-releases.md` | Update database/account guidance |
| `docs/ubuntu-production.md` | SQLite setup, backups, permissions and exact rollout commands |
| `docs/sqlite-deployment-validation.md` | This inventory, evidence and limitations |
| `scripts/host-manage.sh` | Shared SQLite-compatible umask |
| `scripts/provision-host.py` | Preserve existing DB/secrets/keys, configure WAL and permissions, update DB environment settings |
| `scripts/release-command.sh` | Shared SQLite-compatible umask |
| `scripts/setup-ubuntu.sh` | Remove PostgreSQL packages/startup; create DB group; stop Doc-Ver consumers for provisioning |
| `scripts/test-sqlite-deployment.py` | Disposable Linux provisioning/concurrency/permission/shell/systemd tests |

The older production validation notes describe the previous deployment work;
this report supersedes their PostgreSQL-specific deployment guidance.
