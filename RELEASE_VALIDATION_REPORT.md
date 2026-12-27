# Doc-Ver Phase 2 Release Validation Report

**Candidate:** `06d7100` (`Fix release blockers across sync and storage`), Windows workspace `D:\git\office_version`  
**Run date:** 2026-12-27 (Asia/Calcutta)  
**Decision:** **NOT BETA-READY.** This report records local evidence and leaves target-environment gates open. Passing the local suite does not close Nginx, native Ubuntu, private storage, recovery, or platform-install acceptance.

## Evidence rules and candidate review

The working tree was clean at start (`git status --short --branch` showed `## fixes-for-prod...origin/fixes-for-prod`). `git diff --stat HEAD^ HEAD` showed 21 changed/added files, 867 insertions and 38 deletions. The full candidate diff was reviewed, with focus on `folio/service.py`, graph request sizing, proxy routing, trusted-client resolution, object lifecycle, deleted-package review, and organization filtering. The commit adds no model migration, dependency, or settings redesign. Existing graph identity calculation is unchanged; graph request encoding changes only the body-size bound.

Root-cause mapping: D01 is addressed in client, Django and the Nginx template; D02 centralizes address resolution and trusts `X-Real-IP` only from a loopback peer; D03 adds OS-specific paths and recovery copies; D04 treats a missing package as an empty side; D05 validates the integer before ORM use; D07 adds database-transaction and reference checks around object lifecycle. D06 remains outside this fix. Tests added for these paths are additive; no assertions or existing tests were removed or loosened in the reviewed diff. The existing test suite remains the principal compatibility evidence for existing local repositories, but it is not a migration/upgrade drill on a user repository.

Review findings / limits:

- The POSIX existing-file implementation renames the current path to a recovery name and then hard-links the restored temp file. These are separate operations, so the target path is briefly absent and a process crash between them is recoverable from the backup but is not an atomic replacement. Native Linux must test this crash window; do not record “atomic replacement passed” based on Windows helper simulations.
- The POSIX path checks hashes and preserves a competing path, but no test in this Windows run exercised an actual concurrent native Windows writer during `ReplaceFileW`. The Windows lock test uses an `msvcrt` byte-range lock; Microsoft Office sharing-mode behavior needs a real Office process acceptance case.
- `transaction.atomic` and `select_for_update` do not make an external bucket operation atomic with SQLite. `select_for_update` is not a row lock on SQLite. Staging must still test reference publication/deletion interleavings and failed transactions; reconcile only from a reviewed preview and verified backup.
- `X-Real-IP` trust is safe only if Gunicorn is loopback-only and Nginx overwrites the header. Confirm both on the staging host. Do not expose the backend port publicly.
- Body-size alignment does not prove memory or temporary-disk capacity. JSON parsing and base64 decoding can create multiple in-memory copies; measure under expected concurrent uploads.

## Local Windows validation

Environment: current Windows development checkout, Python 3.12 virtual environment `.venv`, disposable test databases/storage created by `scripts/test-all.py`. `STORAGE_BACKEND=database` was set for the process so the run used isolated local test storage rather than private Hugging Face configuration. No production credentials or services were accessed. Command executed:

```powershell
$env:STORAGE_BACKEND = 'database'
\.venv\Scripts\python.exe scripts\test-all.py
```

Status below is filled with observed output after the command completes. “Expected” describes the acceptance criterion, not an inferred result.

| Validation item | Test environment | Expected behavior | Actual behavior / evidence | Status | Remaining action |
|---|---|---|---|---|---|
| Full automated suite, Django checks and migration drift | Native Windows, disposable stores | All tests pass; system check clean; no uncommitted migration | `scripts/test-all.py`: 4 builder tests; Django `check` clean; `makemigrations --check --dry-run` no changes; 163 Django tests passed; 97 standalone desktop/document tests passed. Total 264 automated tests. | PASS | Retain output with candidate evidence. |
| Restore over an existing document and exact bytes | Native Windows, workflow tests | Restore replaces the tracked file with historical bytes; SHA-256 equals snapshot hash | Existing workflow tests `test_modify_commit_compare_and_restore` and `test_baseline_and_integrity` passed in the full suite. | PASS | Repeat through GUI against an Office-authored representative document during platform acceptance. |
| Restore a missing document | Native Windows, workflow tests | Missing tracked file is installed; no pre-existing bytes are lost | `test_add_delete_and_restore_absent` passed. This verifies the normal absent-path case, not a concurrent creator race. | PASS | Add/execute Windows creator-race acceptance if claiming this race is closed. |
| Locked file | Native Windows, `msvcrt` lock test | Replacement fails cleanly and original bytes remain | `test_locked_windows_restore_fails_without_losing_current_bytes` passed. It uses a real Windows file handle and byte-range lock; it does not launch Microsoft Office. | PASS (synthetic lock) | Repeat with an Office-open file on target Office/Windows versions. |
| Concurrent modification | Native Windows | A concurrent writer’s bytes are never silently discarded | The checked-in concurrent-creator and permission failure tests call `_replace_existing_posix`; not native Windows concurrency evidence. No direct Windows concurrent writer test identified in reviewed suite. | NOT RUN | Add/execute a deterministic Windows race test and real editor acceptance. |
| Permission failure | Native Windows | Failure is surfaced; recoverable bytes remain | POSIX permission failure is simulated by patching `os.link`, not a native Windows ACL denial. | NOT RUN | Exercise a denied directory replacement under a non-admin Windows account. |
| SHA-256 exact-byte verification | Native Windows unit/workflow tests | Restored bytes hash exactly to committed document digest | Workflow integrity assertion passed; document/history fixtures are byte-compared and digest-checked. | PASS | Preserve test log. |
| Branch switch, merge, revert and stash | Native Windows desktop/workflow suites | Existing history graph and working files remain coherent | Existing workflow, office-branch and desktop tests passed within 97-test suite, including branch/merge/revert/stash cases. | PASS (automated) | Native user-repository upgrade remains out of scope. |
| DOCX, XLSX, PPTX package integrity | Native Windows automated tests | Test fixtures remain valid packages and exact stored bytes survive history paths | Existing document, OPC, Excel, graph and package-review tests passed. No Microsoft Office application was launched. | PASS (automated fixtures) | Open representative real-world files in Office/WPS/LibreOffice during platform acceptance. |
| Nginx config and transfer | Windows checkout only | Nginx accepts config; max valid graph crosses proxy and excess rejects with 413 | Nginx not available/executed on this host; template tests are text assertions only. | NOT RUN | Execute staging checklist. |
| Hugging Face live storage | Windows checkout only | Private bucket read/write/history paths pass integrity and recovery cases | No bucket contacted; no credentials inspected. | NOT RUN | Execute only with private staging bucket and disposable repositories. |
| Backup/restore drill | Windows checkout only | Isolated restore retains DB graph and referenced objects | Not run; no backup set available. | NOT RUN | Run the backup/restore runbook. |

### Local command output summary

The command completed successfully (exit code 0). Builder: **4 passed**. Django system check: **no issues**. Migration drift: **no changes detected**. Django: **163 passed** in 156.144 seconds. Standalone desktop/document: **97 passed** in 205.025 seconds. Total: **264 automated tests passed**. The complete raw console output was produced in the active Windows session; retain/export it with release evidence rather than copying sensitive environment data.

## Linux native acceptance preparation

Run the focused file workflow tests from `doc_ver/` as an unprivileged desktop user, then the complete suite with an isolated backend setting:

```sh
cd /path/to/office_version/doc_ver
python -m unittest tests.test_workflow
cd ..
STORAGE_BACKEND=database python scripts/test-all.py
```

The focused workflow suite includes existing/missing restore, exact digest, POSIX concurrent-creator protection, mocked permission failure and corruption refusal. The mocked permission case is not OS ACL evidence. Add a native denial case on the actual target filesystem by creating a disposable repository beneath a directory not writable by the test user; trigger restore, verify a failure is surfaced and SHA-256 of the original remains available either at the tracked path or recovery path. For atomicity, instrument the POSIX helper around its `os.link(temp, target)` call: in the current implementation the target has already been renamed away at that point. This is expected to expose the current non-atomic interval; record it as FAIL for an atomic-replacement criterion until implementation and native test demonstrate a single atomic visible replacement plus recovery semantics.

A Windows run, WSL run, or Docker container is not native desktop evidence:

- **WSL:** useful for Linux syscall and filesystem behavior in the WSL filesystem. Windows-mounted paths under `/mnt/c` may have different locking, permissions, rename and link semantics. Record distro, kernel, WSL version, and filesystem. Do not call this native Ubuntu desktop acceptance.
- **Docker:** useful for repeatable service/config tests. Container filesystem and process environment do not validate the host desktop, display server, Secret Service/keyring, package manager, file manager integration, or real user ACLs.
- **Native Linux desktop:** required for D03 file restore, real filesystem race/permission behavior, packaged startup, keyring and Office/editor coexistence. Record distro/version, filesystem/mount, kernel, desktop/session, app versions and artifact SHA.

Status: **BLOCKED / NOT RUN** in this Windows environment. Required native cases include existing and missing file, exact hash, writer race, denied-directory failure/recovery, atomic replacement (currently identified as a source-level gap), graph history operations, and DOCX/XLSX/PPTX integrity. The POSIX helper tests on Windows do not close this gate.

## D01/D02 staging and storage acceptance

Follow [STAGING_DEPLOYMENT_CHECKLIST.md](STAGING_DEPLOYMENT_CHECKLIST.md). No live server was accessed or changed. D01/D02 remain **BLOCKED** pending `nginx -t`, max-valid push, both-layer oversize rejection, per-client rate limits, spoofed-header checks, backend network restriction and memory/temp-disk measurements. Hugging Face storage remains **BLOCKED** pending private staging bucket checks in that checklist.

## Release gates

The release decision remains NOT BETA-READY until every P0/P1 acceptance gate in the original audit has attached evidence: native Windows and Linux platform acceptance; D01/D02 through staging Nginx; exact-byte private storage clone/sync/restore; idempotent/referenced-safe reconciliation; and a successful isolated database+object backup restore drill. No beta-ready statement should be inferred from this report’s local unit results.
