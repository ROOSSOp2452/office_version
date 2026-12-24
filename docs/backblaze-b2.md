# Backblaze B2 user storage

Doc-Ver uses a **private B2 bucket** as its primary server object store for
document snapshots, workbook review uploads, profile thumbnails and organization
logos. `DOCVER_STORAGE_BACKEND` defaults to `b2`; the database-backed graph store
is available only when an operator explicitly selects it for a legacy migration.
The backend uses Boto3 and B2's S3-compatible API. Neither the browser nor the
desktop receives B2 credentials, object keys, or signed bucket URLs.

## Storage layout and version history

```text
users/<username>/<account-id>/
  repositories/<repository-uuid>/objects/<upload-uuid>/<sha256>
  uploads/<upload-uuid>/<sha256>           # temporary workbook reviews
  assets/picture/<upload-uuid>/<sha256>
organizations/<slug>/<organization-id>/
  repositories/<repository-uuid>/objects/<upload-uuid>/<sha256>
  assets/logo/<upload-uuid>/<sha256>
```

Usernames are unique, including a case-insensitive database constraint. Unusual
characters are encoded as a single path component. Account IDs prevent a later
account reusing a deleted username from sharing its object namespace. Empty B2
folders are virtual: registration reserves the username in the database, and the
prefix appears in B2 on the first upload.

`main` and feature branches are **database manifests**, not duplicated directories
of file contents. Each manifest maps a logical document path to a checksum.
`GraphObject` has a unique `(repository, digest)` constraint, so branches and file
versions in a repository reuse unchanged bytes. Different owners/repositories do
not share physical keys: copying or transferring a repository cannot make one
user's deletion remove another user's contents. Authorized transfers and username
or organization-slug changes copy verified contents to the new prefix before
switching references, then queue deletion of the old objects.

Every object key is immutable. The returned B2 `VersionId` is stored with the key
and used for reads and permanent deletion. Branch history is application history;
it does not depend on bucket version listing order. Do not apply lifecycle rules
that delete versions still referenced by the database.

Database responsibilities:

| Record | Purpose |
| --- | --- |
| Account / OwnerNamespace | Unique user identity and permissions namespace |
| ManagedRepository / Collaborator / teams | Ownership and explicit access grants |
| RepositoryGraph | Branch heads, immutable commit manifests and parent/merge references |
| CommitMetadata | Trusted uploading user and server receipt time per commit |
| GraphObject | Checksum, size, upload time and private storage reference |
| Version / Snapshot / TrackedFile | Existing file IDs, names, paths, versions and approvals; `blob` references contents |
| PendingUpload | Account-scoped workbook review references, expiring after 24 hours |
| PendingObjectDeletion | Durable cleanup retries after committed deletions |

The branch file API returns stable path IDs, owner/user IDs, uploader IDs, branch,
version count, path/name, size/checksum, upload and modification timestamps, commit
ID and parent references. Author-supplied commit dates are distinct from trusted
server upload timestamps. Legacy history can have an unknown uploader; migration
does not invent one. Renaming a logical document path gives it a different path ID.

## Configure the private bucket

1. Create the private B2 bucket named by `B2_BUCKET_NAME` (the example uses
   `doc-ver`). Use a bucket-scoped application key with permissions
   to read, write, list and delete files and read bucket configuration. The
   configuration helper also needs `listBuckets`. Do not use a master account key.
2. Put the following values in `/opt/docver/config/web.env`, with file access
   restricted to the web service and operators. The application does **not**
   automatically load a repository `.env` or send its settings to the desktop.

   ```dotenv
   DOCVER_STORAGE_BACKEND=b2
   B2_BUCKET_NAME=your-private-bucket
   B2_BUCKET_ID=your-bucket-id
   B2_ENDPOINT_URL=https://s3.your-region.backblazeb2.com
   B2_APPLICATION_KEY_ID=your-application-key-id
   B2_APPLICATION_KEY=your-application-key
   ```

   `B2_BUCKET_NAME` is required by S3; a bucket ID alone is insufficient. The
   example environment keeps the bucket name configured while leaving credentials
   blank. Production startup and storage checks require the real private server
   credentials; no database fallback is selected when B2 is unavailable. To resolve
   a supplied bucket ID and verify its privacy, run from the repository root:

   ```powershell
   .\.venv\Scripts\python.exe scripts/configure-b2.py --env .env
   .\.venv\Scripts\python.exe scripts/configure-b2.py --env .env --apply
   ```

   The helper accepts the previous `keyID`, `b2`, `bucketid`, `bucketendpoint`
   names and writes canonical names with `--apply`. It prints no credentials,
   does not change bucket settings, and leaves the environment unchanged on an
   authentication/validation failure. A 401 requires fixing the application key
   or its bucket access. If a key was placed in `.env.example`, revoke/rotate it;
   removing it from that file does not invalidate existing copies.

3. Install backend requirements and apply database migrations. Keep the old
   `FOLIO_GRAPH_STORAGE_DIR` configured during migration so existing archived
   objects remain readable.

   ```sh
   /opt/docver/worker-venv/bin/pip install -r docker/requirements.backend.txt
   sh scripts/host-manage.sh migrate --noinput
   sh scripts/host-manage.sh check
   sh scripts/host-manage.sh check_b2_storage
   sh scripts/host-manage.sh check_b2_storage --write-test
   ```

   The optional write test uploads, reads and permanently deletes one tiny test
   object. Run management commands with the same private storage environment as
   the web service. The release builder does not need B2 credentials; do not
   include them in images, installer metadata or build arguments.

4. Back up the database **and** existing filesystem archives. Pause writes during
   the initial migration, then preview and apply it:

   ```sh
   sh scripts/host-manage.sh migrate_object_storage
   sh scripts/host-manage.sh migrate_object_storage --apply
   # Optional bounded run:
   sh scripts/host-manage.sh migrate_object_storage --repository 12 --apply
   ```

   Each repository is transactional and the command is resumable. A verified B2
   read-back precedes switching database references and clearing legacy bytes.
   Existing branch-only snapshots are included. Restart Gunicorn with the new
   environment after validation, then verify a real upload, download and clone.
   No production deployment or migration is performed by changing source files.

## Website and API workflows

The desktop's connected **Commit and push** uploads through the existing graph
API. Other authorized users clone the same graph and contents through Doc-Ver.
The website's **Branches and reviews** page can create branches, upload full
documents, download files and commit removals on the selected branch. The
existing merge review detects added/modified/deleted paths, offers conflict
resolution, records two merge parents and checks protected-branch rules.

`GET /api/repositories/<id>/files/?branch=main` returns branch file metadata.
Add `path=Reports/Annual.docx&download=1` to download a file. Both require an
authenticated account with read access. Object keys are never accepted as public
file identifiers.

Authenticated `POST` to the same route accepts form/multipart fields:

| Operation | Fields |
| --- | --- |
| Upload/modify | `action=upload`, `branch`, expected `base` commit ID, `document`, optional `path`, `message` |
| Remove | `action=delete`, `branch`, expected `base`, `path` |
| Create branch | `action=create_branch`, new `branch`, `source`, empty `base` |

Read the branch head before posting. A stale head returns **409** instead of
overwriting another user's change. Session requests require CSRF tokens; desktop
bearer tokens use the existing account/repository permission checks. Merge
operations use the existing `/repositories/<id>/branches/` review workflow.

## Failure, retention and recovery

B2 failures return 503 and do not publish database branch/commit changes. Stored
bytes are checksum-verified on read. A successful object write followed by a
database rollback or process crash can leave an unreferenced object; it never
becomes a visible document. Cleanup is explicit and defaults to preview:

```sh
sh scripts/host-manage.sh cleanup_object_storage
sh scripts/host-manage.sh cleanup_object_storage --apply
sh scripts/host-manage.sh cleanup_object_storage --orphans
sh scripts/host-manage.sh cleanup_object_storage --orphans --apply
```

Schedule routine expired-upload/deletion processing. Orphan reconciliation only
examines Doc-Ver-shaped keys under `users/` and `organizations/`, checks current
database references, and uses a 48-hour grace period (minimum 24 hours). Do not
run cleanup against an old/restored database until its references are reconciled
with storage. Keep transactions shorter than the grace period. Bucket lifecycle
policies and Object Lock may require separate operator management.

Ordinary document/branch removal retains commit history. Explicit permanent
history/account/repository deletion releases unreferenced versions through the
retry queue. Recovery requires both database backups and the B2 versions those
backups reference; a database backup alone cannot recover permanently deleted
objects. B2 is primary storage, not an independent backup.

## Capacity and deployment limits

Existing Office formats, quotas, the 256-branch limit and the 4-MiB graph metadata
limit remain enforced. Unsupported arbitrary file types are not silently accepted.
This integration does not change the existing SQLite database into a distributed
database: writes are serialized, and storage operations occur within protected
transactions. Bound upload sizes, monitor latency and schedule large migrations
in a maintenance window. Higher write concurrency needs a separately tested
database/staging-worker deployment; do not assume B2 alone removes that bottleneck.

References: [Backblaze's Python integration](https://www.backblaze.com/docs/cloud-storage-use-python-to-create-an-application),
[S3-compatible API](https://www.backblaze.com/docs/cloud-storage-s3-compatible-api),
[version-specific deletion](https://www.backblaze.com/apidocs/s3-delete-object).
