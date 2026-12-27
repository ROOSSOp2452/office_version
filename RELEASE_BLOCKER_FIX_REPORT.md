# Doc-Ver Phase 1 Release Blocker Fix Report

**Date:** 2026-12-27  
**Starting revision:** `1155e20c807afc6e5f8f8932376f1849139460`  
**Ending revision:** `1155e20c807afc6e5f8f8932376f1849139460` (changes are uncommitted)  
**Final working tree:** application, tests and the prior audit report are modified/untracked; no production configuration, environment secrets, database or remote storage was accessed or changed.  
**Validation host:** Windows, Python 3.12 virtual environment. Linux and live Nginx/Hugging Face services were unavailable.

## Summary and readiness

Phase 1 source fixes and regression tests are complete for the defects that can be handled safely in this checkout. The current tree preserves the existing Django, SQLite, PySide6 and Hugging Face architecture. No schema migration or dependency was added. The tracked Nginx vhost template now contains a route-specific proposal; the live vhost was not changed or reloaded.

The final isolated test run passed **163 backend tests, 97 desktop/document tests and 4 builder contract tests**. Django system checks passed and migration drift was clean. Focused tests also passed during development. This is not a production acceptance: Nginx was not installed here, Linux was not available for native restore execution, and no live Hugging Face bucket was contacted.

**Readiness: PARTIALLY READY; do not start the real-user beta until the remaining environment gates below pass.** D04 and D05 are fixed and regression-tested. D03 now has platform-specific safe replacement paths and Windows tests, but needs native Linux acceptance. D02’s resolver and rate-limit isolation pass direct/request tests, but need a request through the actual Nginx topology. D01 is bounded consistently in code and in the checked-in vhost template, but the template has not passed `nginx -t` or an actual proxy transfer. D07’s database-failure orphan and reference-safe cleanup paths are tested with isolated storage, not a live bucket.

## Defect results

| ID | Classification | Root cause and result |
|---|---|---|
| D03 | **PARTIALLY FIXED** | Existing-file restore called Windows `ReplaceFileW` unconditionally; absent-file install could overwrite on POSIX. Restore now dispatches by OS, hashes expected/current/restored bytes, uses exclusive POSIX hard links for installation and retains a uniquely named recovery file on failure/race. Windows tests ran here; POSIX behavior was exercised through its helper on Windows, not a native Linux host. |
| D04 | **FIXED** | `text_changes` opened `after=None` as a ZIP on delete paths. Missing packages now yield empty text units, so removed rows retain the old text and blank incoming value. DOCX, XLSX and PPTX add/delete/modify/unchanged row tests pass; a real Django delete-versus-edit review request renders successfully and preserves both original and edited bytes in isolated storage. |
| D02 | **PARTIALLY FIXED** | Rate limits keyed on `REMOTE_ADDR`, which is Nginx’s loopback peer. A centralized resolver now trusts one valid `X-Real-IP` only when the direct peer is loopback; direct peers ignore forwarded headers. Nginx already overwrites this header. IPv4, IPv6, malformed values, spoofed direct headers, separate rate buckets and contact-form isolation are tested. Actual Nginx-to-Gunicorn behavior remains unverified. |
| D01 | **PARTIALLY FIXED** | The 12 MiB proxy cap was smaller than the 34 MiB JSON graph protocol. Shared code now defines the 34 MiB cap, the desktop rejects an oversized serialized graph locally, and Django returns JSON HTTP 413 for an oversized body. The checked-in Nginx template retains the 12 MiB default for unrelated routes and allows 35 MiB only at `/api/repositories/<id>/graph/`, with a JSON 413 response. Proxy syntax and transfer behavior were not exercised on Nginx. |
| D05 | **FIXED** | Arbitrary organization query text reached an integer FK lookup. Blank input remains unfiltered; malformed, negative, zero and out-of-range IDs now return HTTP 400; valid and nonexistent positive IDs return the normal listing response (empty when there are no visible matches). Regression coverage passes. |
| D07 | **PARTIALLY FIXED** | External storage and SQLite cannot commit atomically. `persist` now keeps the configured database transaction around object write and reference publication. A shared reference check protects graph objects, account pictures, organization logos and pending uploads. Pending deletion and orphan apply recheck references under a database write transaction; deletion failures remain retryable. The existing 48-hour dry-run orphan cleanup is reused. Database failure after object write, dry-run, referenced-object protection and queued deletion cases pass with in-memory/mocked storage. No process-kill or live HF failure test was performed. |
| D06 | **PARTIALLY FIXED (pre-existing status; outside Phase 1 changes)** | Prior audit found current unified-builder docs alongside stale older README/FAQ/validation references. This phase did not edit those docs. Recheck active operator instructions before beta. |

No defect is marked fully verified when it requires an unavailable platform or service.

## Implementation and changed files

### D03 — safe restoration

`doc_ver/folio/service.py:229-325` keeps the existing temp-file write and `fsync`, then installs according to platform. Windows uses `ReplaceFileW` only in `_replace_existing_windows`, preserving displaced bytes under a unique recovery path and checking the stored head digest. POSIX moves the expected current file to a same-directory recovery path, verifies its hash, and installs the restored temp with `os.link`, which fails rather than overwriting a path created concurrently. Failed install attempts reattach the backup only when the destination is absent; otherwise the backup remains recoverable. Absent-path installs are also exclusive on POSIX.

Regression tests in `doc_ver/tests/test_workflow.py:195-267` verify exact SHA-256, concurrent creator preservation, POSIX permission-failure recovery, locked Windows failure, ordinary restore, dirty restore and absent-path restore. The locked-file test passed on Windows. The POSIX helper tests are simulated on Windows, not native Linux evidence.

### D04 — deletion review

`doc_ver/user/packages.py:176-192` treats either missing side as an empty package. The existing template already renders the resulting old/new text columns and package-part actions. Tests in `doc_ver/user/test_packages.py:96-160` cover DOCX/XLSX/PPTX added, deleted, modified and unchanged review rows. `doc_ver/user/test_object_storage.py:94-132` exercises delete-versus-edit through the Django merge-review page and checks both stored versions by exact bytes.

### D02 — client IP and throttling

`doc_ver/user/accounts.py:26-41,74` defines `client_ip()` and uses it for login’s IP bucket. `doc_ver/website/views.py:138` uses the same resolver for contact throttling. It parses IP addresses with the standard library, uses `X-Real-IP` only for a loopback peer, and does not consume `X-Forwarded-For` from the request. `deploy/nginx-https.conf:47` overwrites `X-Real-IP` with Nginx’s `$remote_addr`.

`doc_ver/user/test_rate_limit.py:1-42` covers direct, trusted-loopback, malformed IPv4/IPv6 header cases and independent buckets. `doc_ver/website/tests.py:154-168` proves one proxied visitor’s exhausted contact bucket does not block another, and a direct client cannot spoof the proxy header into the exhausted bucket.

### D01 — bounded graph payloads

`doc_ver/folio/graph_format.py:4` centralizes the 34 MiB protocol bound. `doc_ver/folio/graph_sync.py:16-21,241` measures the encoded JSON bytes, including base64 and JSON overhead, and fails before sending an oversized body. `doc_ver/folio/remote.py:49-50` uses the same limit when reading a response. `doc_ver/user/graph.py:350-353` bounds request reads and returns JSON HTTP 413 when the protocol size is exceeded.

The quota-based sizing test in `doc_ver/user/test_graph.py:19-30` serializes two 10 MiB objects: base64 expands 20 MiB of source bytes to about 26.67 MiB before graph metadata, which remains above the old 12 MiB proxy cap and below the 34 MiB application bound. It also verifies oversized client payload rejection. The test at `doc_ver/user/test_graph.py:32-39` checks the route-specific template cap.

`deploy/nginx-https.conf:44-57` keeps the server-wide 12 MiB cap and gives only the graph endpoint a 35 MiB Nginx allowance (34 MiB protocol cap plus bounded margin). The named Nginx error target returns JSON 413. The 35 MiB body allowance is not a general upload increase. Nginx may buffer large request bodies to its configured temp storage; this was not measured on the production host.

### D05 — organization filter

`doc_ver/user/repo_views.py:38-46` strips blank input, parses a base-10 integer, and rejects values outside positive signed 64-bit ID range with HTTP 400 before ORM filtering. `doc_ver/user/tests.py:79-95` covers blank, valid, nonexistent, nonnumeric, negative, zero and oversized IDs.

### D07 — storage recovery and cleanup

`doc_ver/user/object_store.py:64-75,88,133-153` keeps persistence and reference publication within a transaction, adds a single reference check, and rechecks it before external deletion. If an old deletion task targets an object that has since been referenced again, cleanup drops the stale task and retains the object. If storage deletion fails, the pending task remains for retry.

`doc_ver/user/management/commands/cleanup_object_storage.py:26-58` still defaults to preview-only behavior. Orphan candidates are restricted to managed key patterns and the configured age grace; `--apply` calls the same locked, reference-aware deletion function rather than relying on the earlier preview result. Tests in `doc_ver/user/test_object_storage.py:133-212` inject a database failure after a successful isolated storage write, confirm preview does not delete it, confirm apply removes an aged unreferenced object, and confirm a now-referenced key is retained. No real storage object was deleted.

## Before and after behavior

| Area | Before | After in this tree |
|---|---|---|
| Restore over existing file | Linux reached unavailable `ctypes.WinDLL`; path checks and restore race behavior differed by OS. | OS-specific replacement; expected bytes are hash-checked; a new concurrent destination is not overwritten on POSIX; failed operations keep/reattach recoverable bytes. |
| Deleted merge review | `ZipFile(BytesIO(None))` could raise `BadZipFile` for a valid deletion. | Missing side produces empty units; deletion and delete-versus-edit rows render. |
| Login/contact IP throttle | All Nginx requests used loopback `REMOTE_ADDR`, sharing one IP bucket. | Valid client IP is resolved from the Nginx-overwritten header only behind a loopback peer; separate clients get separate IP buckets. |
| Graph request size | Proxy rejected legal JSON bodies above 12 MiB although Django accepted up to 34 MiB. | A single graph route accepts a bounded 35 MiB at Nginx; app/client protocol remains 34 MiB; excess is rejected with JSON 413. |
| Organization list filter | Nonnumeric/oversized IDs could raise an unhandled ORM conversion error. | Invalid IDs get HTTP 400; nonexistent IDs return an empty normal listing. |
| Storage delete/recovery | A queued delete could remove a content-addressed key reused by a new reference; an unreferenced write could remain after DB failure. | Locked reference-aware deletion protects reused objects; aged orphan reconciliation remains preview-first and retries pending deletions. |

## Test results

Final command: `scripts/test-all.py` with only `STORAGE_BACKEND=database` set for isolated local test storage. The script supplies a disposable database and isolated directories. Results:

- Builder contract suite: **4 passed**.
- Django `manage.py check`: **passed, no issues**.
- `makemigrations --check --dry-run`: **passed, no changes detected**.
- Django backend/API/release suite: **163 passed** in 143.2 seconds.
- Desktop/document unittest discovery (offscreen): **97 passed** in 168.1 seconds.
- No test failures or skips were reported by the final script.
- `git -c core.whitespace=cr-at-eol diff --check`: passed (repository has existing CRLF files).

Focused regression run passed 12 Django tests and 5 workflow tests; a separate restore failure-path run passed 4 tests. The initial unconfigured storage check correctly failed because default storage is Hugging Face and private configuration is absent. No credential values were read.

## Remaining defects and unverified release gates

- **D03 / Linux:** native Linux test of restore over an existing file, concurrent modification and directory permissions is still required. POSIX helper unit cases on Windows do not replace this.
- **D02 / proxy:** run two different external client IPs through the actual loopback Nginx/Gunicorn deployment and verify the overwritten `X-Real-IP`; direct Gunicorn should remain loopback-only. No actual proxy was available.
- **D01 / proxy and resources:** `nginx -t` and staging requests at maximum valid graph payload, app-level 34 MiB overflow, and Nginx 35 MiB overflow remain untested. Nginx was unavailable on this host. Measure temp-disk and process memory under expected concurrency before production rollout.
- **D07 / Hugging Face:** live bucket permissions, exact-byte upload/read/restore, interrupted network retries and object lifecycle remain untested. The 48-hour orphan age must be confirmed against expected interrupted-operation duration. Continue using the preview first.
- Database plus bucket backup/restore drill remains a release gate. No backup system or production recovery was touched here.
- Current-revision Docker/Wine build, Windows 10/11 release install/update, and native Linux package install/keyring/editor acceptance remain release gates.
- Older active docs/FAQ may still reference stale names/commands (D06); this phase did not change product documentation other than this report.
- No dependency advisory/SBOM run, load test or production penetration test was performed.

## Required production configuration change

No live Nginx configuration was changed. The source template change is in `deploy/nginx-https.conf:44-57`; it must be reviewed and deployed separately. It preserves 12 MiB for other paths and sets 35 MiB only for `/api/repositories/<id>/graph/`.

On a staging host, back up the currently installed Doc-Ver vhost, deploy the matching reviewed source revision, then use the existing guarded installer path (`sudo python3 scripts/install-nginx.py https`). That script checks ownership/collisions, runs `nginx -t`, reloads Nginx and restores its prior file on failure. Validate a maximum valid graph push and controlled 413 response before production rollout. Do not directly edit a shared/unowned vhost or widen the server-wide limit.

For rollback, restore the saved managed vhost from the pre-change backup, run `sudo nginx -t`, and reload Nginx only after the syntax check passes. Rolling back the application without the larger route cap reintroduces the old 12 MiB graph-push failure for supported larger repositories. No database migration is part of this change.

## Deployment and rollback instructions

1. Keep the current changes uncommitted until reviewed. Build from the exact reviewed source revision and retain its full SHA and artifact digests.
2. Deploy application code to staging first. Run Django checks and the complete test suite in the same isolated configuration.
3. On staging only, back up the managed Doc-Ver vhost, apply the route-specific template through the guarded installer, and validate with `nginx -t` before exercising requests.
4. Run storage diagnostics and end-to-end object/history checks with a private staging bucket. Do not use the orphan `--apply` command until its dry-run and backup are reviewed.
5. Accept exact desktop artifacts on native Windows and Linux; include restore, Office edit, keyring and update flows.
6. For source rollback, deploy the previously recorded application revision. There is no migration to reverse. Roll back the proxy template separately as described above; keep in mind the prior proxy cap blocks larger graph requests.
7. Do not publish or start the beta until target environment gates pass and backups have been restored successfully in an isolated drill.

## Final assessment

D04 and D05 are **FIXED** in current source and covered by passing regressions. D03, D02, D01 and D07 are **PARTIALLY FIXED** because the code and isolated tests improved, but the required Linux, live proxy or live storage validation was unavailable. D06 remains a documentation cleanup item.

This Phase 1 work removes the verified source-level failures addressed by the request without changing data models or architecture. It does **not** by itself make Doc-Ver ready for real users: native Linux restore, staging Nginx behavior, live private storage round-trip, recoverable backups and current artifact acceptance must still pass before the controlled beta begins.
