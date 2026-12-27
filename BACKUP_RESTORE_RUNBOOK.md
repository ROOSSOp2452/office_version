# Doc-Ver Backup and Isolated Restore Runbook

**Purpose:** produce a consistent, recoverable backup set of the SQLite database and the external objects referenced by that database, plus repository graph/metadata and release/configuration material. This is an operator procedure; it has not been executed against a server in this Phase 2 run. Do not use production credentials in a test environment or delete production objects.

## 1. Scope, ordering and safety

The SQLite database and Hugging Face bucket do not share a transaction. A DB-only backup is incomplete, and copying a live SQLite main file alone can omit committed WAL pages. Use SQLite’s online backup API (which includes committed WAL state) or stop all writers and take a coordinated filesystem snapshot of the complete DB directory. Never remove `-wal`, `-shm`, or journal files to “clean up” a backup.

For an internally consistent operator backup set:

1. Announce the staging/maintenance window and stop writes (web and build/release workers) using the service names actually configured. Verify no independent writer remains.
2. Record candidate source SHA, DB path, bucket identity (non-secret name/namespace only), source timestamp, and current service state. Do not display environment values.
3. Create and integrity-check a SQLite backup using the command below.
4. Export a manifest of every referenced external object and required repository graph/metadata from the backed-up DB. Include storage alias/name/version, digest, size, repository identity, graph references and model counts. Keep the manifest access-controlled because paths and user metadata may be sensitive.
5. Preserve the exact immutable versions referenced by that DB backup in a separate encrypted backup location or provider version-preserving archive. Verify all bytes by SHA-256. Keep object versions; a current key listing alone may not identify the version referenced by the database.
6. Back up release manifests and artifacts needed to verify or recover releases; record each artifact’s declared and computed digest. A repository DB backup is not a substitute for release files.
7. Securely back up required `.env`/deployment configuration and signing material under a separately encrypted, root-only process. Do not include them in ordinary logs or share them with the validation report. Record key identifiers and recovery location, not key bytes.
8. Resume services only after backup capture is complete and verified. Preserve the full backup set under retention policy; do not run orphan cleanup against the live database during the capture.

Record RPO, RTO, backup frequency, retention, encryption/key custody, off-host location, and named operator before the beta. At least one backup set must be restored into an isolated environment before release.

## 2. Safe SQLite backup including WAL

On the Ubuntu host, use the configured database path (example below matches `docs/ubuntu-production.md`). Create a root-only destination and use Python’s SQLite backup API. The script does not print credentials or modify the source DB:

```sh
sudo systemctl stop docver-gunicorn docver-build-worker
sudo install -d -o root -g root -m 0700 /opt/docver/backups
sudo python3 - <<'PY'
import datetime, os, sqlite3
from pathlib import Path
os.umask(0o077)
source_path = Path('/opt/docver/data/database/db.sqlite3')
stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
target = Path('/opt/docver/backups') / f'docver-{stamp}.sqlite3'
assert source_path.is_file(), f'Missing database: {source_path}'
source = sqlite3.connect(f'file:{source_path}?mode=ro', uri=True, timeout=30)
backup = sqlite3.connect(target, timeout=30)
try:
    source.backup(backup)
    result = backup.execute('PRAGMA integrity_check').fetchall()
    assert result == [('ok',)], result
finally:
    backup.close()
    source.close()
print(f'Created and integrity-checked {target}')
PY
sudo sha256sum /opt/docver/backups/docver-*.sqlite3
sudo stat -c '%U:%G %a %s %n' /opt/docver/backups/docver-*.sqlite3
```

If the application cannot be stopped, the SQLite backup API remains the preferred method; capture the exact start/end times and ensure the external object inventory corresponds to the DB snapshot. Do not substitute `cp db.sqlite3` while WAL writes are active. Back up SQLite sidecars only as part of a coordinated cold snapshot after all writers stop and SQLite is cleanly closed; do not copy just one sidecar.

## 3. Referenced objects, graph and metadata

The Django database stores repository graph state and metadata plus object descriptors. Include all referenced `GraphObject` objects, picture/logo objects, and `PendingUpload` descriptors needed by the recovery policy. Include pending deletion records and preserve their target object versions until their state is reconciled. For each referenced descriptor, capture:

- storage alias and exact provider object key/version identity;
- application SHA-256 digest and byte length;
- owning repository/account/organization and all graph/metadata references;
- successful read-back timestamp and computed hash;
- whether the object is referenced by the backup DB (must be yes for this archive set).

Use the authorized storage backend and a read-only/list capability where possible. Do not infer that a key without a visible live reference is safe to delete: the DB snapshot, pending uploads, lagging writes and history may still reference it. Keep object bytes in a separately encrypted, access-controlled archive or supported version-preserving bucket replication. Validate that the archive can recover exact object versions before counting it as a backup.

Repository history and graph manifests are in the DB in this architecture; preserve the complete DB. Export an additional non-secret inventory for recovery evidence: repository IDs/names, branch refs, commit/node counts, object count/size, owner IDs, and relevant organization/permission metadata. This inventory is for comparison, not an independent restore source.

For release recovery, also save release manifest rows and the corresponding immutable artifact bytes, signatures/public keys or key identifiers, source commit and builder/toolchain identifiers. Verify artifact SHA-256. Keep signing private material separate under the secure key backup procedure; never paste it into this runbook or a test report.

## 4. Configuration and signing material

Back up the minimum configuration required to reproduce the service: protected `.env` or service environment file, Django secret, storage namespace/bucket identifiers, allowed hosts/origins, service unit/proxy configuration, and versioned deployment files. Back up signing private keys only if policy authorizes it, encrypted with separately held recovery credentials. Store configuration and key archives root-only, encrypted at rest and off-host. Record file names, archive SHA-256, encryption method/key ID, custodians and restore instructions. Do not print environment values, private key content, or tokens. Never use production credentials in an isolated test; use separate staging credentials.

## 5. Restore into an isolated environment

Requirements: isolated host/network, separate DNS/hostname, private staging bucket or an offline copy of the exact object versions, dedicated test credentials, no route to production services, and a protected copy of the backup set. Do not point restored code at production storage. Ensure email/SMS/build/release side effects are disabled or redirected to test services.

1. Verify the backup-set manifest, encrypted archive signatures/checksums, source SHA and artifact hashes before extraction.
2. Restore configuration with test-only secrets and a staging storage alias. Keep permissions restrictive. Do not restore production signing keys unless the isolated recovery drill explicitly requires them and the secure key custodian controls access.
3. Restore the SQLite file to a new isolated path. Set the restored app’s `DOCVER_SQLITE_PATH` to that path. Run `PRAGMA integrity_check`; expected result is `ok`. Run Django migrations only if the restored DB and source revision require migrations; do not run reverse or fake migrations.
4. Restore exact referenced object versions to the isolated private bucket or map them into a read-only test storage copy. Do not change object bytes. Verify each object’s size and SHA-256 against both descriptor and archive manifest before enabling application reads.
5. Start only isolated services. Run Django `check` and storage diagnostics using test credentials. Verify repository list, owners/organizations, branch refs, commit graph reachability, manifest metadata, pending upload/deletion records and release rows against the inventory.
6. Clone representative disposable repositories, fetch and read historical versions, then restore at least one historical DOCX, XLSX and PPTX. SHA-256 of downloaded/restored bytes must equal the stored descriptor digest and original fixture digest. Open packages with an integrity checker; native Office/LibreOffice open tests are separate evidence.
7. Verify branch switching, merge, revert and stash history on a disposable clone. Confirm no history nodes disappear and metadata/permissions are consistent. Verify release manifest/artifact digests and signature identity without publishing or signing a release.
8. Record elapsed recovery time and every error. The drill passes only if referenced bytes are all readable, graphs/history are intact, hashes match, and the service starts without production connectivity.

## 6. Restore validation record template

For each backup/restore drill, record: environment and isolation proof; operator/time; DB backup file ID and SHA-256; SQLite integrity output; source revision; object manifest count and total bytes; number/hash of referenced objects verified; config archive checksum/key ID (never the secret); repository/branch/commit counts before and after; release manifest/artifact checks; exact-byte DOCX/XLSX/PPTX results; clone/fetch/push/pull/restore results; RTO; exceptions; evidence location; PASS/FAIL/BLOCKED/NOT RUN; remaining action.

## 7. Current Phase 2 status

Environment: Windows development checkout only. No server backup, Hugging Face object archive, isolated restore, release manifest recovery, or signing-material recovery was executed. Status: **BLOCKED / NOT RUN**. No production object was deleted or changed. Beta remains blocked until a complete isolated restore drill passes and its evidence is reviewed.

| Validation item | Intended commands/action | Expected behavior | Actual behavior | Status | Supporting evidence / remaining action |
|---|---|---|---|---|---|
| SQLite consistent backup with WAL | Stop writers; run SQLite `source.backup(backup)` code in section 2; run `PRAGMA integrity_check` and `sha256sum` | Snapshot integrity is `ok`; backup digest recorded; committed WAL content included | Not run; no server DB accessed | BLOCKED | Run on staging and retain restricted DB file plus integrity/hash output. |
| Referenced object inventory and bytes | Export descriptor inventory from backup DB; read each referenced version through authorized backend; compute SHA-256 | Every backup DB reference has an archived readable object with matching size/hash | Not run; no bucket accessed | BLOCKED | Produce protected manifest and archive/replication proof. |
| Graph and repository metadata | Compare repository/branch/commit/node/object counts and references from backup with isolated restore | Counts and reachable heads match; no history nodes missing | Not run | BLOCKED | Export non-secret inventory and compare after restore. |
| Release manifests and artifacts | Preserve DB release rows and artifact bytes; verify manifest and artifact SHA-256/signature identity | Artifacts and release metadata match recorded hashes/keys | Not run | BLOCKED | Retain manifest/digest evidence; do not publish a release. |
| Configuration and signing material | Create encrypted, root-only, off-host archive through approved key-custody process | Required configuration recovers; key identity can be verified without exposing private material | Not run | BLOCKED | Record archive digest, encryption key ID/custodian only. No secrets in report. |
| Isolated restore and integrity | Restore DB and objects under separate host/path and staging-only credentials; `PRAGMA integrity_check`; Django `check` | Service starts isolated; no production connection; DB and objects verify | Not run | BLOCKED | Provide network isolation proof, commands, logs and elapsed RTO. |
| Exact-byte repository history | Clone/fetch and restore representative DOCX/XLSX/PPTX; compare SHA-256 | Branch/history retained and restored bytes match descriptors and originals | Not run | BLOCKED | Attach repository/head identifiers and hashes; native editor checks separately. |
