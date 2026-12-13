# Production deployment fixes — 2026-12-13

This change corrects the audited source/deployment blockers. It is **not a claim
of successful production deployment or working Docker-generated artifacts**.
No production host was changed. No commit or push was made on the user's branch.

## Implementation

- Removed ignore rules covering application code and migration history; retained
  exclusions for environments, credentials, private PEMs, databases, caches and
  generated artifacts. All newly visible source files are included in the candidate
  validation archive and must be included in the review commit.
- Kept one Dockerfile and image family. Preparation uses committed toolchain files,
  tags `docver-builder:<full_source_commit>`, fingerprints every toolchain input,
  reuses an identical image for source-only commits and refuses a conflicting tag.
- Switched the public selector to `BUILD_PLATFORM=windows|linux`; kept immutable
  internal image IDs, sequential jobs, isolation, cancellation and cleanup.
- Added additive worker-owned publication/deletion operations. Web/Nginx accounts
  cannot modify artifact storage; the web account has no private signing key or
  Docker access. Release operation status/errors remain visible in the dashboard.
- Validate the committed Ed25519 desktop public key against the host signer before
  building; retain the key fingerprint on each artifact and check it at publication.
- Added fresh Ubuntu provisioning, PostgreSQL credentials/database, Gunicorn and
  worker units, domain-specific Nginx/Certbot setup, separate service permissions,
  resource defaults and exact commands in `ubuntu-production.md`.
- Added the missing host `watchdog` dependency, imported by shared folio services.
- No desktop comparison, document workflow, repository, collaboration or account
  functionality was intentionally removed or rewritten.

## Migration decisions

The original `0006_commit_author_email_commit_author_name.py` already had a local
change at the start of this task. That change was preserved. Both historical folio
0006 branches remain, using `AddFieldIfMissing` to add only absent columns, and
merge at `0007_merge_author_history`. The operation deliberately preserves author
columns on reverse migration because either historical branch may own them.
Tests exercise upgrading from both branches while retaining author/repository data.

Previously ignored user migrations 0003–0011, website 0001, releases 0001/0002,
their package initializers, folio's helper and merge migration are included as
existing schema history, not regenerated replacements.

The new `releases/0003_worker_operations_and_update_key.py` adds
`ReleaseArtifact.update_key_sha256` and `ReleaseOperation`. It does not delete
existing releases/artifacts. Existing downloads remain available; unsigned or
historical artifacts without a matching fingerprint cannot be republished as
signed releases. Rebuild them under a new version after provisioning the key.

## Executed verification

| Check | Result |
| --- | --- |
| Django system checks | Passed |
| Migration consistency (`makemigrations --check --dry-run`) | No changes detected |
| Web/API suite, final candidate archive | **93 passed** |
| Desktop suite, separate offscreen process | **65 passed** |
| Fresh empty SQLite database, all migrations | Passed in independent archive |
| Both historical author migration branches | Passed in desktop suite |
| Actual worker `git archive` source exporter | Passed against temporary candidate commit |
| Required committed files / relative folio module imports | Passed |
| Windows onefile + onedir and Linux mode selection/archive generation | Passed with **simulated external compilers**, not real PyInstaller/Wine builds |
| Windows installer/ELF import validation and job lifecycle | Passed using test fixtures/mocked containers |
| Image reuse and commit-tag/image mismatch rejection | Passed with mocked Docker responses |
| Web queues publication/deletion without file writes; worker executes them | Passed |
| Signing key mismatch rejection | Passed |
| Local environment `pip check` | Passed; not a fresh upstream dependency installation |
| Shell syntax | Passed in Git Bash and Ubuntu POSIX sh |
| Python syntax | Passed |
| Git whitespace check | Passed with `core.whitespace=cr-at-eol` for existing CRLF files |
| Systemd verification | Incomplete: WSL lacks Docker's service and `/opt/docver` executables; Windows mount also exposes permissive source modes. Installer uses 0644 for units. |

The final application test archive was candidate commit
`4d1190586519a14e1bbefb163854a2af58f10054`, created only inside a disposable independent
repository. A previous candidate also passed 90 web and 65 desktop tests before
additional packaging/image regression tests were added. The main branch and its
index were not committed by the validation tool. Subsequent deployment-helper and
documentation refinements receive syntax checks, not live server acceptance.

Reproduce with an interpreter containing the repository's desktop/test dependencies:

```sh
python scripts/test-all.py
python scripts/verify-clean-checkout.py
```

The clean-checkout verifier builds a temporary Git repository from tracked plus
nonignored new files, commits only there, extracts `git archive`, creates a fresh
SQLite database, runs the actual worker source exporter and executes all suites.
It uses the invoking Python interpreter; it does not claim fresh pip installation.
It does not modify the user's index/branch. After committing, separately run:

```sh
python scripts/verify-source.py --commit HEAD
```

## Remaining deployment/acceptance gates

1. Review and commit all corrected source/migrations. The current main HEAD remains
   the old audited commit until the operator commits; a clone of that old commit
   still lacks the fixes. Review/push is deliberately left to the user.
2. Provision the real host signer and commit **only its public key**. The repository
   placeholder remains empty; builds now reject it. No private production key was
   generated in this workspace or included in source.
3. Supply independently verified Ubuntu digest, APT snapshot and Python/Inno hashes.
   No verified inputs, prepared image or actual new artifacts were available here.
4. Run Docker Engine image preparation and both platform builds. Windows has no
   Docker command; Ubuntu WSL's `/usr/bin/docker` is **Podman 4.9.3**, not Docker
   Engine. It was not substituted for the requested pipeline.
5. Run native Windows installer/UI/workflow and Ubuntu desktop acceptance using
   those new artifacts, including signed updates against the real HTTPS service.
6. Execute the host provisioning procedure on Ubuntu 24.04 and verify PostgreSQL,
   Gunicorn/systemd permissions, Nginx/TLS, mail/SMS delivery, authenticated flows,
   download hashes/ranges and internal URL denial. These were not tested live.
7. Measure actual build memory/disk use on the 2 GB RAM / 4 GB swap host. The supplied
   limits are starting values, not proof that this capacity is sufficient. Initial
   toolchain preparation is not constrained by the per-job container limits.

## Review and commit

From the repository root (Git available on PATH):

```sh
git status --short
git diff -- .gitignore
git add -- .gitignore .env.example README.md deploy docker scripts docs doc_ver/doc_ver/settings.py doc_ver/folio doc_ver/releases doc_ver/user/migrations doc_ver/website/migrations doc_ver/templates/releases/detail.html
git diff --cached --stat
git diff --cached
git -c core.whitespace=cr-at-eol diff --cached --check
git commit -m "Complete Doc-Ver unified desktop builder and fresh Ubuntu deployment"
python scripts/verify-source.py --commit HEAD
```

Do not blindly add ignored files with `git add -f`. Review the staged diff for
credentials and ensure all source/migrations below are present. Push only after
your review; no push command is run by the tooling.

## Complete file inventory

The inventory below distinguishes modified tracked files from existing local files
newly included in Git and newly created deployment/verification files.

Modified tracked files:

- `.env.example`
- `.gitignore`
- `README.md`
- `doc_ver/doc_ver/settings.py`
- `doc_ver/folio/migrations/0006_commit_author_email_commit_author_name.py`
- `doc_ver/releases/admin.py`
- `doc_ver/releases/management/commands/release.py`
- `doc_ver/releases/models.py`
- `doc_ver/releases/services.py`
- `doc_ver/releases/tests.py`
- `doc_ver/releases/worker.py`
- `doc_ver/templates/releases/detail.html`
- `docker/build-desktop.py`
- `docker/builder-entrypoint.sh`
- `docker/docver-build-worker.service`
- `docker/requirements.backend.txt`
- `docs/build-architecture-changes.md`
- `docs/desktop-improvements.md`
- `docs/self-hosted-releases.md`
- `scripts/prepare-builders.sh`
- `scripts/test-all.py`

New files / existing local files now included in the candidate:

- `deploy/docver-gunicorn.service`
- `deploy/nginx-http.conf`
- `deploy/nginx-https.conf`
- `deploy/renew-docver.sh`
- `doc_ver/folio/build_config.py`
- `doc_ver/folio/comparison.py`
- `doc_ver/folio/migration_operations.py`
- `doc_ver/folio/migrations/0006_commit_author.py`
- `doc_ver/folio/migrations/0007_merge_author_history.py`
- `doc_ver/folio/office_view.py`
- `doc_ver/folio/powerpoint.py`
- `doc_ver/folio/tests.py`
- `doc_ver/folio/word_preview.py`
- `doc_ver/folio/word_structure.py`
- `doc_ver/releases/migrations/0001_initial.py`
- `doc_ver/releases/migrations/0002_build_inputs.py`
- `doc_ver/releases/migrations/0003_worker_operations_and_update_key.py`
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
- `docs/production-fix-validation.md`
- `docs/ubuntu-production.md`
- `scripts/enable-https.sh`
- `scripts/host-manage.sh`
- `scripts/install-nginx.py`
- `scripts/prepare-builder.py`
- `scripts/provision-host.py`
- `scripts/select-build.py`
- `scripts/setup-ubuntu.sh`
- `scripts/verify-clean-checkout.py`
- `scripts/verify-source.py`
