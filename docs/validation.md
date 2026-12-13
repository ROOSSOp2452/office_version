# Implementation validation

## Unified Docker architecture — 2026-12-12

The new architecture is implemented in source. Docker/native artifact acceptance
and live production verification remain outstanding; historical artifacts below
do **not** validate the new builder.

| Check | Result |
| --- | --- |
| Django system checks | Passed |
| Migration drift (`makemigrations --check --dry-run`) | No changes detected |
| Complete web/API suite with file-backed SQLite | 85 tests passed, including quota concurrency |
| Complete desktop suite, separate offscreen process | 51 tests passed, including Excel workflows and both author-migration upgrade paths |
| Installed Python dependency integrity (`pip check`) | Passed |
| Shell syntax of entrypoint/image preparation/host command wrappers | Passed |
| Python compilation of changed build/worker code | Passed |
| Git unmerged entries | None; pre-existing staged author migration preserved |
| Docker Engine availability | Not available in this workspace; Ubuntu 24.04 WSL has a Podman compatibility shim |
| New Windows/Linux artifact generation | Not executed; requires Docker Engine and verified image/installer inputs |
| Actual Windows installer and Ubuntu application acceptance | Not executed for this architecture; scripts/instructions supplied |
| Live production website | Not accessed or modified; web/API regression suite passed |

The initial web test run failed at the duplicate folio 0006 migration leaves.
Both historical branches are retained with guarded column creation and a merge
migration. Dedicated tests exercise upgrades from each branch while preserving
author data. The server now defines its internal storage path explicitly; tests
retain the prohibition on repositories inside that store or its ancestors.

Release worker tests simulate containers; they cover success, retry, cancellation,
timeouts, disk pressure, immutable inputs, authorization, archive validation and
cleanup. They are not evidence that Wine or PyInstaller has generated a working
artifact. No native build was substituted for the required Docker-only pipeline.

Deployment must configure the Ubuntu image digest, APT snapshot, verified Windows
Python installer hash, resulting builder image ID, reviewed source commit and
host database environment. The public update key remains an empty placeholder;
configure it and the private host manifest signer before production publication.
Executable signing is optional and signs the outer installer via a host-owned hook.
The requested local base URL is explicit in `.env.example`; remote production URLs
must use HTTPS. No server credentials are copied into desktop builds.

See [deployment and exact release commands](self-hosted-releases.md).
The final `scripts/test-all.py` run exited successfully: 136 tests passed in total.
The local log is `build_work/architecture-tests.log`. See the
[complete file inventory and migration summary](build-architecture-changes.md).

## Desktop improvements — 2026-12-06

| Check | Result |
| --- | --- |
| Full Django web/API suite | 71 tests: 70 passed, one existing file-backed SQLite concurrency guard skipped |
| Skipped quota concurrency test rerun with isolated file-backed SQLite | Passed |
| Workflow, Office branches, Linux configuration and granular regression suite | 30 passed; subsequent credential migration regression also passed in the 8-test granular suite |
| Desktop GUI tests, separate offscreen process | 5 passed |
| Sync/release targeted suite | 28 passed before the final full-suite run |
| Desktop and server migration drift; Python compilation | No pending schema changes; compilation passed |
| Native PyInstaller directory build and Inno Setup compile | Passed; Qt Windows/offscreen platform plugins included |
| Installer lifecycle in an isolated workspace folder | Silent install, packaged startup, upgrade and uninstall passed; history database hash and sentinel preserved |
| Final portable executable | Initialized a fresh profile, reopened history, and detected an externally saved Word edit |

Artifacts: `build_work/docver-final/Doc-Ver-Setup.exe` (53,207,827 bytes) and
`build_work/docver-final/Doc-Ver.zip`. Installer SHA-256:
`8e2001f5bc767f9ec1c1a34777df50de48960a674d36f9d218a1f4d58c31c178`.
Build evidence: `build_work/docver-final-build.log`; installer lifecycle evidence:
`build_work/installer-check-596bdf76ab674298a2813e2ef5ef1011/`.

These are unsigned local validation artifacts, not published production releases.
The manifest signing public key is still the existing empty placeholder. The
installer lifecycle was automated with explicit silent flags; human inspection of
the graphical wizard, actual Windows 10/11 acceptance, legacy custom-installer
upgrade, production registration and two-device sync remain unverified. Docker/Wine
execution was not available here. The diff preview was exercised offscreen; that
does not establish native font rendering or Office page-layout fidelity.

See [implemented changes and unsupported operations](desktop-improvements.md).
The full original acceptance checklist is **not complete**.

Checks performed in this Windows workspace on 2026-12-04:

| Check | Result |
| --- | --- |
| Django full web suite (`manage.py test`) | 69 tests: 68 passed, one file-backed SQLite concurrency test skipped by its existing guard |
| Skipped quota concurrency test, rerun with `FOLIO_TEST_DATABASE` set to an isolated workspace file | Passed |
| Release tests, included in the web suite | 19 passed; permissions, CSRF, duplicate queues, retry/cancel, timeout cleanup, checksums, native-validation gate, rollback, retention, signed manifests and corrupt updates |
| Workflow, Office branches and Linux platform tests | 22 passed before the added desktop-entry escaping check |
| Latest Linux/platform checks plus desktop GUI tests, in a separate process | 10 passed, including desktop-entry escaping and missing-folder monitoring fallback |
| Django checks and migration drift | No application check issues; no migration changes pending |
| Production security settings check | Only optional HSTS subdomain/preload warnings remain; these are deliberately not enabled for unknown domains |
| Python dependency integrity | `pip check` passed in the isolated environment |
| Shared PyInstaller spec, native Windows directory mode | Built a directory ZIP; packaged startup, reopen and external document-edit detection passed |
| Shared PyInstaller spec, native Windows single-file mode, final desktop source | Built AMD64 GUI EXE with icon/version metadata; packaged startup, reopen and external document-edit detection passed |
| Directory archive inspection | No server settings, `.env`, private signing key or local database found |

The GUI smoke checks used `QT_QPA_PLATFORM=offscreen` and a temporary history
profile. They validate packaged initialization and change detection on this host,
not human testing of Microsoft Office/WPS or certification across Windows 10/11.
The initial combined workflow/GUI invocation exposed a missing-folder watchdog
startup failure, which was fixed. GUI tests also require a separate process from
workflow tests because the latter retain database rows for deleted temporary
folders; the documented invocations now reflect that requirement.

Local validation artifacts are under ignored `build_work/native-check/`, with the
final single-file build log in ignored `build-native-check.log`. They use test
version `1.2.0` and an empty deployment public-key placeholder. They are **not
published or production-ready releases**. Configure the server's signing public
key and trusted source commit, then rebuild before distribution.

Still requiring the Ubuntu server and native client acceptance environment:

- Docker/Compose configuration execution, image builds and Wine-produced Windows
  artifacts. Docker is not installed/available in this workspace.
- Native Linux packaging and launch, PostgreSQL deployment/migrations, Nginx TLS,
  real range requests and persistence across container recreation.
- Native Windows 10 and Windows 11 testing of the actual Wine-produced executable,
  Microsoft Office/WPS editing and authenticated sync with the deployed server.
- A real HTTPS end-to-end signed update using the production public/private key,
  including manual installation after closing the application.

Follow the acceptance checklist in [deployment operations](self-hosted-releases.md).
Do not record native release acceptance or publish based solely on these automated
tests. No production server, existing release or live database was deployed or
modified during this implementation.
