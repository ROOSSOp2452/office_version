# Doc-Ver Release Readiness Audit

**Audit date:** 2026-12-27  
**Audited revision:** `1155e20c807afc6e5f8f8932376f1849139460` (`master`, same as `origin/master` at audit start)  
**Working tree at audit start:** clean  
**Scope:** source, tests, migrations, build/deployment files and project documentation. No application code, migration, production configuration, database or remote service was changed.

## Executive summary

Doc-Ver has a substantial local-first document versioning engine, a Django collaboration service, immutable object storage paths, role checks, graph synchronization and a controlled release worker. The project has useful regression tests and prior validations for SQLite, packaging contracts and document package integrity. Those results are valuable, but they do not establish safe release readiness for real users.

**The current source still contains four previously documented functional defects:** the supplied Nginx body limit rejects some legal graph pushes; login/contact per-IP rate limiting uses the proxy's loopback address; local restore calls a Windows-only API on the existing-file path; and merge review of a deleted incoming document can crash while building text rows. The malformed organization filter also still produces an uncontrolled error. These are directly visible in current code and configuration. No source change in the current revision fixes them.

**Release decision: not ready for external beta as currently configured.** Resolve the P1s below and demonstrate them on target systems first. P0 is conditional: it applies if the supplied Nginx config fronts graph push and users need the documented maximum document sizes. Production Hugging Face credentials, live bucket round-trip, backup/restore, public deployment state, native Linux/Windows acceptance and real Office editing were not available to this audit. Their status is unverified, not assumed broken.

No P0 security exploit was confirmed. The highest concrete risks are avoidable loss of availability (proxy-wide throttling and failed sync/restore/review), lack of verified recovery, and missing target-environment qualification. Application-level hash checks, expected-head checks, permission enforcement and ZIP/XML validation are meaningful safeguards, but they do not cover every crash boundary or hostile document resource profile.

## Current project status

- Current revision is recorded above. The repository was clean at audit start. The audit report is the only intended workspace addition.
- The project is a modular Django/PySide6 application with SQLite WAL/IMMEDIATE transactions, a local history engine, shared web graph models, private object-storage adapters and a separate trusted build worker.
- `PROJECT_ANALYSIS.md` (dated 2026-12-19, based on older revision `551886e`) is a useful inventory, not current evidence. Its defect list was checked against current files. The source still supports its D01–D05 findings; D07 remains a plausible cross-resource recovery risk. Historical tests/results were not substituted for this run.
- `DOCVER_DEPLOYMENT_ARCHITECTURE.md` describes several proposed controls and a target architecture. Its backup, live storage migration/round-trip, monitoring and production acceptance items remain gates, not evidence of completion. Current settings use a single SQLite database and the current systemd units use one Gunicorn worker plus one release worker.
- `docs/desktop-improvements.md` accurately describes limited selective staging and lack of native Office fidelity. It also identifies the unsigned installer and absent target acceptance as limitations.
- `docs/huggingface-storage.md` describes intended operator steps. This audit could not access a live private bucket and did not inspect environment secrets.
- `docs/validation.md`, `docs/sqlite-deployment-validation.md`, `docs/unified-builder-validation.md`, `docs/production-fix-validation.md`, `docs/OFFICE_*`, `docs/DOCUMENT_INTEGRITY_REPORT.md`, `docs/format-comparison.md`, `docs/CLONE_ARCHITECTURE.md`, and release/build runbooks were treated as historical or scoped evidence. Their narrow validation claims are not equivalent to production, cross-editor, live-storage or complete release qualification.
- No tracked CI workflow or scheduled backup/restore monitor is present in the repository inventory. No production server was contacted.

## Verified working features (source and automated evidence)

The following are implemented; “working” here means current source is present and relevant automated checks passed, not that every production or target-device configuration was exercised.

- Local repository initialization, scans, snapshots, commit/history, branch operations, stash, revert and merge workflows exist in `doc_ver/folio/`. Existing tests include workflow, branch, granularity, Excel, OPC and desktop suites.
- Remote graph API checks authenticated identity, repository permission, branch protection and expected branch bases before publishing. Graph storage records digests and verifies object bytes on read/write (`doc_ver/user/graph.py`, `doc_ver/user/object_store.py`).
- Repository visibility, organization membership, collaborator/team grants and protected branches are centralized in `doc_ver/user/permissions.py`.
- Office package admission includes bounded ZIP checks, path/duplicate checks and XML/main-part validation. Original bytes remain the storage representation; previews and semantic parsers operate separately. This supports exact-byte restore when the stored object is available and verified.
- Desktop auth/session, account lifecycle, releases, build-job state transitions, signature checks and authorized download code are present. Release publication checks artifact hashes, signing-key identity and native validation notes for stable releases (`doc_ver/releases/services.py`).
- Current Django settings remain compact/declarative; no settings rewrite was made.
- The repository test script passed builder contracts, Django checks, migration drift check and both automated suites in the local database-backend run.

## Broken or incomplete features

### Verified defects

See the prioritized table for severity and acceptance conditions.

1. **Proxy size mismatch:** `deploy/nginx-https.conf:19` caps all requests at 12 MiB; `doc_ver/user/graph.py:350` accepts up to 34 MiB; graph sync serializes object bytes as base64 (`doc_ver/folio/graph_sync.py:232`). A 10 MiB document alone becomes about 13.34 MiB before JSON overhead, so supported requests can be rejected by Nginx.
2. **Proxy-wide IP throttling:** `doc_ver/user/accounts.py:55` and `doc_ver/website/views.py:138` key limits on `REMOTE_ADDR`. The supplied proxy forwards to loopback (`deploy/nginx-https.conf:43`), so distinct visitors share one apparent IP bucket. Nginx overwrites forwarding headers, but the application does not use them.
3. **Linux local restore failure:** `doc_ver/folio/service.py:259` unconditionally calls `ctypes.WinDLL(...).ReplaceFileW` when restoring over an existing file. This is a Windows API in a Linux-capable desktop. The absent-path `os.rename` branch also does not guarantee the documented no-overwrite semantics on Linux.
4. **Deleted-document merge review failure:** `doc_ver/user/packages.py:176-183` unconditionally opens `after` as a ZIP. `None` is passed for deleted incoming content in `doc_ver/user/reviews.py:107` and `:262`; the caller does not catch `BadZipFile` from this path. Review can return 500 instead of showing deletion/conflict rows.
5. **Invalid organization query error:** `doc_ver/user/repo_views.py:38-39` passes arbitrary query text directly to an integer FK filter. Nonnumeric input can raise `ValueError` and produce 500. This is input handling, not SQL injection.

### Incomplete by design or not yet release-qualified

- PowerPoint element-level selective staging is not implemented; Excel and structural Word changes also require broader document acceptance in some cases. The UI/docs describe these limits. Do not market as arbitrary element-level review.
- Word/slide previews are structural approximations, not native Office rendering. Excel cached values are not formula recalculation. Third-party parsers do not interpret every OOXML extension or editor behavior.
- Live Hugging Face storage operations, bucket permissions/private status, object migration and real synchronization through the production route were not exercised. Local tests use isolated database/in-memory storage as described by their docs.
- The 14-day beta’s actual desktop artifacts have not been built and accepted in the target Ubuntu Docker/Wine and Windows 10/11/Linux desktop environments at this revision. Prior installer evidence is older and does not validate the current unified builder.
- No backup schedule or demonstrated restore drill is in tracked deployment. There is no checked-in CI runner or dependency advisory/SBOM gate.
- External storage and SQL are not one atomic resource. Current digest/read-back protection prevents bad references from being published in common failure paths, but post-upload DB failure can leave an orphan; this audit did not inject process crashes.
- One Gunicorn worker and SQLite serialize writes. This is a deliberate small-service architecture, but capacity and lock behavior for the beta population were not measured.

## Previously reported defects and current status

The references below were rechecked against the current revision, not carried forward solely from prior reports.

| Ref | Prior report | Current status | Priority |
|---|---|---|---|
| D01 | 12 MiB Nginx limit vs larger graph payload | **Still present** at `deploy/nginx-https.conf:19`, `doc_ver/user/graph.py:350`, `doc_ver/folio/graph_sync.py:232`. No proxy integration test in this audit. | P0 conditional |
| D02 | IP throttles collapse behind proxy | **Still present** at `doc_ver/user/accounts.py:55`, `doc_ver/website/views.py:138`, proxy `deploy/nginx-https.conf:43-47`. | P1 |
| D03 | Existing-file restore is Windows-only | **Still present** at `doc_ver/folio/service.py:255-260`. Not run on native Linux. | P1 |
| D04 | Deleted incoming document breaks merge review | **Still present** at `doc_ver/user/packages.py:176-183`; callers in `doc_ver/user/reviews.py:107`, `:262`. Current suite did not include a demonstrated regression for these exact web review paths. | P1 |
| D05 | Invalid organization filter raises 500 | **Still present** at `doc_ver/user/repo_views.py:38-39`. | P2 |
| D06 | Stale build instructions/artifact names | **Partially stale / not a beta blocker.** Current user docs point to the unified builder, but older `doc_ver/README.md`/FAQ/validation claims require operator-facing cleanup. Verify active links/commands before onboarding beta operators. | P3 |
| D07 | Cross-resource crash consistency/reconciliation | **Risk remains.** `doc_ver/user/object_store.py:36-50, 64-91` writes external objects before DB references. No incident or crash reproduction established. | P2 |

## Newly discovered or revalidated security findings

- **P1 availability/control weakness:** shared proxy-wide login and contact throttle buckets (D02). A visitor can consume the contact allowance for every visitor and may cause login failures for unrelated users. The supplied proxy overwrites forwarding headers, so a resolver can be added using only trusted proxy inputs; do not trust arbitrary client-supplied XFF on a directly reachable backend.
- **P1/P2 integrity exposure conditional on platform:** D03 can prevent restoration on Linux. The code uses expected current content checks and temp-file/fsync safeguards, but the replacement implementation is not cross-platform.
- **P2 request robustness:** D04 and D05 allow malformed/user-valid lifecycle inputs to become server errors. Error output is not shown to expose secrets; no leakage was confirmed.
- **P2 document resource risk (documented, not reproduced):** ZIP expansion and XML parsing are bounded by package size/entry limits, but there is no unified CPU, wall-clock, XML depth/node budget or isolated preview worker. Large/hostile accepted documents may consume disproportionate CPU/RAM. No exploit or OOM was demonstrated.
- **P2 supply-chain assurance gap:** package versions are pinned, but repository docs do not establish a wheel-hash lock, generated SBOM or automated advisory gate. No current CVE was asserted or verified in this audit. Run a current advisory scan before beta from the controlled build environment.
- **No confirmed authorization bypass, SQL injection, XSS or credential exposure** was established by this source review. This is not a penetration test. Private environment values were not opened or emitted.

## Test results and coverage gaps

### Run performed

Ran `scripts/test-all.py` with `STORAGE_BACKEND=database` so the local check does not require private Hugging Face configuration. The script creates disposable test storage and runs, in order:

- Builder contract tests: **4 passed**.
- Django `manage.py check`: **passed, no issues**.
- `makemigrations --check --dry-run`: **passed, no changes detected**.
- Django backend/API/release suite: **150 passed** in 170.1 seconds.
- Desktop/document unittest discovery: **93 passed** in 166.1 seconds (offscreen).

The initial run without a storage override failed system checks by design because the default backend is Hugging Face and this workspace has no private bucket settings. That failure is configuration behavior, not evidence that Hugging Face storage is broken. No credentials were inspected. The complete test script exited successfully. Combined test count was 247 application tests plus 4 builder contract tests.

### Gaps

- No live HF upload/download/delete/migration, Nginx request, browser acceptance, two-device sync, real SMTP/SMS, production database, backup restore, or process-kill crash injection.
- No real Office/WPS/LibreOffice round-trip across representative files and editor versions.
- No native Linux restore acceptance or Windows 10/11 graphical installer/update/upgrade acceptance at this revision.
- Existing tests provide broad unit/workflow regression coverage but do not prove all permission combinations, concurrency interleavings, load/latency, data recovery or package interoperability.
- Coverage percentage and branch coverage were not configured/reported. A passing suite should not be read as code coverage evidence.

## Windows and Linux readiness

**Windows:** source includes installer and desktop packaging paths; prior docs report older local builds. Current revision’s Docker/Wine pipeline was not built here. Native graphical install, upgrade/uninstall with preserved profile, OS keyring, Office editor coexistence and signed update acceptance remain required.

**Linux:** Qt/Linux packaging and SQLite deployment checks exist. The restore code defect D03 is a concrete blocker for restoring an existing tracked file on Linux. Linux ZIP build, display/session integration, Secret Service/keyring, desktop entry and permissions require acceptance on supported distributions.

## Storage and synchronization readiness

- Local content-addressed objects and graph digests are verified in code. Graph push uses expected head state and permissions. Desktop fetch/pull/push are explicit user actions.
- Proxy/body limit mismatch D01 blocks some payloads accepted by application limits when deployed with the supplied Nginx file.
- Hugging Face is the default primary backend in `doc_ver/doc_ver/settings.py:117-119`; `user/storage_checks.py:7-15` checks required configuration. This workspace has no live bucket result. Treat production storage as **unverified** until the deployment environment runs `check_hf_storage` and an authorized create/read/delete/history round-trip.
- Verify object quota accounting and pending object deletion/cleanup in a staging bucket. Keep source objects and a verified database backup during migration. Bucket existence alone is insufficient evidence.
- Crash recovery between an object write and DB commit remains a P2 operational gap; orphan cleanup must prove it never deletes referenced content.

## Production deployment readiness

The host architecture is coherent: Ubuntu-hosted Django/Gunicorn/Nginx and a separately privileged build worker; web service is not in the Docker group; release worker uses source/image controls. Unit files, provisioning and runbooks are present. They are not proof that the current revision is deployed or that the host is healthy.

Release gates still needed:

- Check the actual deployed source SHA, private storage configuration validity, HTTPS/security settings and Nginx config in staging/production through approved operator process; this audit did not access host state.
- Fix or deliberately constrain D01/D02. Test user-visible behavior through Nginx.
- Demonstrate private HF round-trip, backups and restore. The DB and object bucket need coordinated recovery instructions.
- Build from a clean checkout and pinned image; record source/image/toolchain and artifact SHA-256. Install and accept each platform artifact.
- Keep stable release publication blocked until actual platform acceptance notes and signing-key identity checks pass. Current release service does enforce these gates.
- Establish beta monitoring/alert ownership for failed storage calls, release worker failures, disk pressure and DB availability. No tracked alert service/schedule was found.

No production configuration was modified.

## Prioritized defect table

| Priority | Finding and evidence | User/operational impact | Recommended fix and acceptance |
|---|---|---|---|
| **P0 Critical (conditional)** | D01: Nginx 12 MiB (`deploy/nginx-https.conf:19`) vs 34 MiB graph body (`doc_ver/user/graph.py:350`) and base64 objects (`doc_ver/folio/graph_sync.py:232`). | Legal under-quota packages/repositories can fail to publish through the documented proxy. | Align the route/proxy cap with a bounded protocol and memory budget, or introduce bounded transfer while preserving current architecture. Integration-test a maximal valid request and verify over-limit rejection. If beta deliberately caps package/repository payload below 12 MiB, document and enforce that policy end to end; otherwise treat as release blocker. |
| **P1 High** | D02: `REMOTE_ADDR` rate-limit key (`doc_ver/user/accounts.py:55`, `doc_ver/website/views.py:138`) behind loopback Nginx (`deploy/nginx-https.conf:43-47`). | One client can throttle unrelated users/site contact form. | Centralize trusted-proxy client identity; trust only known proxy boundary and overwritten headers. Verify separate addresses get independent limits and spoofed headers cannot evade limits. |
| **P1 High** | D03: unconditional Windows `ReplaceFileW` (`doc_ver/folio/service.py:255-260`). | Linux users cannot restore an earlier revision over an existing file. | Use a cross-platform guarded atomic replacement with a preserved-displaced-edit strategy. Native Linux and Windows tests: unchanged target, pending edit, absent target, concurrent writer and permission failure. |
| **P1 High** | D04: `ZipFile(BytesIO(after))` with `after=None` (`doc_ver/user/packages.py:176-183`); merge review caller (`doc_ver/user/reviews.py:107`, `:262`). | Delete and delete-vs-edit review can fail with 500, blocking controlled merge/review. | Represent missing package as empty units and produce explicit removed rows. Add view tests for deletion, edit/delete conflict, add-only and unchanged requests. |
| **P1 High** | Target qualification absent: `docker/Dockerfile`, `scripts/build-linux.sh`, `scripts/build-windows.sh`, `desktop/build.spec`; no current-revision native build evidence. | Beta installer may be unusable or update/keyring/Office integration may fail on target OS. | Build clean pinned image, install/run on supported Windows and Linux targets, execute smoke/update/rollback/profile-preservation acceptance; attach artifact hashes and logs. |
| **P1 High** | No verified backup schedule/restore drill; documented in `PROJECT_ANALYSIS.md:479-483` and architecture runbook checklist. | Database or object loss may irreversibly remove history. | Define RPO/RTO/retention, encrypt and isolate backups, include DB plus required objects/config, restore to a separate environment and verify history and downloads before beta. |
| **P1 High (gate)** | Live HF bucket configuration and user path unverified; default backend in `doc_ver/doc_ver/settings.py:117-119`; procedure in `docs/huggingface-storage.md`. | New uploads/sync/history can fail if token, permissions, private bucket or object lifecycle are wrong. | Run storage diagnostic and staging end-to-end push/fetch/restore/delete under production-like private config. Verify immutable object read-back and controlled failure behavior. |
| **P2 Medium** | D05: unvalidated integer filter (`doc_ver/user/repo_views.py:38-39`). | Malformed repository list URL raises 500. | Parse/validate organization ID and return documented 400 or empty result. Cover blank, valid, nonnumeric, negative and huge inputs. |
| **P2 Medium** | D07 cross-resource failure window (`doc_ver/user/object_store.py:36-50,64-91`). | Orphaned external object/storage leak after later DB failure; cleanup may need operator action. | Add idempotent reference-aware reconciliation/metrics and failure injection at write/commit/delete boundaries. Never age-delete a referenced object. |
| **P2 Medium** | No common CPU/XML complexity budget for document analysis (limits in `doc_ver/doc_ver/settings.py:153-156`, parser paths `doc_ver/folio/opc.py`, `doc_ver/user/packages.py`). | Adversarial or unusually complex package can consume high CPU/RAM during synchronous preview/review. | Add adversarial package/resource tests and bounded analysis strategy; preserve access to original verified bytes on preview failure. |
| **P2 Medium** | Single Gunicorn worker and SQLite writes (`deploy/docver-gunicorn.service:12`, `doc_ver/doc_ver/settings.py:66-78`); no beta load evidence. | Throughput/lock contention may degrade with simultaneous uploads, reviews and account actions. | Measure representative workload and lock waits with expected beta concurrency; publish capacity limits and monitor DB/disk. Keep architecture unless measurements require a change. |
| **P2 Medium** | Dependency provenance gap: pinned requirements but no in-repo automated advisory/SBOM gate. | Vulnerable or unavailable transitive artifact may enter build undetected. | Scan exact locked build environment, record SBOM/advisory outcome and source provenance. Do not claim a CVE absent a current scan. |
| **P3 Low** | D06 stale docs/FAQ references. | Operators or beta users can follow obsolete instructions/artifact names. | Update active onboarding/build references and label historical validation claims with revision/date. |
| **P3 Low** | Intentionally partial Office review granularity and preview fidelity (`docs/desktop-improvements.md:60-70`). | User expectations can exceed what is implemented. | Make beta support matrix visible and test every advertised workflow; no new granularity is required for beta if limits are clear. |

## Recommended fixes

Keep the current architecture. Address in this order:

1. Fix the cross-platform restore operation and deletion review crash; add focused regression coverage.
2. Resolve the proxy request cap and trusted client-IP handling without widening all request limits indiscriminately.
3. Validate malformed organization filters and normalize API/form errors.
4. Add storage/DB crash reconciliation and an actual restore drill before accepting user data.
5. Qualify the exact desktop artifacts, signing/update path, HF bucket lifecycle and production-like Nginx behavior.
6. Measure beta workload and define an operational capacity ceiling. Add dependency advisory/SBOM evidence.
7. Update documentation/support matrix and record known limits for beta participants.

## Release blockers

**Must be closed before the first real user repository is accepted:**

- P0 D01, unless the beta explicitly enforces a smaller request limit that makes every advertised supported push fit through Nginx.
- P1 D03 and D04, because restore and review are core document-integrity workflows.
- P1 D02, because one user can impact unrelated authentication/contact availability.
- Demonstrated, restorable backups covering database and referenced storage objects.
- Successful live-like private HF round-trip and exact-byte history restore.
- Current-revision native Windows and Linux build/install/startup acceptance for every distributed artifact.
- Staging Nginx request/authorization tests and beta monitoring/incident ownership.

D05, performance capacity evidence, dependency scan and support documentation should be completed during the beta readiness window and before broadening access; D05 should be fixed before public use.

## Realistic 14-day execution plan

| Day | Work and exit evidence |
|---|---|
| 1 | Freeze beta scope, support matrix, owners and RPO/RTO. Reproduce D01–D05 in isolated tests; confirm current deployed SHA through the operator. |
| 2 | Fix/test D03 restore on Linux and Windows; verify concurrent edit preservation and failure paths. |
| 3 | Fix/test D04 delete and delete-vs-edit review rendering; ensure source bytes remain available on analysis failure. |
| 4 | Fix D02 trusted client identity; exercise two users through Nginx and spoofed forwarding headers. |
| 5 | Resolve D01 within explicit body/memory limits; test maximum valid push and over-limit rejection through Nginx. |
| 6 | Fix D05 and add request validation coverage. Run full backend and desktop suites from disposable stores. |
| 7 | Build current source from clean checkout and immutable toolchain image; record commit, image/toolchain IDs and artifact digests. |
| 8 | Windows acceptance: install, launch, auth, keyring, Office edit/commit/restore, update verification, upgrade/uninstall/profile preservation. |
| 9 | Linux acceptance: install/launch, keyring, edit/commit/restore, desktop integration and clean shutdown on supported distributions. |
| 10 | Staging HF round-trip, repository clone/fetch/pull/push, merge/revert/stash, exact bytes and object cleanup/failure recovery. |
| 11 | Backup and restore drill into isolated environment; verify users, repository graph, object reads, downloads and release manifests. |
| 12 | Run dependency advisory/SBOM scan, targeted authorization/security checks and representative concurrency/resource test; resolve critical/high results. |
| 13 | Operator runbook/alerts, beta enrollment limits, known limitations, rollback rehearsal and incident contacts. Freeze candidate. |
| 14 | Review evidence and acceptance checklist; authorize controlled beta only if every blocker has a named passing artifact/log and no open P0/P1 remains. |

This plan assumes engineers and target Windows/Linux systems, staging Nginx, private staging bucket and isolated backup target are available. If a dependency is unavailable, the release date moves; skipping the gate does not change the readiness result.

## Final release acceptance checklist

- [ ] Exact candidate SHA and clean source archive recorded; no unreviewed changes.
- [ ] No open P0/P1 defects; D01 request limits proven through Nginx.
- [ ] Trusted proxy rate limiting is client-specific and spoof-resistant.
- [ ] Local restore passes native Windows and Linux cases, including concurrent changes.
- [ ] Deleted-document and delete-vs-edit reviews render correctly without losing original content.
- [ ] Full existing test script passes in the isolated intended configuration; migration drift is clean.
- [ ] Current artifacts built from pinned inputs; SHA-256, source revision and toolchain/image IDs retained.
- [ ] Supported Windows/Linux install, upgrade, launch, keyring, update and uninstall/profile-preservation acceptance recorded.
- [ ] Private HF bucket is confirmed private and staging upload/download/clone/sync/restore/delete flows pass exact-byte checks.
- [ ] Database and required storage objects are backed up; restore drill meets agreed RPO/RTO.
- [ ] Authorization, organization roles, branch protection, inactive-account, CSRF and private-download cases pass staging checks.
- [ ] Dependency scan/SBOM reviewed; no unresolved critical/high security advisory affecting shipped components.
- [ ] Capacity limits and alerts for storage, DB, worker, disk, request errors and failed sync are documented and owned.
- [ ] Beta participants receive the Office compatibility/granularity limitations and support path.
- [ ] Rollback, data recovery and incident contacts are ready; no production server changes are made without the release operator’s process.

**Final assessment:** Doc-Ver is functionally substantial but is **not yet safe for a real-user beta on the evidence available at this revision**. The immediate source/configuration blockers are D01–D04 (with D01 conditional on advertised payload sizes and deployment proxy), while backup/restore, live storage and current platform acceptance are unverified release gates rather than proven source defects.


