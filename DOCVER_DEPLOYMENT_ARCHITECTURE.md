# Doc-Ver — Deployment Architecture

**Date:** 24 December 2026  
**Status:** Current-state assessment and proposed target architecture  
**Host:** Ubuntu EC2 (`ip-172-31-17-9`)  
**Public endpoint:** `https://doc-ver.roosso.website`

## 1. Executive summary

Doc-Ver currently uses a native systemd deployment for Django/Gunicorn and a separate trusted release build worker. Docker is a declared dependency of the build worker, not the observed website hosting mechanism. Production code is configured under `/opt/docver/source`, independently of the original checkout under `/home/ubuntu/office_version`.

The main operational risk is ambiguity about the authoritative checkout, configuration duplication and the lack of an identified repeatable deployment entry point. The security separation between website and builder is valuable and should not be removed merely to simplify deployment. The recommended target is one authoritative production checkout, explicit configuration ownership, automated validation, controlled releases and tested rollback.

This document is based on terminal outputs supplied by the operator. No live server access, repository inspection or changes were performed. Configured service behavior is distinguished from verified runtime behavior throughout.

## 2. Current architecture

```mermaid
flowchart TD
    C[Desktop and web clients] --> P[Public HTTPS endpoint / proxy: verify]
    P --> W[Gunicorn 127.0.0.1:8013]
    S[Production source /opt/docver/source] --> W
    S --> B[release_worker management command]
    E[web.env] --> W
    F[worker.env] --> B
    W --> D[Application data / database]
    B --> D
    B --> K[Docker daemon]
    B --> R[Desktop release artifacts]
    W -. expected download access .-> R
    W -. proposed storage integration .-> H[Hugging Face Bucket]
```

Solid edges describe configured dependencies or expected local data access based on service definitions; dotted edges require verification. Proxy configuration, database engine, storage backend and actual release delivery implementation have not been inspected.

## 3. Server inventory and directory layout

```text
/home/ubuntu/
  office_version/                    # Original Git checkout
    .git/
    .env.example
    doc_ver/
  roosso-portfolio/                  # Separate project; out of scope
/opt/docver/
  source/                            # Configured production checkout
    .git/
    .env.example
    doc_ver/
  source-pre-deploy-20261224/         # Separate checkout; likely backup
    .git/
    .env.example
  config/
    web.env
    worker.env
    builder.env
  worker-venv/                       # Shared Python environment
  secrets/                           # Blocked from website service
  data/
    media/
    internal-history/
    graphs/
    database/
    releases/
    logs/
    work/
    cache/
/etc/systemd/system/
  docver-gunicorn.service
  docver-build-worker.service
```

The data paths are taken from service configuration; their existence, contents and ownership need independent confirmation. Three Doc-Ver Git checkouts and six environment-related files were found: three templates and three service configuration files. The two enabled systemd units also appear under `multi-user.target.wants` through normal enablement links. No containers or Compose projects were listed at the time of inspection. No matching deployment shell scripts or Compose YAML files were found by the supplied search; other deployment mechanisms may exist.

## 4. Why production lives in /opt

Both units specify `ProtectHome=true`, which hides `/home`, `/root` and `/run/user` from the services. Moving their working directories into `/home/ubuntu` would therefore break the existing isolation unless the sandbox configuration were changed. `/opt` is a reasonable location for installed application software. It is not a Linux requirement, but it is consistent with this deployment's security design.

Updating `/home/ubuntu/office_version` does not update `/opt/docver/source`. Restarting Gunicorn after pulling the original checkout may therefore serve old code. Use `/opt/docver/source` as the authoritative production checkout after verifying its remote, branch and ownership. Preserve the original checkout and backup until all unique changes and recovery requirements are accounted for.

## 5. Service architecture

| Property | Website | Release worker |
|---|---|---|
| Unit | docver-gunicorn.service | docver-build-worker.service |
| User/group | docver-web | docver-build |
| Working directory | /opt/docver/source/doc_ver | Same |
| Environment file | /opt/docver/config/web.env | /opt/docver/config/worker.env |
| Python environment | /opt/docver/worker-venv | Same |
| Command | gunicorn doc_ver.wsgi:application | python manage.py release_worker |
| Release writer flag | 0 | 1 |
| Supplementary groups | docver-releases, docver-logs, docver-db | docker, docver-releases, docver-db |
| Restart | on-failure, 5 seconds | on-failure, 10 seconds |
| Docker | Socket explicitly inaccessible | Required service; docker group |
| Stop behavior | Not shown | control-group; 45-second timeout |

### 5.1 Website

Gunicorn binds to loopback port 8013, with one worker, two threads and a 120-second timeout. The supplied ExecStart line was truncated at the access-log option; inspect the complete unit before modifying it. The reverse proxy is expected to terminate HTTPS and forward requests to this listener, but Nginx configuration has not been verified. Check upload size, request timeouts, forwarded headers, CSRF, static files and download authorization against actual requirements. Do not increase worker counts without measuring memory and workload.

### 5.2 Release worker

The unit invokes Django's `release_worker` management command and is described as a trusted sequential build worker. It requires Docker and has Docker group membership. Git safe.directory is set specifically for `/opt/docver/source`. The actual job claiming, concurrency, build commands, retry behavior, container cleanup and artifact publishing need code inspection. An empty `docker ps -a` does not prove that builds never use containers.

### 5.3 Release lifecycle (proposed contract)

```mermaid
sequenceDiagram
    participant U as Authorized operator
    participant W as Django website
    participant D as Job database
    participant B as Release worker
    participant K as Docker builder
    participant R as Release storage
    U->>W: Request release build
    W->>D: Record authorized build request
    B->>D: Claim queued job atomically
    B->>K: Build pinned source revision
    K-->>B: Artifacts and build result
    B->>B: Verify checksums and expected outputs
    B->>R: Publish immutable versioned artifacts
    B->>D: Mark release ready
    U->>W: Request download
    W-->>U: Authorized artifact response
```

This is a recommended lifecycle, not verified implementation. Build only trusted source revisions; prohibit arbitrary user-provided build commands. Publish only complete artifacts, record platform, version, source SHA, checksum and build logs. Keep the previous known-good release until the replacement passes download and installation tests. The operator previously reported a v1.3.3 release directory of approximately 185 MB; this is historical, not a current inventory.

## 6. Security boundaries

Both services use `NoNewPrivileges=true`, `PrivateTmp=true`, `ProtectSystem=strict`, `ProtectHome=true`, `UMask=0007` and `PYTHONDONTWRITEBYTECODE=1`. These reduce accidental writes and access, but do not constitute a complete security audit.

| Resource | Website sandbox | Worker sandbox |
|---|---|---|
| media, internal-history, graphs | Write exceptions | No listed write exception |
| database | Write exception | Write exception |
| releases | No listed write exception | Write exception |
| logs | No listed write exception | Write exception |
| work, cache | Explicitly inaccessible | Write exceptions |
| secrets | Explicitly inaccessible | No explicit block shown |
| Docker socket | Explicitly inaccessible | Docker group membership |
| source and venv | Read-only under strict protection | Read-only under strict protection |

Actual access also depends on filesystem permissions, ACLs, mount behavior and application logic. The release writer flag is an application-level control whose enforcement must be inspected. Docker daemon access is effectively root-equivalent on a typical rootful installation; systemd sandboxing does not eliminate this risk. Consider a dedicated build host or isolated/rootless builder after compatibility testing. Never expose the Docker socket to the web process. Restrict build requests, secrets, artifact signing keys and outbound network access. Avoid recursive chmod 777 or broad ownership changes.

## 7. Configuration architecture

### 7.1 Current files

- `web.env`: explicitly loaded by Gunicorn.
- `worker.env`: explicitly loaded by the build worker.
- `builder.env`: exists, but its consumer is not yet identified.
- `.env.example`: templates in each checkout; not proof of runtime configuration.

Systemd loads EnvironmentFile at process startup. Editing a file requires restarting its consumers; daemon-reload is needed for changed unit definitions, not ordinary environment-file edits. Django may also load configuration internally, which must be checked in settings and startup code.

### 7.2 Proposed configuration ownership

```text
/opt/docver/config/
  common.env     # Only settings genuinely required by both services
  web.env        # Website-only settings and credentials
  worker.env     # Worker-only settings and credentials
  builder.env    # Retain only if a verified consumer requires it
```

Use common.env only after comparing variable names and semantics. Do not automatically share all secrets. A bucket credential should be available only to services that need bucket access, preferably with least-privilege permissions. Use root-controlled configuration files (for example mode 0600 where systemd alone reads them); if a builder reads a file directly, grant narrowly scoped access. Keep templates in Git and actual secrets outside Git. Do not print secret values in logs or deployment output.

Example proposed systemd drop-in for the website:

```ini
[Service]
EnvironmentFile=
EnvironmentFile=/opt/docver/config/common.env
EnvironmentFile=/opt/docver/config/web.env
```

The worker would load common.env followed by worker.env. Later files override earlier duplicate assignments. Resetting the existing list avoids accidental duplicate file loading. Validate all required settings before applying; this is not an instruction to change the live units immediately.

## 8. Document storage and synchronization

The operator intends to migrate from Backblaze B2 to Hugging Face Buckets. The prior local round-trip regression tests passed for generated DOCX, XLSX and PPTX with database storage, but live B2 verification was blocked by HTTP 401 and the originally rejected workbook was unavailable. Hugging Face storage has not been verified in production.

### 8.1 Recommended data model

Separate the logical document path from its physical object key. Keep repository identity, branch or revision, relative path, version, checksum, size, authorization and storage locator in the application metadata. Store immutable document bytes in the bucket. A suggested key format is `repositories/<repo-id>/objects/<sha256>`; the exact format must fit existing versioning and deduplication semantics. Bucket prefixes are not real local directories.

```mermaid
sequenceDiagram
    participant D as Desktop workspace
    participant A as Authenticated Django API
    participant M as Metadata database
    participant H as Private bucket
    D->>A: Upload file bytes and relative path
    A->>A: Authorize and validate package
    A->>H: Write immutable object
    A->>M: Commit version and path metadata
    A-->>D: Confirm revision and checksum
    D->>A: Pull or clone manifest
    A-->>D: Authorized file content
    D->>D: Write actual local file atomically
```

Web clients should use the same metadata and authorized content endpoints. Show the actual filename, folder structure and document preview rather than exposing a raw storage URL. A desktop clone/pull must materialize real files, not URL shortcuts. Internal signed URLs may be used as a transport optimization only if supported and authorized. Bucket credentials must never be shipped in desktop executables or browser code.

### 8.2 Migration procedure

1. Inspect existing storage adapter, environment variable names, version metadata and all read/write consumers.
2. Verify Hugging Face's supported API, authentication, endpoint, object operations, quotas and compatibility with the chosen client. Do not assume full AWS S3 compatibility solely from the existence of S3 credentials.
3. Create a restricted test credential and perform write/read/checksum/delete tests using an isolated prefix.
4. Inventory existing objects and metadata; take consistent database and storage backups. Preserve original object identifiers or maintain a verified mapping.
5. Copy objects without deleting originals. Verify sizes and cryptographic checksums; account for missing or corrupt objects.
6. Pause writes or implement a tested dual-write/catch-up strategy before cutover. Update the required service configurations and restart affected processes.
7. Verify desktop upload, clone, pull, commit history, web preview, download, authorization, rename/delete behavior and concurrent edits with real office files.
8. Keep the old backend recoverable until acceptance and reconciliation are complete. Rollback must account for new writes made after cutover.

Handle partial uploads, path traversal, filename collisions, case sensitivity, offline edits, version conflicts and failed metadata transactions. Never mark a version committed before its bytes are durable. Use idempotency keys and orphan-object reconciliation where appropriate. Preserve original file bytes; do not silently reserialize office documents.

## 9. Recommended deployment workflow

```mermaid
flowchart TD
    A[Developer commits and pushes] --> B[CI tests and dependency checks]
    B --> C[Staging with production-like configuration]
    C --> D[Approve immutable Git SHA]
    D --> E[Acquire deployment lock and preflight]
    E --> F[Backup and drain build jobs]
    F --> G[Install tested code and dependencies]
    G --> H[Apply compatible migrations and static assets]
    H --> I[Restart affected services]
    I --> J{Health and smoke tests pass?}
    J -->|Yes| K[Record deployment and resume jobs]
    J -->|No| L[Controlled rollback or recovery]
```

### 9.1 CI and staging gates

Run Django checks, migration drift checks, unit/integration tests, authorization tests, office byte round-trip tests and build tests. Pin dependencies and build images; scan dependencies and artifacts. Use a separate staging database and storage namespace. Verify real desktop clients against staging, including download integrity and conflict handling. Do not deploy unreviewed code or use production secrets in untrusted CI jobs.

### 9.2 Production runbook

- Select an approved commit SHA, verify remote and clean worktree, and record current SHA, dependencies and configuration version.
- Acquire a deployment lock to prevent concurrent deployments; check disk, memory, service health, permissions, database and storage access.
- Drain or safely stop the release worker before changing shared code or virtual environment. Plan a maintenance window if the web service must stop.
- Back up the database consistently using engine-appropriate tooling; preserve relevant configuration and persistent data. Test recovery beforehand.
- Prepare dependencies in a fresh versioned virtual environment where practical; avoid mutating the live shared venv while services are running.
- Run Django checks and migration plan using the correct production settings and a controlled service identity. Apply migrations only after reviewing compatibility and backup readiness. Run collectstatic if required by actual settings.
- Switch to the approved code and dependencies, reload systemd only if units changed, restart affected services, and verify application-level health.
- Resume the worker, record deployment result and keep the previous known-good release available.

A future `deploy.sh` should implement these stages with explicit errors, locking, redacted logs and safe failure handling. It does not currently exist in the observed search results. Do not run a blind `git pull && pip install && migrate && restart` sequence as a production deployment strategy.

## 10. Rollback and disaster recovery

Record source SHA, dependency lock or environment identifier, configuration revision, migration state and artifact version for each deployment. Code rollback is safe only if the database schema and data remain compatible. Prefer backward-compatible expand/contract migrations. If a destructive migration has occurred, use a reviewed recovery plan rather than automatically restoring a database and losing new writes. Restore configuration and dependencies together with code. Restart services and repeat smoke tests. Maintain off-host encrypted backups and test restores. Define RPO/RTO with the operator; no targets have been supplied.

## 11. Operational commands (read-only unless marked)

```bash
# Actual service state and configured paths
systemctl is-active docver-gunicorn docver-build-worker docker
systemctl show docver-gunicorn docver-build-worker \
  -p User -p Group -p WorkingDirectory -p EnvironmentFiles -p ActiveState
systemctl cat --no-pager docver-gunicorn docver-build-worker

# Source revisions and uncommitted changes
for d in /home/ubuntu/office_version /opt/docver/source /opt/docver/source-pre-deploy-20261224; do
  echo "$d"
  git -C "$d" log -1 --format='%h %ci %s'
  git -C "$d" status --short
done

# Environment variable names only
for f in /opt/docver/config/*.env; do
  echo "$f"
  awk -F= '/^[A-Za-z_][A-Za-z0-9_]*=/{print $1}' "$f"
done

# Locate builder.env references without printing matching lines
 grep -Rl --exclude-dir=.git 'builder\.env' /opt/docver/source /etc/systemd/system 2>/dev/null

# Resources, permissions and logs
ls -ld /opt/docver/{source,config,worker-venv,data}
df -h /opt/docver
free -h
ss -ltnp | grep ':8013'
journalctl -u docver-gunicorn -n 100 --no-pager
journalctl -u docver-build-worker -n 100 --no-pager
docker ps -a
curl -sS -o /dev/null -w '%{http_code}\n' https://doc-ver.roosso.website/
```

Run with appropriate privileges; redact credentials, remote URLs containing tokens, personal data and sensitive log contents before sharing. If Git reports unsafe ownership, use the authorized repository owner rather than globally disabling Git safety checks. An HTTP response alone is not proof of healthy storage or synchronization.

Controlled state-changing commands, only after preflight and during an approved maintenance window:

```bash
# Only if systemd unit definitions changed:
sudo systemctl daemon-reload
# Restart only affected services; drain build jobs first:
sudo systemctl restart docver-gunicorn
sudo systemctl restart docver-build-worker
```

## 12. Monitoring and troubleshooting

| Symptom | First checks | Likely area |
|---|---|---|
| Old code after deployment | Compare Git SHA and service WorkingDirectory | Wrong checkout |
| 502 from public endpoint | Gunicorn status, listener 8013, proxy logs | Service or proxy |
| Permission denied | Service user, groups, path traversal permissions, sandbox | Filesystem isolation |
| Storage 401/403 | Credential scope, endpoint, actual environment consumer | Authentication/config |
| Upload works but clone fails | Version manifest, object existence, checksum, authorization | Sync/storage |
| Build stuck | Worker logs, job state, Docker health, disk space | Build pipeline |
| Release download fails | Artifact existence, checksum, read permissions, route | Publishing |
| Disk pressure | Release retention, build cache, logs, database growth | Capacity |

Monitor service restarts, HTTP errors and latency, build queue age, build failure rate, disk/inodes, memory, database health, storage error rate and end-to-end sync checks. Use structured logs with correlation IDs and redact secrets. Configure alerts and retention based on measured workload; no existing monitoring setup was verified.

## 13. Prioritized implementation plan

| Priority | Action | Acceptance criteria |
|---|---|---|
| P0 | Inventory live services, Git revisions, environment consumers, DB and proxy | Authoritative architecture recorded; no unknown active checkout |
| P0 | Protect and test backups | Restore test succeeds; recovery steps documented |
| P0 | Validate bucket migration | Real desktop/web round-trip and history checks pass |
| P1 | Consolidate shared configuration selectively | No conflicting shared values; service isolation retained |
| P1 | Create deployment automation and CI gates | Approved SHA deploys repeatably; failures stop safely |
| P1 | Implement release and database rollback procedures | Staging rollback exercise succeeds |
| P2 | Archive redundant checkout and old backups | No unique changes or runtime references lost |
| P2 | Improve build isolation and monitoring | Docker exposure reviewed; alerts and retention tested |

## 14. Final target and acceptance checklist

The target retains native systemd, `/opt/docver/source` as the authoritative checkout, separate web/build identities, persistent data outside code, explicit configuration ownership and a trusted build pipeline. Docker Compose is optional, not a prerequisite. A future operator command such as `cd /opt/docver/source && sudo ./deploy.sh <approved-sha>` should be available only after the script is implemented, reviewed and tested.

- [ ] Production checkout, branch and remote verified.
- [ ] Both service states and complete ExecStart commands verified.
- [ ] Reverse proxy and TLS configuration verified.
- [ ] Database engine, location and recovery procedure verified.
- [ ] builder.env consumer identified.
- [ ] Configuration ownership and permissions audited.
- [ ] Hugging Face Bucket API and credentials tested.
- [ ] Actual office files synchronized and downloaded byte-identically.
- [ ] Desktop release build, publish and download tested.
- [ ] Deployment and rollback tested in staging.
- [ ] Redundant repositories archived only after verification.
- [ ] Monitoring and backup retention documented.

## 15. Evidence limitations and decisions

Confirmed evidence: supplied find output, Docker/Compose listing, enabled systemd unit names, working directories, environment-file references and service definitions. Not confirmed: actual service health, complete Gunicorn command, Nginx configuration, database engine, Git commit differences, builder.env usage, actual Docker build lifecycle, bucket compatibility, current storage contents and CI/deployment implementation. The proposed configuration split, immutable object key layout, staging gates and deployment script are design recommendations, not existing features. No server changes, deletions, credential reads or live tests were performed.
