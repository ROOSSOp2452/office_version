# Desktop build architecture change record

Historical record: the December 13 audit found the claimed Git tracking below was incomplete.
See [the corrected deployment](ubuntu-production.md) and [current validation](production-fix-validation.md).

Implemented on 2026-12-12. The website remains host-managed; Docker is used only
for desktop packaging. One image provides isolated Linux and Wine/Windows Python.
Jobs pin source commit, image identity and the base URL from the host environment.
Windows produces a setup wizard; Linux produces a bundled ZIP. Existing releases,
published executables, accounts and repositories were not removed or migrated by
this workspace change.

## Schema and Git state

Apply `python manage.py migrate --plan`, review, then `python manage.py migrate --noinput`
using the existing server environment. Folio 0007 reconciles the two historical
0006 author migrations without dropping fields; release 0002 adds captured build
inputs. Previously ignored migration files are now included for fresh deployments.
The pre-existing staged `0006_commit_author.py` was preserved and amended in the
working tree. Git has no unmerged index entries. No reset, stash, commit or changes
to production data were performed.

## Verification and limitations

See [validation evidence](validation.md): 85 web/API tests and 51 desktop tests
passed (136 total), along with Django checks and migration drift checks.
Docker artifact generation, native acceptance
of the new installer/bundle, and live production checks remain unverified. Ubuntu
WSL provides Podman rather than Docker Engine. No native build bypass was used.
Verified base image/installer inputs, an immutable image ID, a committed source
snapshot and deployment signing configuration remain operator setup requirements.

The build-time base URL is configured by `DOCVER_SERVER_URL` in `.env`; the example
now uses the production HTTPS origin (the historical implementation used loopback HTTP). Other origins
require HTTPS. Server secrets are not forwarded to containers or bundled clients.

## Deployment and future releases

Follow [the complete deployment guide](self-hosted-releases.md), including dedicated
worker permissions, existing database settings and the internal Nginx download alias.
After its configuration and migration steps:

```sh
cd /opt/docver/source
sh scripts/prepare-builders.sh
# Set the printed BUILD_IMAGE and reviewed RELEASE_SOURCE_COMMIT in host environments.
sudo systemctl restart docver-build-worker
sh scripts/build-all.sh 1.3.0 --packaging onedir
# Perform actual native acceptance before recording results:
sh scripts/release-command.sh validate 1.3.0 --platform windows --notes 'Actual test results'
sh scripts/release-command.sh validate 1.3.0 --platform linux --notes 'Actual test results'
sh scripts/publish-release.sh 1.3.0
```

The old C# installer sources and their obsolete unit test were removed after
checking references; current Inno Setup lifecycle validation is provided by
`scripts/check-windows-installer.ps1`. Native Python builder entrypoints and their
build-command assertions were removed. Document workflow tests remain intact.

## File inventory

### Modified

- `.env.example`
- `.gitignore`
- `README.md`
- `doc_ver/README.md`
- `doc_ver/doc_ver/settings.py`
- `doc_ver/folio/configuration.py`
- `doc_ver/folio/migrations/0006_commit_author.py`
- `doc_ver/folio/migrations/0006_commit_author_email_commit_author_name.py`
- `doc_ver/releases/admin.py`
- `doc_ver/releases/models.py`
- `doc_ver/releases/services.py`
- `doc_ver/releases/tests.py`
- `doc_ver/releases/worker.py`
- `doc_ver/templates/releases/detail.html`
- `doc_ver/tests/linux_packaged_check.py`
- `doc_ver/tests/test_linux.py`
- `docker/build-desktop.py`
- `docker/docver-build-worker.service`
- `docker/requirements.desktop.txt`
- `docs/desktop-improvements.md`
- `docs/self-hosted-releases.md`
- `docs/validation.md`
- `scripts/prepare-builders.sh`
- `scripts/release-command.sh`

### Created

- `doc_ver/folio/build_config.py`
- `doc_ver/folio/migration_operations.py`
- `doc_ver/folio/migrations/0007_merge_author_history.py`
- `doc_ver/folio/tests.py`
- `doc_ver/releases/migrations/0002_build_inputs.py`
- `doc_ver/tests/test_migration_history.py`
- `docker/.dockerignore`
- `docker/Dockerfile`
- `docker/builder-entrypoint.sh`
- `docker/nginx-releases.conf`
- `docs/build-architecture-changes.md`
- `scripts/test-all.py`

### Removed

- `doc_ver/build_exe.py`
- `doc_ver/build_linux.py`
- `doc_ver/packaging_hooks/Setup.cs`
- `doc_ver/packaging_hooks/Uninstall.cs`
- `doc_ver/packaging_hooks/installer.py`
- `doc_ver/tests/test_installer.py`
- `docker-compose.yml`
- `docker/Dockerfile.backend`
- `docker/Dockerfile.linux`
- `docker/Dockerfile.windows`
- `docker/nginx.conf`
- `docker/windows-entrypoint.sh`

### Existing migrations now included

- `doc_ver/releases/migrations/0001_initial.py`
- `doc_ver/releases/migrations/__init__.py`
- `doc_ver/user/migrations/0003_desktopsession.py`
- `doc_ver/user/migrations/0004_repositorygraph_graphobject.py`
- `doc_ver/user/migrations/0005_mergerequest.py`
- `doc_ver/user/migrations/0006_graphobject_storage_alias_graphobject_storage_name.py`
- `doc_ver/user/migrations/0007_pendingobjectdeletion.py`
- `doc_ver/user/migrations/0008_organizationinvitation_organizationmembership_and_more.py`
- `doc_ver/user/migrations/0009_preserve_repository_metadata.py`
- `doc_ver/user/migrations/0010_owner_namespaces.py`
- `doc_ver/user/migrations/0011_reserve_existing_namespaces.py`
- `doc_ver/website/migrations/0001_initial.py`
- `doc_ver/website/migrations/__init__.py`
