# Hugging Face Bucket storage

Doc-Ver uses a private Hugging Face Storage Bucket for server-side document
objects. Django's existing storage alias remains the boundary used by uploads,
downloads, previews, comparisons, and history. The database and graph remain the
authority for filenames, branches, versions, and access. Bucket objects are
immutable SHA-256 addressed contents stored below stable database owner and
repository identifiers, so account renames do not change paths.

## Configure the backend

Create a **private Storage Bucket** in the Hugging Face account or organization
that owns the service. Do not create a model, dataset, or Space repository.
Install a fine-grained token with read and write access to that bucket. Set these
values only in the private backend environment:

```env
STORAGE_BACKEND=huggingface
HF_TOKEN=<server-only-token>
HF_BUCKET_ID=<namespace>/<bucket-name>
```

The desktop and browser receive only Doc-Ver API credentials. Do not put
`HF_TOKEN` in a desktop build, browser setting, or public environment file. The
`.env.example` contains blank values for local deployment setup.

Install the updated backend dependencies and restart the web and worker
processes. The SDK is `huggingface_hub`; its bucket API uses
`batch_bucket_files`, `download_bucket_files`, bucket metadata, and bucket tree
operations. Batch calls can partially succeed, so retries reuse the same
content-addressed destination and Doc-Ver reads and checks the SHA-256 before
committing database metadata.

## Check connectivity and permissions

Run the diagnostic in the same private environment as Django:

```sh
python manage.py check_hf_storage
```

It checks bucket metadata access and performs an upload, existence check,
download, SHA-256 comparison, and cleanup under `users/_diagnostics/`. Use
`--read-only` to check configuration and bucket access without a write test.
Diagnostic files never use user document paths.

## Migrate current records

Back up the database and current storage first. Keep `FOLIO_GRAPH_STORAGE_DIR`
configured if it contains legacy filesystem objects. To migrate B2 references,
temporarily provide the old B2 credentials as well as the Hugging Face settings;
the B2 adapter is loaded only when all four legacy B2 settings are present.
Then preview and apply:

```sh
python manage.py migrate_object_storage
python manage.py migrate_object_storage --apply
```

The command keeps GraphObject and Version IDs and relationships. It verifies
each object through the target storage before it changes a database reference.
Source B2 objects are retained for rollback. If B2 cannot be read, the affected
repository/object identifiers are reported and their database references stay
unchanged. Resolve access and rerun; the command is resumable.

After migration, confirm the web listing and historical downloads, then retain
the B2 backup until the deployment has been verified. The command does not
delete source B2 objects.

## Operations

```sh
python manage.py cleanup_object_storage             # preview expiry/deletion work
python manage.py cleanup_object_storage --apply      # apply queued cleanup
python manage.py cleanup_object_storage --orphans     # preview old unreferenced bucket objects
```

Orphan deletion is separate and requires `--apply`; it observes a 48-hour grace
period by default and only considers Doc-Ver managed key shapes. Keep normal
database backups: the bucket itself is non-versioned and does not replace Doc-Ver's
database-backed version graph.

## Storage layout

Personal objects use `users/{account_id}/repositories/{repository_id}/objects/{sha256}`.
Organization objects use the corresponding `organizations/{organization_id}/...`
prefix. Avatar, logo, and pending review uploads use separate prefixes under
the same stable owner ID. Clients cannot submit a bucket key; existing Django
authentication and repository permission checks select the database object
before the backend reads it.

References: [Hugging Face Storage Buckets](https://huggingface.co/docs/hub/storage-buckets)
and the [`huggingface_hub` Buckets guide](https://huggingface.co/docs/huggingface_hub/en/guides/buckets).
