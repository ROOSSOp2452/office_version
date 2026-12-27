# Doc-Ver Atomic Restore Validation Report

**Phase:** 2.1, D03 atomic restoration  
**Candidate under test:** Phase 1 source at `06d7100` plus the working changes listed below  
**Validation host:** Windows development machine, Python 3.12, `D:\git\office_version\.venv`  
**Decision:** D03 has a corrected implementation and passing Windows-specific checks, but is **not fully release-qualified** until the native Ubuntu tests pass. No production configuration or storage was accessed.

## Root cause

The previous POSIX implementation moved the existing target to a backup pathname and then linked the restored temp file into the target pathname. Those are two separate namespace operations. Readers could observe the destination missing between them, and process termination after the first operation left the document absent at its original path. The outer `finally` cleanup could also delete a displaced-content temp file after an error.

The prior Windows path used `ReplaceFileW`; the first availability probe observed the destination missing during repeated replacements. That behavior was not accepted as proof of continuous availability. The previous absent-file path also depended on a platform-specific rename behavior rather than a single no-replace create operation.

## Previous implementation

`restore()` verified the snapshot blob’s SHA-256 through `storage.load`, checked the on-disk file against the current branch head, wrote and flushed a temporary file in the destination directory, then dispatched to Windows `ReplaceFileW` or the POSIX rename/link path. It checked hashes after replacement but did not provide an atomic POSIX exchange, did not persist a recovery journal, and could remove recovery bytes from its `finally` block.

## Corrected implementation

`doc_ver/folio/service.py` now:

1. Loads and hash-verifies the historical snapshot before touching the destination.
2. Writes the replacement into a uniquely named hidden file in the destination directory and calls `fsync` on the file.
3. Writes and synchronizes a small recovery journal before changing the destination entry. It records the target basename, expected current digest, desired digest, pending file and recovery file names.
4. Synchronizes the parent directory before the operation.
5. For an existing POSIX target on Linux, synchronizes the existing file and calls libc `renameat2(..., RENAME_EXCHANGE)`. The target and temp names exchange in one kernel operation. Afterward, the uniquely named pending file contains the displaced destination bytes. The code synchronizes the parent directory and checks both the displaced and installed SHA-256 digests, then creates and synchronizes a named recovery hard link. It keeps that recovery link and journal after success because an old writable handle can continue changing the displaced inode.
6. For an existing Windows target, creates a hard-link recovery copy before the replacement. It then opens the same-directory replacement file for delete access and uses `SetFileInformationByHandle(FileRenameInfoEx, FILE_RENAME_FLAG_REPLACE_IF_EXISTS)` for the replacement operation. It synchronizes the parent directory and checks the backup and installed digests. It **retains** the displaced-file hard link and journal after a successful existing-file restore because an external writable handle can still mutate that inode after the hash check. The replacement operation was changed after a direct `ReplaceFileW` availability probe failed.
7. For an absent target, creates a hard link to the destination. Both Windows `CreateHardLinkW` and POSIX `link(2)` fail if another process has already created the name; the operation never intentionally replaces that new destination. The source temp remains until the new directory entry is synchronized and hash-verified.
8. Preserves existing-file metadata before mutation: Linux UID, GID, mode and extended attributes (including POSIX ACL attributes), and the Windows DACL. The Windows replacement remains owned by the local account performing the restore.
9. Rejects Windows remote/removable volumes and known Linux network/shared mount types before mutation. It fails closed when required same-directory hard-link, Linux `renameat2`, or directory-flush behavior is unavailable. It does not fall back to `os.replace`, a two-step rename, or a weaker replacement method.

Journal records include the repository-relative `target`, `expected_current`, `desired`, `pending`, `recovery`, and `recovery_candidates`. Candidate names are relative to the directory containing the journal. On an existing-file restore, a `.folio-recovery-*.pending` hard link and the `.folio-restore-*.journal` remain even after success. On Linux, a crash before the pending name is relabeled can leave the displaced bytes under `.folio-restore-*.pending`; the journal lists both candidate names. On failure, every candidate stays in place. On a successful missing-file restore, the duplicate pending link and journal are removed only after the destination has been synchronized and hash-verified. There is no automatic crash-recovery UI in this change.

After application restart, recovery is manual and non-destructive: stop restore attempts for that repository; enumerate the journal and candidate paths; read the JSON record; compute SHA-256 for the target and every existing candidate; compare those hashes with `expected_current` and `desired`; retain all files while the target matches neither expected state. If the target is `desired`, the restore reached the destination and a recovery candidate may contain the displaced state, including later writes through an old handle. If the target is `expected_current`, replacement did not complete; the pending candidate should hash to `desired`. Do not delete or retry automatically because an uncooperative editor may still hold a writable handle. Existing-file journals remain after normal return so this check is available after success.

Windows inspection:

```powershell
Get-ChildItem -Force -Recurse -Path <repository> -Filter '.folio-restore-*.journal'
Get-Content -Raw -Encoding UTF8 <journal-path> | ConvertFrom-Json
Get-FileHash -Algorithm SHA256 <repository-relative-target-path>,<journal-directory-candidate-path>
```

Ubuntu inspection:

```sh
find <repository> -type f \( -name '.folio-restore-*.journal' -o -name '.folio-restore-*.pending' -o -name '.folio-recovery-*.pending' \) -print
python -m json.tool <journal-path>
sha256sum <repository-relative-target-path> <journal-directory-candidate-path>
```

Keep the application closed while resolving a journal. If no pending journal exists, these commands do not establish that an external editor has no old writable handles.

## Windows behavior and evidence

Windows uses `CreateHardLinkW` for no-replace absent installation and a recovery link for the current destination. Existing replacement uses `SetFileInformationByHandle` with `FileRenameInfoEx` and `FILE_RENAME_FLAG_REPLACE_IF_EXISTS`, not the old `ReplaceFileW` call. File contents are flushed before replacement; parent-directory handles are flushed before and after namespace changes. The implementation propagates API errors and retains the recovery link/journal after existing-file replacement. The structure fields, replace flag and handle-based operation follow Microsoft’s [FILE_RENAME_INFO documentation](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info) and [SetFileInformationByHandle documentation](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle).

Observed focused Windows tests:

- The repeated replacement probe observed the destination continuously present with the handle-based operation.
- A writer that changed the destination before the replacement was detected from the displaced hard-link digest; the code atomically put that concurrent version back at the destination and raised an error.
- A writer injected after the replacement and before verification remained at the target; the previous current bytes remained in the recovery link.
- Process termination injected immediately after the replacement left the target bytes and a recovery copy of the displaced bytes.
- The locked-file test passed with a Windows byte-range lock.
- The Windows ACL-denial test passed after invoking the system `icacls.exe` by absolute path. It applies and removes a temporary deny-delete ACE on its disposable target, verifies replacement fails, then confirms the original bytes after restoring ACL access.
- The Windows ACL-preservation test passed. It grants a disposable explicit read ACE to the Builtin Guests SID before restore and verifies `icacls` reports the ACE on the restored file.

These tests cover the current Windows filesystem and account. They do not qualify Microsoft Office sharing modes, every Windows release, ReFS, SMB, cloud-synced folders or antivirus/filter-driver interactions.

## POSIX behavior and evidence

The POSIX existing-file operation is intentionally limited to native Linux. `renameat2(RENAME_EXCHANGE)` exchanges two same-directory names atomically; there is no intermediate missing target. The displaced file is available under the pending temp name until hash checks and directory synchronization complete. A mismatch is exchanged back when possible, retaining the historical temp copy and returning an error. A concurrent writer during the exchange is detected by checking the target and displaced hashes after the operation.

For a missing destination, hard-link creation is atomic and no-replace. POSIX directory permission, link, or exchange errors leave the original destination and pending recovery bytes available. A successful existing restore also retains a recovery hard link because an already-open writer can continue changing the displaced inode after exchange. Other POSIX operating systems fail closed; this implementation does not assume that all POSIX filesystems provide Linux `renameat2` semantics.

Windows-hosted tests of POSIX helper logic are mocked and are not native Linux evidence. Native Linux tests are prepared in `tests.test_workflow` and must be run on Ubuntu as described below. No Ubuntu, WSL or Docker result is reported as native Linux desktop acceptance.

## Atomicity guarantees

- **Native Linux local filesystem:** the destination entry is continuously present during existing-file replacement if the filesystem implements `renameat2(RENAME_EXCHANGE)` as specified. Unsupported operation/filesystem errors abort without falling back. An absent destination is created with no-replace hard-link semantics.
- **Windows filesystem:** current-machine tests observed continuous destination presence for the handle-based replacement. A same-volume hard-link recovery copy precedes the replacement. If a target that changed before replacement is observed in the recovery link, the implementation restores it to the target and reports the conflict.
- **Both:** replacement temp and recovery entries are in the destination directory, so they are on the same filesystem. The stored document is hash-verified before replacement and the installed/displaced files are checked afterward. History, commit IDs and repository metadata are not rewritten by restore.

Known Windows remote/removable volumes and Linux NFS/CIFS/SMB, FUSE, 9p, virtiofs, vboxsf and similar shared mounts are rejected before writing the temp/journal. Other local Linux filesystems must accept `renameat2(RENAME_EXCHANGE)` and directory `fsync`; Windows must accept same-volume hard links, `FileRenameInfoEx` and directory `FlushFileBuffers`. Any syscall error aborts and leaves candidates. This is not proof that an unrecognized filesystem, filter driver or cloud-sync provider honors atomicity or flush semantics. FAT variants and other unqualified filesystems are not supported.

## Crash durability

The replacement bytes and existing Linux file are flushed before exchange. The recovery journal is written and flushed before any namespace mutation. Parent directory entries are synchronized before and after exchange/link changes. A process killed after the atomic operation leaves either the old target or the new target at the requested name, with the displaced bytes represented by the journal’s pending/recovery candidate. Existing-file restore journals and recovery links remain after success so writable handles that outlive the replacement cannot make their later writes disappear when the backup pathname is removed. The process-kill regression verifies the post-operation state on the current Windows machine.

`fsync` and Windows `FlushFileBuffers` provide the platform’s available flush requests; they cannot guarantee survival of hardware/controller power loss, dishonest storage caches, filesystem bugs, or a remote server that acknowledges writes before durable commit. A successful syscall is not a power-loss test. Recovery journals are retained on unsuccessful paths for manual inspection.

## Concurrent-writer guarantees and limitations

The current-head hash check in `restore()` remains. Linux exchange makes the actual displaced pathname observable and protects a newly arrived different file from silent destruction: its bytes move to the pending name, are hash-checked, and the conflict path attempts to restore those bytes atomically. Windows creates a recovery hard link before the handle-based rename; a mismatching displaced version is restored to the destination, while an edit observed after replacement stays at the target and the old bytes remain recoverable. Successful existing-file restores retain the displaced inode’s recovery link because hard links do not make file contents immutable: an existing writable handle can still modify that inode.

No ordinary filesystem rename can stop an uncooperative process from writing through an already-open file handle after the final hash check. The retained hard link keeps those later writes reachable, but application status cannot report a write that occurs after the final check. Nor can Windows `FileRenameInfoEx` conditionally replace only a target whose file ID still matches a prior observation; if an uncooperative process deletes/recreates the existing path between the recovery-link creation and the atomic rename, the new path may be replaced without its bytes being captured by that earlier link. This exact namespace race cannot be eliminated by a path hash check. The operation is intended for cooperative local editors and advises closing Office documents before restore; it does not claim lossless coordination with a process that deletes/recreates the name at that exact boundary. The absent-target path remains no-replace and will not overwrite a newly created destination.

For an absent destination, no-replace link creation gives a stronger guarantee: a concurrently created target causes failure and is not overwritten.

## Files modified

- `doc_ver/folio/service.py` — atomic platform-specific installation, hard-link/no-replace behavior, file and directory sync, post-operation hashes, recovery journal and conservative cleanup.
- `doc_ver/tests/test_workflow.py` — Windows, mocked POSIX, native-Linux-only and process-interruption regression cases.
- `ATOMIC_RESTORE_VALIDATION_REPORT.md` — this evidence and remaining acceptance record.

No Django setting, schema, dependency, production config, storage object or version-control history format changed.

## Regression tests added

The workflow suite now covers:

1. Existing-file restore with exact SHA-256.
2. Missing-file restore and no-replace creator race.
3. Destination-presence probe around replacement.
4. Concurrent writer before replacement and injected writer after replacement.
5. Locked Windows destination.
6. Windows ACL denial using a temporary deny-delete ACE.
7. POSIX permission and replacement-error injection.
8. Exception injection after atomic exchange/replacement.
9. A child process running the full restore path terminated after the atomic syscall; the parent test process then read the retained journal and verified target and displaced bytes. This proves the on-disk recovery record survives process termination, but does not implement automatic startup recovery.
10. Recovery journal contents and paths.
11. Missing-file temp cleanup after durable, verified installation; retention of existing-file recovery links and journals.
12. Exact-byte DOCX, XLSX and PPTX historical restores.
13. Native Linux-only exchange availability, destination observation, permission-denial, mount rejection, metadata preservation, absent creator race and interruption tests. They skip on Windows and must run on native Ubuntu.

The portable POSIX helper doubles use mocked exchanges on Windows. They are explicitly not Linux atomicity evidence.

## Test results

### Windows focused checks

The handle-based Windows replacement probes passed after implementation: repeated destination availability, concurrent writer before replacement, injected writer after replacement, interrupted-operation recovery, and child-process termination recovery. The locked-file and Windows ACL-denial tests passed.

The final complete suite was run after the final functional source changes and ACL assertion correction with:

```powershell
$env:STORAGE_BACKEND = 'database'
\.venv\Scripts\python.exe scripts\test-all.py
```

Observed final results on this Windows host:

| Suite | Result |
| --- | ---: |
| Builder tests | 4 passed, 0 failed, 0 skipped |
| Django tests | 163 passed, 0 failed, 0 skipped |
| Desktop/workflow unittest discovery | 111 passed, 0 failed, 6 skipped (117 discovered) |
| **Total automated tests** | **278 passed, 0 failed, 6 skipped (284 discovered)** |

The command exited with status 0. Django `check` reported no issues and `makemigrations --check --dry-run` reported no changes. The six skips are native-Linux-only tests (mount-type rejection, Linux metadata preservation, real `renameat2` exchange, non-root directory permission denial, exchange interruption and absent-target link race); none is native Ubuntu evidence. No ACL test was skipped in this final run.

The earlier ACL discrepancy was resolved as follows: an intermediate focused run failed because `icacls.exe` renders the Builtin Guests SID as `BUILTIN\Guests`, while the test asserted the numeric SID string. The ACL was present in the output. The assertion now checks the rendered ACE; the focused Windows ACL-preservation and ACL-denial tests both passed, and the final suite reports six Linux skips, not an ACL skip.

## Native Ubuntu execution commands

Run on a supported **native Ubuntu desktop**, as an ordinary non-root desktop user, from the same reviewed candidate checkout. Do not run against a user repository. The workflow tests create disposable repositories and files. Capture environment details first, then run the focused workflow suite and full suite:

```sh
cd /path/to/office_version
lsb_release -a
uname -a
python3 --version
findmnt -T "$PWD" -o TARGET,SOURCE,FSTYPE,OPTIONS
cd doc_ver
STORAGE_BACKEND=database python3 -m unittest -v tests.test_workflow.Workflow
cd ..
STORAGE_BACKEND=database python3 scripts/test-all.py
```

The focused command must execute (not skip) these native Linux tests:

- `test_linux_native_exchange_keeps_destination_present_and_hashes_exact`
- `test_linux_native_directory_permission_denial_preserves_both_files` (requires non-root)
- `test_linux_remote_mount_is_rejected_before_restore_mutation`
- `test_linux_restore_preserves_mode_owner_group_and_xattrs`
- `test_linux_interruption_after_exchange_leaves_recoverable_displaced_file`
- `test_linux_absent_install_race_never_overwrites_concurrent_creator`
- `test_child_process_termination_after_restore_keeps_journal_and_displaced_bytes`
- Existing/missing end-to-end restore and DOCX/XLSX/PPTX exact-byte workflow tests.

Record Ubuntu release/kernel, filesystem and mount type for the temp repository, whether it is local storage, Python version, command output and exit status. The six named `test_linux_*` methods must execute, not skip; the permission test must execute as a non-root user. Any Linux-native skip or unsupported syscall/filesystem is **BLOCKED/FAIL**, not passed compatibility. Test first on the root filesystem and each supported user data filesystem. Do not substitute:

- **WSL:** useful supplementary syscall tests; Windows-mounted `/mnt/c` semantics do not qualify Ubuntu desktop storage.
- **Docker:** useful isolated service tests; container overlay filesystems do not qualify the host desktop filesystem, Office/editor file sharing or ACL behavior.
- **Windows:** native Windows API results do not establish Linux `renameat2` or Linux directory `fsync` behavior.

## Remaining release blockers

- Native Ubuntu desktop execution of the commands above, including real `renameat2(RENAME_EXCHANGE)`, directory `fsync`, process interruption and permission tests.
- Real Microsoft Office-open file behavior and supported-editor acceptance.
- Native Linux package/keyring acceptance and the existing Nginx, private Hugging Face, backup/restore and current artifact acceptance gates in the Phase 2 report remain open.

D03 is therefore **corrected in source and partially validated on Windows**, but is **not marked fully fixed or beta-cleared** until the required native Ubuntu acceptance evidence is attached.
