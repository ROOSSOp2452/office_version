# Doc-Ver — Project Analysis and Technical Reference

Analysis date: **2026-12-19**. Repository: `D:\git\office_version`. Analyzed revision: **`551886e`** (`Implement unified WineHQ 11 desktop builder with ICU validation`). The working tree was clean when analysis began. This report changes no application code, migrations, deployment configuration, or production records.

Doc-Ver has a substantial working implementation and useful regression coverage, but **production acceptance is incomplete**. The host/container boundary is deliberately asymmetric: Django, Gunicorn, Nginx and the trusted release worker run on Ubuntu; Docker packages desktop applications only. The most consequential findings are inconsistent request-size limits, proxy-wide throttling, a Windows-only restore path in the Linux-capable desktop, and unhandled preview/input errors. See section 7 for evidence and verification requirements.

## Table of contents

1. [Project overview](#1-project-overview)
2. [Project architecture](#2-project-architecture)
3. [Complete application flow](#3-complete-application-flow)
4. [Docker architecture and deployment flow](#4-docker-architecture-and-deployment-flow)
5. [Database analysis](#5-database-analysis)
6. [API and route reference](#6-api-and-route-reference)
7. [Defects and bug analysis](#7-defects-and-bug-analysis)
8. [Security analysis](#8-security-analysis)
9. [Performance and scalability](#9-performance-and-scalability)
10. [Code quality and maintainability](#10-code-quality-and-maintainability)
11. [Testing and quality assurance](#11-testing-and-quality-assurance)
12. [DevOps and production readiness](#12-devops-and-production-readiness)
13. [Execution and troubleshooting guide](#13-execution-and-troubleshooting-guide)
14. [Overall assessment](#14-overall-assessment)
15. [Prioritized improvement roadmap](#15-prioritized-improvement-roadmap)
16. [Executive summary](#16-executive-summary)
17. [Complete tracked inventory](#appendix-a-complete-tracked-repository-inventory)
18. [Declared model field catalog](#appendix-b-declared-model-field-catalog)

### Scope, evidence, and limitations

The review inventories all **385 tracked files**, decodes **362 text files**, and successfully parses **163 Python files**. It examines source, routes, models, migrations, templates, browser scripts, dependency declarations, packaging, host deployment, tests and documentation. Appendix A lists every tracked path; Appendix B records every application model's declared fields and constraints. Core workflows received direct code inspection; structural scanning of a file does not mean every line or vendored library received a security audit. Binary fonts/images/icons were inventoried, not reverse engineered. Ignored virtual environments, build output, logs and database files are not application source; private environment files, credential stores and private signing material were not inspected or copied into this report.

Evidence notation `path:line` refers to the analyzed revision. Short module paths beginning `folio/`, `user/`, `releases/`, or `website/` are relative to `doc_ver/`; other paths are relative to the repository root. “Confirmed” means a deterministic code/configuration inconsistency or an observed isolated reproduction; it does not imply reproduction on production. “Suspected” means a plausible failure mechanism requiring further verification. Runtime measurements below are test results, not capacity benchmarks. No production server was contacted, restarted, deployed to, or modified. No Docker image was built. No native Linux or real Office UI acceptance was performed. Dependency compatibility was checked locally; CVE coverage and upstream package availability were not established.

History was cross-checked with `git log` and the tracked validation records. `docs/unified-builder-validation.md:1` is the latest builder validation record; `docs/sqlite-deployment-validation.md:1` supersedes PostgreSQL deployment guidance; `docs/validation.md` preserves older results and contains now-stale key/Compose statements. The current implementation, not those older statements, determines this report.

## 1. Project overview

### Purpose and business use cases

Doc-Ver provides local-first version control for Office documents. Users edit original files in Microsoft Office, WPS or another compatible editor, review semantic changes, commit snapshots, manage branches, restore history, and collaborate through a web service. It is not a real-time coauthoring engine or a replacement for Office rendering. Supported package extensions are DOCX, XLSX, XLSM and PPTX (`doc_ver/folio/office_names.py:1`, `doc_ver/user/packages.py:13`). Macro-enabled spreadsheet parts are preserved; the application does not execute macros.

Business capabilities inferred from implemented workflows include offline history, selective acceptance of edits, team access management, shared repositories, review before merging, bounded storage, account recovery/deletion, and self-hosted release distribution. There is no billing/subscription implementation or external build/storage SaaS requirement.

| Capability | Status | Implementation and limits |
|---|---|---|
| Local tracking, baseline, commit/history, rename detection | Implemented | `folio/service.py:55`, `:123`, `:201`; full-package snapshots with semantic change records |
| Branch checkout, comparison, merge, revert, stash/discard | Implemented | `folio/branches.py:83`, `:109`, `:153`; `folio/working_copy.py:34`, `:57`, `:74`; clean-working-copy and stale-review guards |
| Word logical-text and Excel cell selection | Implemented with limits | `folio/line_staging.py:11`, `folio/excel.py:270`; structural/unsupported changes can require whole-package acceptance |
| Word/slide visual previews | Partial by design | `folio/word_preview.py:14`, `folio/office_view.py:27`; structural approximation, not native Office page/slide fidelity |
| Excel formulas | Saved-value preview only | `folio/excel.py:481`; no formula recalculation engine |
| Partial PowerPoint element staging | Missing | Whole-document handling and supported merge resolution exist; see `docs/format-comparison.md` |
| Accounts and contact changes | Implemented | Registration, username/email/mobile login, password reset, contact verification, pictures, deactivation and 30-day deletion recovery |
| Organizations, teams, invitations, transfer and protected branches | Implemented | `user/collaboration.py`, `user/permissions.py`; centralized role checks and audit records |
| Desktop authentication and graph sync | Implemented | Browser consent, rotating credentials, fetch/pull/push, optimistic branch heads and idempotent repository publication |
| Legacy per-file working-copy sync | Supported compatibility path | `user/api.py:19`, `folio/remote.py:134`; overlaps graph sync intentionally |
| Windows installer / Linux ZIP release pipeline | Implemented, target runtime unverified here | Git export, Docker/Wine/native Linux packaging, host worker, controlled publication |
| Desktop update checks/downloads | Implemented | `folio/updates.py`; established signature verification and integrity checks; installation is user-directed |
| Automated backup scheduling, monitoring alerts and CI runner | Missing from tracked deployment | Runbooks and test scripts exist; no checked-in CI workflow or backup timer |

### Technology stack

Versions below are **repository pins**, not claims about current upstream availability. The analyzed virtualenv uses Python 3.12.0; the builder targets Ubuntu Python 3.12.3 and Windows Python 3.13.5 under WineHQ 11.

| Area | Repository choice | Source |
|---|---|---|
| Web framework | Django 6.1.3; DRF 3.18.3 used for token request parsing/decorators | `doc_ver/requirements.txt`, `docker/requirements.backend.txt` |
| Web server | Gunicorn 23.0.0, host Nginx | backend requirements; `deploy/docver-gunicorn.service:13` |
| Database | SQLite; server WAL, IMMEDIATE transactions, 30-second busy timeout | `doc_ver/doc_ver/settings.py:112`; desktop has a separate SQLite store |
| Desktop | PySide6 6.12.0, watchdog 7.1.1, keyring 25.7.0 | desktop requirements |
| Documents | python-docx 1.2.0, openpyxl 3.1.5, python-pptx 1.0.2, lxml 6.1.3, Pillow 13.0.0 | requirements and format modules |
| Packaging | PyInstaller 6.22.3, Inno Setup 6.7.4, Ubuntu 24.04 AMD64, WineHQ 11, ICU 74.2 | `docker/Dockerfile`, `desktop/build.spec`, `desktop/installer.iss` |
| Security integration | cryptography 46.0.3; OS keyring; Django sessions/password validators | requirements, `folio/session.py`, `folio/updates.py` |
| Browser presentation | Django templates, local dashboard CSS/JS, vanilla JS sparse spreadsheet grid | `doc_ver/templates`, `doc_ver/user/static/user/excel.js` |

The application is beyond a prototype: it includes migrations, permissions, quotas, reconciliation, rollback safeguards and 162 existing automated tests. However, broad functionality should not be confused with completed production qualification.

## 2. Project architecture

### Directory map

```text
office_version/
  .env.example, .gitignore, .dockerignore, README.md
  deploy/             host Gunicorn, Nginx and certificate-renewal configuration
  desktop/            PyInstaller spec, Inno Setup wizard, icons, public update key
  docker/             unified build image, entrypoint, ICU/toolchain validation, locks
  scripts/            provisioning, build/release commands, validation scripts
  docs/               operational runbooks and dated implementation/validation history
  doc_ver/
    manage.py          web management entry point
    launch.py          desktop entry point
    doc_ver/           web settings, URL assembly, WSGI/ASGI
    folio/             shared history/document engine plus desktop UI/settings
    user/              identity, repositories, collaboration, sync, authorization
    releases/          build queue, publication, downloads, management commands
    website/           public pages, contact inquiries, SEO
    templates/         dashboard, account, repository, release and public pages
    static/            dashboard vendor/theme assets
    tests/             desktop/document/native acceptance helpers
    packaging_hooks/   desktop Django bundling hook
```

Appendix A is the complete file-level structure. `.venv/`, `build_work/`, caches, databases, media and release storage are ignored working artifacts. Application code and migration history are explicitly retained by `.gitignore`.

### Components and dependencies

```mermaid
flowchart LR
    Editor[Office or WPS] --> Files[Local working documents]
    Files --> Watch[watchdog and periodic scan]
    Watch --> Desktop[PySide6 desktop]
    Desktop --> Engine[folio services and document processors]
    Engine --> LocalDB[(Local history SQLite)]
    Engine --> Blobs[Local snapshot objects]
    Desktop --> Keyring[OS credential store]
    Desktop -->|HTTPS bearer APIs| Nginx[Host Nginx]
    Browser[Browser] -->|HTTPS forms and pages| Nginx
    Nginx -->|loopback 8013| Web[Django and Gunicorn]
    Web --> User[user service and permission layer]
    User --> Engine
    Web --> Release[release service]
    User --> DB[(Shared host SQLite WAL)]
    Release --> DB
    User --> Private[Private graph archive]
    Web --> Mail[SMTP and optional SMS gateway]
    Worker[Trusted host release worker] --> DB
    Worker --> Docker[Ephemeral Docker builder]
    Docker --> Artifacts[Host release artifacts]
    Worker --> Artifacts
    Nginx -->|authorized internal redirect| Artifacts
```

| Module group | Responsibility and key dependencies |
|---|---|
| `folio/models.py`, `service.py`, `storage.py` | Repository/commit/snapshot model, scanning, recording and local content-addressed object store |
| `folio/branches.py`, `working_copy.py`, `merging.py`, `graph_format.py` | DAG history, checkout/merge/revert/stash, package merging and interoperable graph representation |
| `folio/documents.py`, `office_diff.py`, `comparison.py`, `word_structure.py`, `powerpoint.py`, `excel.py`, `line_staging.py` | Format processing, semantic alignment, selective package rewrites and safe unsupported-change boundaries |
| `folio/window.py`, `actions.py`, `diff_*`, `*_view.py`, `word_preview.py`, `desktop_style.py` | Qt widgets, review selection, background jobs and preview rendering |
| `folio/settings.py`, `configuration.py`, `onboarding.py`, `integration.py` | Local profile selection, preferences, first-run setup and opt-in OS URI/menu integration |
| `folio/session.py`, `remote.py`, `graph_sync.py`, `updates.py` | Browser authentication, token storage, HTTP transport, remote history and verified update downloads |
| `user/accounts.py`, `forms.py`, `validation.py`, `pictures.py`, `sms.py`, `namespaces.py` | Identity lifecycle, throttling, input checks, thumbnails and shared owner namespaces |
| `user/repositories.py`, `permissions.py`, `collaboration.py` | Quotas, ownership, visibility, membership, invitation and protected-branch rules |
| `user/repo_views.py`, `copies.py`, `reviews.py`, `graph.py`, `api.py`, `collaboration_views.py` | HTML/API adapters, Office upload/review and two sync interfaces |
| `user/object_store.py`, `upload_handlers.py`, `activity.py`, `context_processors.py` | Private archive lifecycle, upload limits, dashboard data and navigation |
| `releases/services.py`, `worker.py`, `views.py` | Release state transitions, sequential Docker jobs, validation/publication and authorized downloads |
| `website/*` | Landing/about/contact, robots/sitemap, public metadata; `website/releases.py` is a compatibility re-export |
| `scripts/*`, `deploy/*`, `docker/*`, `desktop/*` | Host provisioning, immutable build inputs, packaging and operator lifecycle |

The web application is a modular monolith with service functions and thin-to-moderate view adapters; most endpoints are ordinary Django views, not DRF viewsets. The desktop embeds Django ORM without running the web server. Shared model inheritance connects server repositories to `folio.Repository` and web versions to `folio.Snapshot`; this reuses schema but couples server concepts to desktop naming. Imports between repositories, graph accounting and collaboration are often delayed inside functions to avoid circular imports.

There is no message broker, Celery, Redis, WebSocket service, external database container, or JavaScript SPA build system in the tracked architecture. Background work consists of Qt/executor jobs, filesystem observers, a polling release worker, and operator-scheduled maintenance. SMTP and optional HTTPS SMS are the primary outbound business integrations. External package registries are used during image/environment preparation, not during offline release jobs.

## 3. Complete application flow

### Startup and shutdown

**Web:** systemd loads `web.env`; Gunicorn imports `doc_ver.wsgi`; Django initializes installed apps, storage aliases, URL routes and middleware. The custom account middleware restricts inactive/deletion-pending accounts and sets each user's timezone. Provisioning runs migrations and collectstatic before service start; Gunicorn itself does not migrate. Nginx terminates TLS and serves static files. On shutdown systemd/Gunicorn manage request workers; database commit boundaries protect completed transactions, not external filesystem operations.

**Desktop:** `doc_ver/launch.py:5` selects `folio.settings`, initializes Django, creates QApplication and acquires a per-store `QLockFile`. A second URI invocation forwards supported `docver://`/legacy links through a user-scoped local socket. The owning instance applies local migrations, creates the window, starts the Qt event loop and offers onboarding. Profile storage uses `DOCVER_HOME`, compatible legacy locations, Windows local application data or Linux XDG data directories. `folio/window.py:855` stops its timer and observer, joins the observer and waits for its main executor to finish. Long in-flight work can therefore delay exit; this was not benchmarked.

```mermaid
flowchart TD
    Start[Launch desktop] --> Settings[Resolve profile and initialize Django]
    Settings --> Lock{Acquire store lock?}
    Lock -->|No| Forward[Forward supported URI or show existing-instance message]
    Lock -->|Yes| Migrate[Apply local migrations]
    Migrate --> Window[Create UI and local URI listener]
    Window --> Scan[Initial scan and filesystem observer]
    Scan --> Loop[Qt loop and background tasks]
    Loop -->|Close| Stop[Stop timer and observer]
    Stop --> Wait[Join observer and wait for jobs]
    Wait --> Exit[Process exit releases store lock]
```

### Registration, browser login and authorization

Registration validates username namespace, unique email/mobile, password complexity and confirmation (`user/forms.py:27`). It creates an account and redirects to login; registration does not require initial contact ownership verification. Login accepts username, email or normalized mobile through `IdentifierBackend`; identifier and IP windows throttle attempts. Successful login can reactivate a deactivated account or send a pending-deletion user to recovery. Redirect targets are checked for same-host safety. Password changes invalidate credentials through the password-dependent session hash; explicit revoke also advances a session epoch and removes credentials (`user/accounts.py:91`).

Role precedence is `read < triage < write < maintain < admin`; personal owner and organization owner/admin resolve to repository admin. Active members can inherit organization defaults and team grants; internal visibility grants member read access. Anonymous users may read public web repositories, while desktop graph APIs still require a bearer account. Maintain permits repository metadata/history management; admin controls access and visibility; write permits content changes; triage permits merge approval/rejection. Protected-branch rules add allowed-pusher/merger lists, direct-push restrictions, approval counts, self-approval policy and deletion protection (`user/permissions.py:72`).

```mermaid
sequenceDiagram
    participant D as Desktop
    participant K as OS keyring
    participant B as Browser
    participant W as Django
    participant DB as Server SQLite
    D->>D: Start temporary loopback listener and consent parameters
    D->>B: Open sign-in and authorize URL
    B->>W: Login then GET consent
    B->>W: CSRF-protected POST authorization
    W->>DB: Store short-lived authorization session
    W-->>B: Redirect to loopback callback
    B->>D: Return one-time code and state
    D->>W: POST token exchange
    W->>DB: Consume code and create rotating token state
    W-->>D: Access token, refresh token, expiry, identity
    D->>K: Save refresh credential
    D->>W: Bearer-authenticated API requests
    D->>W: Refresh or revoke when requested
```

The implementation uses established PKCE and signature/integrity mechanisms. This report reviews their integration and lifecycle, not their mathematical security. Browser consent codes expire after two minutes; access tokens after 15 minutes; refresh sessions after 30 days, extended on rotation (`user/desktop_auth.py:24`, `:77`). Credentials are stored in Windows Credential Manager or the Linux Secret Service backend, not repository state files.

### HTTP request lifecycle

Nginx checks host/location/body limits and forwards dynamic traffic to loopback Gunicorn. Django's middleware applies security, session, common, CSRF, authentication, account-state, messages and framing behavior. URL dispatch selects a view; views validate forms or JSON, call permissions/services, and use ORM transactions. HTML views return templates/messages/redirects; APIs return JSON or document bytes. Typical API failures are 400 validation, 401 credentials, 403 permissions, 404 absent/hidden resources, 409 stale head, and 405 method mismatch. Not every exception is normalized; section 7 records observed gaps. Nginx can reject requests before application validation.

### Local editing and commit

`monitor.inventory` walks supported files, ignores Office locks/hidden names and excludes symlink/junction directories. Two inventories separated by 0.45 seconds establish a quiet window. A post-parse inventory catches concurrent saves. The UI debounces events and also scans periodically (`folio/monitor.py:17`, `:32`; `folio/window.py:590`). Changed packages are hashed, parsed and stored. Review selections may include whole files, Word logical lines or supported spreadsheet changes. Commit rechecks the review signature, checks limits, writes commit/snapshot/change rows and advances the branch atomically. Unselected working edits remain pending. Blob creation precedes database commit, so orphan-object cleanup is a separate concern.

```mermaid
flowchart TD
    Edit[External editor saves document] --> Event[Observer event or periodic scan]
    Event --> Quiet{Inventory stable?}
    Quiet -->|No| Retry[Retry later]
    Retry --> Event
    Quiet -->|Yes| Parse[Hash and compare Office package]
    Parse --> Recheck{Inventory unchanged?}
    Recheck -->|No| Retry
    Recheck -->|Yes| Review[Show semantic changes]
    Review --> Select[Choose files or supported elements]
    Select --> Validate[Rescan and validate expected selection and quota]
    Validate --> Commit[Transaction creates history and advances branch]
    Commit --> Pending[Unselected edits remain pending]
```

### Upload, storage and Excel review

Uploads are restricted by the custom handler and package validator: one uploaded file, 10 MiB package limit, allowed Office names, at most 4,096 ZIP entries and 64 MiB expanded bytes, duplicate/path checks, CRC checking, and expected content-type/root relationships (`user/upload_handlers.py:5`, `user/packages.py:28`). XML parsing disables entity resolution/network access and rejects DOCTYPE. These are format checks, not malware scanning.

Non-Excel web uploads create a database-backed `Version`. Excel uploads first store a base64 draft in the server session, render a sparse review, then recheck the reviewed head and selected indices before committing selected changes (`user/repo_views.py:132`). The original upload is not rewritten for the user; omitted changes can be reviewed by reuploading. Stored versions retain original package bytes. Graph objects may additionally be archived privately after transaction commit; archive failure logs an error and leaves the database copy intact. Deletions of archived objects are queued in `PendingObjectDeletion` and retried by the purge command.

```mermaid
sequenceDiagram
    participant B as Browser
    participant V as Upload view
    participant S as Repository service
    participant DB as SQLite
    participant F as Private graph storage
    B->>V: CSRF-protected multipart document
    V->>V: Size and OOXML validation
    alt Spreadsheet
        V->>DB: Save session draft with expected base
        V-->>B: Review cells and changes
        B->>V: Draft token and selected indices
        V->>V: Recheck draft and head, build selected package
    end
    V->>S: Commit document
    S->>DB: Lock transaction, check access/quota/base, save version
    S->>DB: Update graph and activity
    DB-->>S: Commit
    S->>F: Archive graph object after commit if configured
    V-->>B: Redirect to repository
```

### Remote synchronization and merge review

Publish derives a repeatable publication UUID, creates/reuses the remote repository and pushes local branches. Fetch retrieves graph metadata, verifies identities and objects, and imports parent-first commits. Pull materializes a fast-forward only after working-copy checks. Divergence requires an explicit merge; it is not silently overwritten. Push sends missing nodes and base64 objects together with the expected branch head. The server validates access, branch rules, ancestry, package contents, byte quotas and graph metadata, then advances the head in a transaction. A stale base returns 409 (`folio/graph_sync.py:173`; `user/graph.py:180`).

```mermaid
sequenceDiagram
    participant D as Desktop
    participant G as Graph endpoint
    participant DB as Host SQLite
    D->>G: GET graph with bearer credential
    G->>DB: Authorize and reconcile graph
    G-->>D: refs and nodes
    D->>G: GET missing object bytes
    D->>D: Import history and calculate ahead/behind
    alt Remote fast-forward and clean working copy
        D->>D: Materialize files and advance local branch
    else Divergent histories
        D->>D: Request explicit merge and conflict review
    end
    D->>G: POST branch, base, head, nodes, objects
    G->>DB: Transaction and expected-head check
    alt Stale head
        G-->>D: 409 conflict
    else Valid push
        G->>DB: Persist objects/history, check quotas, advance refs
        G-->>D: Updated refs and nodes
    end
```

Merge reviews capture both branch heads. Approval records bind to those heads. The service chooses a single common merge base; multiple bases require manual integration. Independent supported document edits can merge automatically; conflicts need side/element choices. Merge rechecks heads and protections and records two parents. Whole-document restore is a new working change locally; web restore creates a new version. See D03 and D04 for restore/preview defects.

```mermaid
flowchart LR
    Branches[Choose source and target] --> Review[Open review with captured heads]
    Review --> Plan[Find common base and compare]
    Plan --> Conflict{Conflicts?}
    Conflict -->|Yes| Resolve[Choose supported elements or whole versions]
    Conflict -->|No| Approve[Collect required approvals]
    Resolve --> Approve
    Approve --> Check[Recheck heads and branch policy]
    Check --> Merge[Record two-parent merge and move target]
```

### Collaboration, deletion and updates

Organization/team/repository actions enter a shared dispatcher and transactional service layer. Invitations are scoped to the intended account email and expiry; transfers check destination ownership/quota before acceptance. Account suspension refuses to orphan an organization without another owner. Permanent deletion first marks a 30-day recovery period, revokes sessions, then relies on an external schedule invoking `purge_expired_accounts`. The current host bootstrap does not install that schedule.

```mermaid
flowchart TD
    Invite[Manager creates invitation or transfer] --> Pending[Pending token and notification]
    Pending --> Decision{Recipient response before expiry?}
    Decision -->|Accept| Checks[Verify recipient, scope, role and quota]
    Checks --> Apply[Apply membership or ownership and audit]
    Decision -->|Decline or expire| Closed[Close invitation]
    Delete[Account requests deletion] --> Revoke[Revoke sessions and set 30-day deadline]
    Revoke --> Recover{Recovery before deadline?}
    Recover -->|Yes| Active[Cancel request and reactivate]
    Recover -->|No| Purge[Scheduled purge removes records and retries archived deletions]
```

Desktop updates request the platform's latest manifest, validate metadata/signature with the bundled public key, download with size/integrity checks and offer the artifact to the user. Running binaries are not replaced in place. “Rollback release” changes server publication selection; it is not an automatic database rollback or guarantee of desktop downgrade.

### Error handling, logging and asynchronous boundaries

The desktop reports job exceptions in status/dialogs and logs stack traces to its profile `folio.log`. The web security logger `django.security.folio` emits audit messages; model audit records support account/repository/release history. Gunicorn logs to the journal, Nginx to configured access/error files, and builders to per-job files. No centralized metrics, alert routing or log retention policy is installed by this repository. Post-commit archive callbacks are synchronous callbacks in the request process, not a durable asynchronous job queue. Release jobs are durable database records processed sequentially by a separate worker.

## 4. Docker architecture and deployment flow

### What is and is not containerized

There is **one Dockerfile and no tracked Docker Compose configuration**. `docker-compose.yml` and backend/platform-specific Dockerfiles were removed in the historical architecture change (`docs/build-architecture-changes.md`). Consequently `docker compose up/down`, database service names, inter-container web networks, published application ports and container restart policies do not apply. Builders expose no port and never serve requests.

```mermaid
flowchart TB
    Internet[Browser and desktop HTTPS] -->|443| N[Nginx on Ubuntu host]
    Internet -->|80 redirect or ACME| N
    N -->|127.0.0.1:8013| G[Gunicorn: one worker, two threads]
    G --> SQL[(Host SQLite database plus WAL and SHM)]
    W[Host worker: docver-build] --> SQL
    W -->|Docker daemon| C[Ephemeral build container]
    Git[Reviewed Git commit] -->|allowlisted export| Source[Job source directory]
    Source -->|read-only /source| C
    Cache[Per-platform cache] <-->|/cache| C
    C -->|/output| Stage[Job staging output]
    Stage -->|validate and import| W
    W --> Releases[Persistent release directory]
    W --> Logs[Persistent job logs]
    N -->|internal X-Accel-Redirect| Releases
    C -. no network or database connection .-> Isolation[No Docker socket or signer mount]
```

### Image construction and layers

`scripts/prepare-builder.py:26` requires a full source commit, verified `ubuntu:24.04@sha256:...`, fixed APT snapshot, installer versions and installer digests. It reads the build context from that commit, fingerprints inputs and all nine declared context files, reuses an image with the same fingerprint, and tags it `docver-builder:<full_commit>`. A job captures the immutable image ID/digest; worker verification checks the tag still resolves to that ID.

| Stage | Contents and purpose |
|---|---|
| `base` | Operator-selected Ubuntu digest, CA certificate bootstrap using base APT sources, then fixed Ubuntu snapshot URLs |
| `runtime` | Linux Python environment, WineHQ 11 AMD64/i386, Xvfb and Qt runtime libraries, Windows Python 3.13.5, Inno Setup 6.7.4; desktop dependencies installed separately in both runtimes |
| `icu-build` | MinGW/native compiler tooling builds ICU compatibility runtime; compiler stage is discarded |
| `final` | Copies ICU runtime and validation tools; validates copied Wine prefix as UID/GID 65532, then installs entrypoint; final image default user is root, overridden by the worker at execution |

Downloads of the Wine repository key and installers are checked against declared identity/digests. Python packages are pinned and installed with binary wheels, `--no-deps` and `pip check`; wheel hashes are not locked. The bootstrap APT source and WineHQ repository are external inputs, so fingerprint reuse is not proof of bit-for-bit reproducibility. No measured image size is available.

### Container lifecycle, security and resources

```mermaid
flowchart TD
    Queue[Administrator queues build] --> Claim[Worker claims queued job]
    Claim --> Preflight[Validate source, immutable image, free disk and configured key match]
    Preflight --> Export[Export reviewed desktop source only]
    Export --> Run[Run named non-root container with network disabled]
    Run --> Platform{BUILD_PLATFORM}
    Platform -->|windows| Wine[Copy Wine prefix; Xvfb; Windows Python; PyInstaller; Inno Setup]
    Platform -->|linux| Native[Linux Python; PyInstaller directory bundle; ZIP]
    Wine --> Inspect[Validate artifact and architecture]
    Native --> Inspect
    Run -->|cancel or timeout| Fail[Stop container and record cancelled or failed]
    Inspect --> Import[Import artifact and reset acceptance record]
    Import --> Success[Mark succeeded]
    Success --> Clean[Remove container and job staging]
    Fail --> Clean
    Clean --> Next[Poll next operation or job]
```

`releases/worker.py:135` launches `docker run` with `--pull=never`, `--platform=linux/amd64`, `--network=none`, `--cap-drop=ALL`, `no-new-privileges`, `--pids-limit=512`, configured CPU/RAM/swap limits and the worker's numeric UID/GID. Source is read-only; output/cache are writable. There is no signer, environment-secret file, database or Docker socket mount. Root filesystem is writable for the disposable prefix/build work. The worker itself belongs to the Docker group and is highly trusted; container restrictions do not remove that host privilege.

| Parameter | Code default | Example deployment | Operational meaning |
|---|---|---|---|
| CPU | 1 | 0.75 | Docker CPU quota |
| Memory | `1g` | `1g` | Container memory limit |
| Memory+swap | `4g` | `4g` | Total allowance, not 4 GiB extra swap |
| Build timeout | 3,600 s | 14,400 s | Worker deadline |
| Free disk minimum | 8 GiB | 12 GiB | Preflight threshold; not measured peak usage |
| Process limit | 512 | 512 | Builder process cap |
| Queue concurrency | 1 per host | 1 | `fcntl` lock and sequential worker loop |

No Docker `HEALTHCHECK` or restart policy is specified: these are finite jobs monitored by subprocess exit, polling and deadline. systemd restarts web/worker on failure (5/10 seconds). A worker restart marks interrupted operations failed, removes abandoned containers, marks interrupted builds failed, and requires explicit retry. Cleanup failure prevents starting another job until the container is manageable. This is safer than silently reusing interrupted output but requires operator attention.

### Persistence, environment and publication

| Host path | Owner/use | Persistence |
|---|---|---|
| `/opt/docver/data/database/db.sqlite3` | Web/worker shared group | Authoritative accounts, repository bytes, queue and publication state; include WAL consistency in backups |
| `/opt/docver/data/graphs` | Private web archive | Back up with database; graph aliases must remain available |
| `/opt/docver/data/media`, `internal-history` | Web application data | Not publicly browseable; preserve with application backup |
| `/opt/docver/data/releases` | Worker writes, web/Nginx reads | Artifacts, checksums, manifests, previous draft artifact history |
| `/opt/docver/data/logs` | Worker output | Per-job logs; web serves only bounded tails |
| `/opt/docver/data/work/<job>` | Worker staging | Removed after jobs/recovery; not a durable release location |
| `/opt/docver/data/cache/<platform>` | Worker build cache | Persistent, replaceable only under controlled maintenance |
| `/opt/docver/config/web.env`, `worker.env` | Restricted host environment | Separate public-service and signing/build capability |
| `/opt/docver/secrets` | Worker signer | Private; separate protected recovery copy required |

Environment is loaded by systemd/shell wrappers, **not automatically by Django from `.env`**. Relevant groups are Django host/HTTPS settings; SQLite/static/media/internal/archive paths; SMTP/SMS; source/image/server build identity; release/signing paths; and resource/retention limits. Containers receive only version, source commit, public server origin, platform, packaging and path controls. `.env.example` deliberately leaves required operator-verified build inputs unset. Secret values must never be copied into build arguments or logs.

Windows output is `Doc-Ver-Setup.exe`; Linux output is `DocVer-linux-x64.zip`. Linux jobs normalize packaging to `onedir` (`releases/services.py:52`). The worker validates executable/archive structure and optional outer Windows signing, preserves a prior draft artifact, imports via temporary file/replace and records metadata. Stable publication requires recorded native acceptance for every artifact; **alpha/beta publication does not have that acceptance gate** (`releases/services.py`, `publish`). Publication and deletion requested by the web are worker operations. The web checks database publication status and returns `X-Accel-Redirect`; Nginx's `internal` alias serves bytes. Running `runserver` alone will return the download headers but does not implement Nginx's internal artifact serving.

## 5. Database analysis

### Storage model and ERD

The server and desktop use separate databases and settings. On the server, all installed apps share one SQLite file. On desktop, only `folio` is installed. Application model declarations, relationships, nullability, choices, defaults and constraints are cataloged in Appendix B; Django auth/contenttypes/sessions/admin migrations add framework tables.

```mermaid
erDiagram
    Account ||--o{ ManagedRepository : personal_owner
    Organization ||--o{ ManagedRepository : organization_owner
    Repository ||--o| ManagedRepository : inherited_parent
    Repository ||--o{ TrackedFile : tracks
    TrackedFile ||--o{ Snapshot : versions
    Snapshot ||--o| Version : web_bytes
    Repository ||--o{ Commit : history
    Commit ||--o{ CommitFile : manifest
    Snapshot o|--o{ CommitFile : content
    TrackedFile ||--o{ CommitFile : identity
    CommitFile ||--o{ DocumentChange : semantic_delta
    Repository ||--o{ Branch : branches
    Commit o|--o{ Branch : head
    Repository ||--o{ Stash : pending_changes
    ManagedRepository ||--o| RepositoryGraph : remote_DAG
    ManagedRepository ||--o{ GraphObject : object_bytes
    ManagedRepository ||--o{ Collaborator : direct_grant
    Account ||--o{ Collaborator : receives
    Organization ||--o{ OrganizationMembership : members
    Account ||--o{ OrganizationMembership : belongs
    Organization ||--o{ OrganizationTeam : teams
    OrganizationTeam ||--o{ TeamMembership : members
    Account ||--o{ TeamMembership : belongs
    OrganizationTeam ||--o{ TeamRepositoryPermission : grants
    ManagedRepository ||--o{ TeamRepositoryPermission : receives
    ManagedRepository ||--o{ BranchProtectionRule : protects
    ManagedRepository ||--o{ MergeRequest : reviews
    MergeRequest ||--o{ MergeApproval : approvals
    Account ||--o{ MergeApproval : approves
    Account ||--o{ DesktopSession : credentials
    Account ||--o{ DesktopToken : legacy_credentials
    Account ||--o| DeletionRequest : pending_deletion
    ApplicationRelease ||--o{ ReleaseArtifact : artifacts
    ApplicationRelease ||--o{ BuildJob : builds
    ApplicationRelease o|--o{ ReleaseOperation : operations
    ReleaseArtifact ||--o{ DownloadLog : downloads
```

This ERD shows principal relationships. Additional cataloged entities are contact challenges/throttle windows, repository visits, activity/audit/notifications, shared owner namespaces, organization/repository invitations/transfers, deferred archive deletions, deleted-account markers, contact inquiries and release activity. Commit first/merge-parent links form a DAG; remote graph nodes/refs and stash manifests are JSON rather than normalized per-node tables. `ManagedRepository` has exactly one personal or organization owner; the ERD's owner links are conditional.

### Integrity, indexing and migrations

Important constraints include case-insensitive username/email and organization slug uniqueness, unique namespace ownership, owner/name and organization/name repository uniqueness, exactly one repository owner, organization-only internal visibility, unique membership/team/repository grants, unique repository/path and commit/file pairs, unique graph digest per repository, one latest release per channel, latest-implies-published, one artifact per release/platform/architecture, and one queued/running job per release/platform. Snapshot digests, commit wire keys, expiry timestamps, job status and audit creation time have explicit indexes; FK columns receive Django indexes. `Activity` has an actor/created composite index.

Folio migrations retain **both 0006 author histories** and merge at 0007. `folio/migration_operations.py:9` guards column creation for the historical paths. User migrations progress through 0011 (owner namespace reservation); releases through 0003 (worker operations/update key); website has 0001. Do not delete, squash casually, fake or regenerate this migration history. Existing tests exercise both folio upgrade paths. The current migration drift check reports no changes.

### Transactions and query efficiency

The server uses WAL, `transaction_mode=IMMEDIATE`, a 30-second timeout and secure deletion. SQLite still has **one writer at a time**. `select_for_update()` expresses locking intent but does not provide PostgreSQL row locks on SQLite; correctness here relies on the configured SQLite transaction mode and transactional constraints. Graph endpoints wrap even GET/reconciliation in transactions (`user/graph.py:265`), and review views do likewise. This can serialize ostensibly read-oriented work.

Quota checks lock owner/repository and account for both ordinary versions and branch-only graph objects (`user/repositories.py:145`, `user/graph.py:64`). History retains bytes after working deletion. Defaults are 10 repositories/account, 10 MiB per logical file history, 20 MiB/repository and 200 MiB/personal owner; organization defaults are 100 repositories, 100 members and 2 GiB, stored per organization.

Positive query practices include selected related objects, deferred `Version.data` on history pages, aggregate storage totals, bulk change creation and bounded recent-activity slices. Risks include per-repository role queries, full graph JSON reads/writes, repeated branch quota traversal, no pagination in several list views, full session traversal on revoke, and BLOB-heavy SQLite backups. No SQL query-plan benchmark or production cardinality was available; these are estimated bottlenecks.

Filesystem and database transactions are not one atomic unit. Snapshot blobs may outlive rolled-back commits; archive writes run after commit; artifact file replacement and metadata commit can diverge after a crash. Recovery tests and reconciliation tooling should explicitly cover these boundaries. Do not infer corruption from their existence alone.

### Backup and recovery

The runbook includes SQLite's online backup API and an integrity check (`docs/ubuntu-production.md:325`); copying only the live main database file can omit committed WAL content. A recovery set must include the database, private graph/media/internal storage, release artifacts, configuration and separately protected signer backups. Desktop recovery requires both profile history/objects and working folders; neither substitutes for the other.

No scheduled backup or restore drill is implemented in the tracked setup. Define retention, off-host storage, recovery point/time objectives and a restore test. Freeze relevant writers for a coordinated database/filesystem checkpoint or use a documented consistent snapshot process. Restore into a separate environment first; validate foreign keys, object availability, permissions, published artifact integrity and application login/sync before cutover. Release rollback is only publication-pointer rollback, not schema/data recovery.

## 6. API and route reference

### Conventions

All routes are relative to the configured origin and retain trailing slashes where shown. `id`, `pk`, `repo_id`, `org_id`, `file_id`, `version_id` are integer path converters; graph keys are digest strings. “Session+CSRF” means a browser session and a CSRF token on unsafe methods. “Bearer” means a desktop access credential; legacy sync also accepts repository-scoped credentials. “Read” includes public anonymous web access where the view uses `repositories.access` without `login_required`. All listed application routes are implemented unless a limitation is explicitly stated.

There is no OpenAPI specification, API version prefix or uniform serializer/error envelope. JSON errors usually have `error`; framework/proxy failures may be HTML. Do not assume HEAD works everywhere: `require_safe` permits GET/HEAD, while `require_http_methods(["GET", "POST"])` excludes HEAD. Unrestricted Django function views may accept methods beyond the intended read use; the browser route table labels those accordingly.

### JSON/binary APIs

| URL | Methods | Purpose | Authentication / permission | Request and validation | Response | Errors / status | Evidence |
|---|---|---|---|---|---|---|---|
| `/api/desktop/token/` | POST; DRF OPTIONS | Exchange, refresh, revoke | No session needed; valid grant credential required | `grant_type`, `code`, `verifier` or `refresh_token`; expiry, account state and one-time/rotating credential checks | `access_token`, `refresh_token`, `expires_in`, `username`, `email`; revoke: `revoked` | 400 unknown grant/parser errors, 401 invalid/expired, 405; implemented | `user/desktop_auth.py:77` |
| `/api/desktop/repositories/` | GET | List accessible repos/organizations | Bearer, active account | None | `repositories[]`, `organizations[]` with role, namespace and API/settings URLs | 401; implemented | `user/graph.py:266`, `collaboration_views.py:40` |
| `/api/desktop/repositories/` | POST | Create/recover publication | Bearer; owner/org create permission | Form `name`, `description`, `public`, `visibility`, `organization`, optional UUID `publish_key`; form/namespace/quota validation | `repository` id; 201 new, 200 recovered | 400, 401, 403/404; implemented | `user/graph.py:275` |
| `/api/repositories/<pk>/graph/` | GET | Fetch branch DAG | Bearer; read | Optional `object=<digest>` | `refs`, `nodes`; object variant returns exact octet-stream bytes | 401, 403, 404; invalid stored object may yield 400; implemented | `user/graph.py:266` |
| `/api/repositories/<pk>/graph/` | POST | Push graph | Bearer; write and branch policy | JSON `branch`, `base`, `head`, parent-first `nodes`, base64 `objects`; 34 MiB body, 4 MiB graph metadata, max 256 branches, package/quota/ancestry checks | Updated `refs`, `nodes` | 400, 401, 403, 404, 409; proxy may return 413 (D01) | `user/graph.py:180`, `:295` |
| `/api/repositories/<pk>/graph/` | POST | Rename/delete branch | Bearer; write and branch rules | JSON `operation=rename|delete`, `branch`, expected `base`; `target` for rename; main cannot be renamed/deleted; names constrained | Updated graph | 400, 401, 403, 404, 409 | `user/graph.py:302` |
| `/api/repositories/<pk>/` | GET | Legacy version manifest | Bearer desktop or valid one-hour repo credential; read | Repository id | `repository`, `name`, `versions[]`: pk, file name/status, hash, size, creation, message, approved | 401 or 403; implemented compatibility path | `user/api.py:19` |
| `/api/repositories/<pk>/` | POST | Legacy document upload/removal | Same credentials; write and branch rules | Multipart `document`, `folder`, `message`, `base`; or `action=remove`, `name`, `base`; base is ASCII digits <=19 chars; package/quota checks | `version`, `hash` or `removed:true` | 400, 401, 403, 409 | `user/api.py:35` |
| `/api/repositories/<pk>/versions/<version_id>/` | GET; POST explicitly rejected | Download exact legacy version | Same credentials; read | Version must belong to accessible repo | Attachment bytes | 401, 403, POST 405 | `user/api.py:19` |
| `/api/collaboration/` | GET, POST | List accessible repos/orgs/invitations/notifications; global actions | Active bearer or session; CSRF reapplied for session | GET without scope; POST object/form with action fields below; global user search is forbidden | Listing or action result | 400, 401, 403, 404, 409 | `user/collaboration_views.py:168` |
| `/api/organizations/<org_id>/` | GET, POST | Scoped org data and actions | Active bearer/session; org access, management for sensitive actions | Optional `q` (<=150 chars) requires manager; action-specific fields | Org metadata, role, repos, permitted members/teams/invitations/audit; search `users[]` capped at 20 | 400, 401, 403, 404, 409 | same adapter, `:178` |
| `/api/repositories/<repo_id>/access/` | GET, POST | Repo permissions and collaboration changes | Active bearer/session; repo read; admin for sensitive lists/search/actions | Optional manager search `q`; action-specific fields | id, namespace, role, visibility; admin gets collaborators/invitations/teams/protection | 400, 401, 403, 404, 409 | same adapter, `:210` |
| `/api/releases/latest/` | GET, HEAD | Platform/channel update metadata | Public; only published latest artifact | `platform=windows|linux` required; `architecture=x64`, `channel=stable|beta|alpha` | Signed manifest payload: version/platform/architecture/download_url/filename/file_size/sha256/release_notes/mandatory_update/packaging/created_at/signature | 404 unsupported/unavailable; no-store; implemented | `releases/views.py:66` |

Graph nodes contain message, description, timezone-aware ISO date, zero-to-two parents, a path-to-object manifest and optional author name/email. Expected-head concurrency control is mandatory. Graph object bytes are scoped to the repository even when identical hashes occur elsewhere. Credentials and signatures are deliberately not shown in examples.

### Collaboration action contracts

These actions use the three collaboration API URLs or their HTML dashboard equivalents. Context determines organization/repository scope. Validation errors become 400, permission failures 403, missing resources 404 and integrity/conflict failures 409 in the API. Form posts on the dashboards use messages and redirects instead. Every mutation runs inside `transaction.atomic` (`user/collaboration_views.py:69`, `:184`).

| Action | Principal fields | Required authority / result |
|---|---|---|
| `repository.save` | name, description, visibility/public, organization | Creator or maintain; visibility change admin; `{id}` |
| `repository.delete` | repository context | Admin; `{ok}` |
| `organization.save` | name, slug, email, description, website, visibility, default_permission, members_can_create | Active creator or org manager; `{id}` |
| `organization.delete` / `organization.transfer` | org context; transfer account | Owner-level service checks; `{ok}` |
| `member.save` / `organization.leave` | account, role; leave uses current actor | Org membership policy, last-owner protection; `{ok}` |
| `invitation.create` | identifier, role, org/repo context | Authorized manager; `{token,status}` |
| `invitation.respond` | kind, token, response | Intended recipient or authorized cancellation path; expiry/status validation; `{status,token}` |
| `team.save` / `team.delete` | team id; name, slug, description, visibility | Org manager; `{id}` or `{ok}` |
| `team.member` | team, account, remove, maintainer | Org manager or authorized team maintainer; `{ok}` |
| `team.access` | team, role, repository context | Repo access management and same-org constraints; `{ok}` |
| `collaborator.save` | account, role | Repo manager; `{ok}` |
| `repository.transfer` | destination, organization boolean | Ownership/transfer service checks; `{token}` |
| `protection.save` / `protection.delete` | rule id, pattern, policy flags, approval minimum, allowed actor lists | Repo admin; `{ok}` |
| `notification.read` | notification | Only current account's matching notification; `{ok}` even if no row matched |

### Browser and download routes

All mutation forms use Django CSRF middleware. In the table, “read view” means the implementation has no explicit method decorator; it is not an assertion that other methods return 405. Authentication redirects typically use 302; unauthorized content is hidden or denied with 404/403. Form validation normally rerenders HTML or redirects with messages rather than returning a JSON error.

| URL | Methods / purpose | Access | Parameters, validation and response |
|---|---|---|---|
| `/` | GET/HEAD landing | Public | Latest stable version, HTML |
| `/about/` | GET/HEAD about | Public | HTML |
| `/contact/` | GET/POST inquiry | Public+CSRF | full_name, email, mobile_number, subject, inquiry_type, message; form limits and honeypot `website`; HTML/302, 429 throttle; D02 |
| `/welcome/` | Framework redirect | Public | Permanent redirect to `/` |
| `/robots.txt` | GET/HEAD | Public | Text robots policy |
| `/sitemap.xml` | Django sitemap view | Public | XML public routes |
| `/register/` | GET/POST registration | Public+CSRF | username, email, mobile, password1/password2, optional safe next; form validation, HTML/302 |
| `/login/` | GET/POST login | Public+CSRF | identifier/password/remember, safe next; HTML/302, generic failure; D02 |
| `/logout/` | POST; Django OPTIONS | Session+CSRF | Ends browser session, redirect |
| `/password/forgot/` | GET/POST reset request | Public+CSRF | email; framework reset workflow, HTML/302 |
| `/password/sent/` | Framework GET/HEAD | Public | Generic reset-sent HTML |
| `/password/reset/<uidb64>/<token>/` | GET/POST | Valid reset link+CSRF | New password confirmation and validators, HTML/302 |
| `/password/reset/done/` | Framework GET/HEAD | Public | Completion HTML |
| `/password/change/` | GET/POST | Session+CSRF | Old/new passwords; validators; HTML/302 |
| `/dashboard/`, `/profile/`, `/activity/` | Read views | Session | Same overview adapter with section selection; counts/storage/recent activity HTML |
| `/settings/` | GET/POST settings | Session+CSRF | action profile/contact/verify/picture/revoke_desktop; username/bio/timezone, password/target, code, image; field validation and messages |
| `/profile/picture/` | Read view | Session | Current user's PNG or default-image redirect; no-cache |
| `/settings/deactivate/`, `/settings/delete/` | GET/POST | Session+CSRF | Confirm current password; owner-preservation checks; HTML/redirect |
| `/recovery/` | GET/POST | Pending session+CSRF | Unexpired deletion request; cancellation or redirect |
| `/desktop/authorize/` | GET/POST consent | Session+CSRF | Query port 1024–65535, state 32–128 URL-safe chars, challenge 43 chars; consent/loopback redirect; 400 invalid |
| `/repositories/` | Read view/list | Public filtered by visibility | q <=100 chars, scope, organization id; HTML; malformed organization produces D05 |
| `/repositories/new/` | GET/POST | Session; permitted creator | Repository form; quotas, unique name/scope; HTML/302 |
| `/repositories/<pk>/` | Read view/detail | Read | folder; file summaries/history/activity HTML |
| `/repositories/<pk>/settings/` | GET/POST | Maintain; admin for visibility | Repository metadata form; HTML/302 |
| `/repositories/<pk>/members/` | POST | Admin+CSRF | username, role/remove; create invitation or update grant; redirect |
| `/repositories/<pk>/delete/` | POST | Admin+CSRF | Scoped repository deletion; redirect |
| `/repositories/<pk>/upload/` | POST | Write+CSRF | document/folder/message or review/selected; Office validation, Excel expected base; redirect or spreadsheet-review HTML |
| `/repositories/<pk>/storage/` | Read view | Read | Storage-only variant of detail |
| `/repositories/<pk>/files/<file_id>/` | Read view | Read | Scoped file history HTML |
| `/repositories/<pk>/versions/<version_id>/<action>/` | GET/POST | Read for download/changes; maintain for delete; write otherwise | download/changes allow reads; restore/restore-selected/approve/delete/merge require POST; selected JSON indices, expected version, optional scope/sheet/range or merged document; attachment/HTML/redirect; 404 unknown action, 405 unsafe action GET |
| `/repositories/<pk>/archive/` | Read view | Session and read | Current file ZIP attachment; package/file names derive from authorized repo |
| `/repositories/<pk>/copy/` | POST | Session+CSRF, source read and destination quota | Repository form with new name; fork or clone-page redirect; GET 405 |
| `/repositories/<pk>/clone/` | GET/POST | Session, read | POST creates one-hour repo token; HTML containing token once; no-cache |
| `/repositories/<pk>/branches/` | GET/POST review | Read; write for open/merge; triage for approve/reject | branch/folder/review; action source/target/review; conflict choices; captured heads and branch rules; HTML/302; D04 |
| `/repositories/<pk>/preview/<key>/` | Read view | Read | object key, optional before/base; spreadsheet or text HTML |
| `/dashboard/collaboration/` | GET/POST | Session+CSRF | Collaboration actions and personal invitations/notifications |
| `/organizations/<org_id>/` | GET/POST | Session, scoped org access | Overview or action dispatcher |
| `/organizations/<org_id>/<section>/` | GET/POST | Session, scoped org access | section overview/repositories/members/teams/invitations/activity/settings; unknown 404 |
| `/organizations/<org_id>/logo/` | Read view | Scoped org access | PNG logo; 404 absent |
| `/repositories/<repo_id>/collaboration/` | GET/POST | Session, repo admin | Collaborators, invitations, teams, protection forms; HTML/302 |
| `/<namespace>/<name>/` | Read alias | Repository visibility/read | Case-insensitive owner namespace/name lookup; detail HTML; resolved after explicit routes |
| `/download/`, `/releases/` | GET/HEAD listing | Public | Optional os=windows/linux redirects; published release HTML |
| `/download/windows/`, `/download/linux/` | GET/HEAD artifact | Public | Latest stable platform artifact; file existence/size and publication check; X-Accel-Redirect; 404 absent |
| `/download/<platform>/<version>/` | GET/HEAD artifact | Public | Supported platform and published version; attachment via Nginx; GET increments count/log |
| `/dashboard/releases/` | GET/POST | Active staff with `releases.change_applicationrelease` | Version/title/notes/channel release form; HTML/302 |
| `/dashboard/releases/<pk>/` | GET/POST | Same release manager | action build/retry/cancel/validate/publish/rollback/unpublish/delete; platform/job/artifact/packaging/validation_notes; service validation and messages |
| `/dashboard/releases/jobs/<pk>/logs/` | GET/HEAD | Same release manager | Last 128 KiB of derived numeric-job log; text, X-Build-Status, no-store |
| `/admin/` and generated subroutes | Django admin | Staff and model permissions | Framework login/logout/password-change, index and registered model list/detail routes; no bespoke JSON API |

Route declarations: `user/urls.py:7`, `releases/urls.py:4`, `website/urls.py:8`, `doc_ver/doc_ver/urls.py:23`. Admin registrations expose organization quota editing (no add/delete), contact inquiry management, and read-only release/job/artifact/download/activity/operation views (`user/admin.py:5`, `website/admin.py:6`, `releases/admin.py:7`). Standard auth group administration comes from Django. Framework admin URL permutations are generated, not separate hand-written application APIs.

### Inconsistencies and unused routes/assets

The legacy per-file API is intentional compatibility, not automatically dead code. `/releases/` and `/download/` intentionally share a listing. Profile/activity/dashboard share one overview view. `website/releases.py` re-exports active release views for compatibility. `static/dashboard/assets/js/agent_test.js:106` calls `/dashboard/agent/test-room/`, which has no route and is not included in current templates; treat it as unused template residue, not an implemented agent feature. Many map/chart/editor demo assets similarly have no current page references. The API's error statuses and HTML/JSON behaviors differ between adapters; document those differences before consolidating them.

## 7. Defects and bug analysis

Severity reflects plausible user/operational impact; no critical defect was established. The following findings were not fixed because the requested deliverable is documentation only.

### D01 — Production proxy rejects valid graph sync payloads

| Field | Finding |
|---|---|
| Severity / status | **High / Confirmed by configuration and code** |
| Location | `deploy/nginx-https.conf:19`; `doc_ver/user/graph.py:295`; `doc_ver/folio/graph_sync.py:216` |
| Description / root cause | Nginx limits all requests to 12 MiB while graph pushes accept 34 MiB and embed missing document bytes as base64 in one JSON request. Even a single legal 10 MiB package expands to roughly 13.33 MiB before JSON metadata. |
| Impact | Valid initial publication or multi-document pushes can fail with HTTP 413 before Django; direct backend tests do not expose this. |
| Evidence | `client_max_body_size 12m`, `limit = 34 * 1024**2`, and client `base64.b64encode` object serialization. No live Nginx request was executed. |
| Recommended fix | Align the graph route's proxy cap with the bounded application protocol, or implement bounded object/chunk transfer. Preserve strict document/quota validation. |
| Verification | Through deployed Nginx, push valid under-quota packages whose encoded request exceeds 12 MiB; verify successful sync and rejection above the chosen protocol limit. |

### D02 — Per-client throttles collapse into one proxy-wide bucket

| Field | Finding |
|---|---|
| Severity / status | **High / Confirmed for the checked-in proxy topology** |
| Location | `doc_ver/user/accounts.py:55`; `doc_ver/website/views.py:64`; `deploy/nginx-https.conf:43` |
| Description / root cause | Throttle keys use WSGI `REMOTE_ADDR`; Nginx connects to Gunicorn over loopback. Although Nginx overwrites X-Forwarded-For/X-Real-IP, the application does not use a trusted-proxy client-IP resolver. |
| Impact | Independent visitors share the IP login window; five contact submissions can exhaust the site-wide contact window for ten minutes. Identifier throttling still exists, but this does not make the shared IP bucket correct. |
| Evidence | Backend reads `request.META.get("REMOTE_ADDR", "")`; proxy upstream is `127.0.0.1:8013`; no forwarding middleware in settings. This is not a measured production outage. |
| Recommended fix | Resolve client identity only from headers overwritten by the known loopback proxy, reject untrusted forwarding sources, and use the resolver consistently. |
| Verification | Exercise two client IPs through Nginx; one client's exhausted bucket must not block the other. Verify direct spoofed headers cannot bypass throttling. |

### D03 — Historical single-file restore uses Windows API on Linux

| Field | Finding |
|---|---|
| Severity / status | **High / Confirmed by platform-specific code; native Linux reproduction outstanding** |
| Location | `doc_ver/folio/service.py:229`, `:259`; `doc_ver/folio/window.py:846`; compare `doc_ver/folio/remote.py:90` |
| Description / root cause | Restoring an earlier snapshot over an existing tracked file calls `ctypes.WinDLL(...).ReplaceFileW` without an OS branch. Linux Python does not supply that Windows API. The absent-file branch also assumes Windows `os.rename` no-overwrite semantics. |
| Impact | The advertised Linux history restore cannot complete on the existing-head path; concurrent creation on the absent-file path has platform-dependent overwrite behavior. |
| Evidence | Unconditional WinDLL call in the `if head` branch; the separate `install_download` helper already contains Windows/POSIX handling. Reviewed on Windows, not presented as a native Linux test. |
| Recommended fix | Reuse a tested cross-platform replacement primitive while retaining expected-content checks and displaced-edit preservation. |
| Verification | Native Linux restore over a clean tracked file, restore into absent path, concurrent edits/creation, and permission failures; retain Windows regression coverage. |

### D04 — Merge review crashes when the incoming document is deleted

| Field | Finding |
|---|---|
| Severity / status | **Medium / Confirmed by isolated helper reproduction and caller inspection** |
| Location | `doc_ver/user/packages.py:96`; `doc_ver/user/reviews.py:98`, `:251` |
| Description / root cause | `text_changes` always opens `ZipFile(BytesIO(after))`; a deleted incoming file passes `after=None`. Diff calculation handles missing packages, but text preview does not. |
| Impact | Reviewing deletion changes or delete-versus-edit conflicts can raise an unhandled BadZipFile instead of presenting the review. |
| Evidence | A generated valid DOCX passed as before, with after=None, produced `BadZipFile: File is not a zip file`. Review catches ValidationError/ValueError, not this exception. |
| Recommended fix | Treat a missing after package as an empty document, including explicit removal rows and conflict display behavior. |
| Verification | Request review pages for file deletion, edit-versus-delete, add-only and unchanged cases; require 200 HTML and correct semantic changes. |

### D05 — Invalid organization filter raises a server error

| Field | Finding |
|---|---|
| Severity / status | **Medium / Confirmed by isolated view reproduction** |
| Location | `doc_ver/user/repo_views.py:38` |
| Description / root cause | Unvalidated query text is passed directly to an integer FK filter. This is a conversion failure, not SQL injection. |
| Impact | A malformed `/repositories/?organization=invalid` request produces an unhandled ValueError/500. |
| Evidence | RequestFactory with AnonymousUser and that parameter produced `ValueError: Field 'id' expected a number but got 'invalid'.` It failed before any database query. |
| Recommended fix | Validate the optional filter with a form/integer converter and return a controlled 400 or empty filtered result. |
| Verification | Valid, absent, nonnumeric, negative and oversized values return intentional responses without traceback. |

### D06 — Instructions reference removed build entrypoint and old artifact names

| Field | Finding |
|---|---|
| Severity / status | **Low / Confirmed** |
| Location | `doc_ver/README.md:74`, `:77`; `doc_ver/website/views.py:26`; `docs/validation.md:37` |
| Description / root cause | README still instructs `build_exe.py`, which is absent; website FAQ names `DocVer-windows-x64.exe` while current worker output is `Doc-Ver-Setup.exe`. Older validation notes describe an empty public-key placeholder although a later commit provisions the public key. |
| Impact | New developers/operators can follow a nonexistent build command or mistake historical acceptance/key claims for current state. |
| Evidence | Full tracked inventory has no build_exe.py; worker filename assignment and commit `b96ad34` establish current artifacts/key history. |
| Recommended fix | Replace active instructions with the unified builder runbook and clearly label historical state; update website installation copy. |
| Verification | Check all referenced local paths/commands and compare public download instructions with generated release filenames. |

### D07 — Storage and database crash consistency needs recovery coverage

| Field | Finding |
|---|---|
| Severity / status | **Medium / Suspected operational failure modes** |
| Location | `doc_ver/user/object_store.py:36`; `doc_ver/releases/worker.py:209`; `doc_ver/releases/services.py` publication/deletion; `doc_ver/folio/storage.py:24` |
| Description / root cause | Filesystem writes/deletes and SQL commits have separate atomicity. A process crash after storing/replacing a file but before database update can leave an orphan or mismatched artifact; archive-save failure after writing an object can leave unreferenced storage. |
| Impact | Storage leakage or operator repair may be needed. No such incident was observed during this analysis. |
| Evidence | Archive save precedes GraphObject update; artifact replace occurs inside a SQL transaction but cannot be rolled back by SQLite. |
| Recommended fix | Add explicit staging/reconciliation records and idempotent recovery checks; design garbage collection around references, not file age alone. |
| Verification | Fault-inject process termination at filesystem/commit boundaries in disposable storage, restart and verify convergence without lost referenced content. |

Other assessed risks—large workbook memory use, N+1 queries, missing alerts/schedules, and build reproducibility—are recorded as risks rather than invented bugs. No memory leak, SQL injection, unauthorized repository disclosure, or dependency CVE was confirmed.

## 8. Security analysis

This is a defensive implementation review, not a penetration test or certification. Category names follow the [OWASP Top 10:2025](https://top10.owasp.org/2025/); findings below derive from this repository, not from that list. Production settings should also be checked using Django's [deployment checklist](https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/), particularly the deployed-settings check and private configuration handling. The external checklist is general guidance, not evidence that the repository's pinned Django version is available upstream.

| Area | Existing controls / evidence | Risk rating and follow-up |
|---|---|---|
| A01 Access control | Central role resolution, active-account checks, scoped queries, branch protections and read/write separation; `user/permissions.py:26`, `:72` | No bypass confirmed. Maintain negative tests for all roles, inactive users, transfers, cross-org teams and anonymous public access. |
| A02 Misconfiguration | Debug off by default, allowlisted hosts, HTTPS flags, internal media/release aliases, loopback Gunicorn, hardened service accounts | **High** D01/D02 operational misconfiguration; deployment env/actual TLS not inspected. HSTS defaults to zero unless configured. |
| A03 Supply chain | Exact package pins, verified installers/base digest, trusted commit export, immutable image IDs, offline runtime jobs | **Medium risk, not a CVE finding:** no wheel-hash lock/SBOM/advisory gate, bundled vendor assets lack a consolidated dependency manifest; target package availability unverified. |
| A04 Cryptographic integration | Established Django password/session functions, OS keyring, HTTPS, bundled public key and established signature verification | No mathematical assessment performed. Validate key provisioning, backup/access control and interoperability; local document/database files are not encrypted by application storage. |
| A05 Injection / XSS | ORM filters, subprocess argument arrays, escaped template output, spreadsheet `json_script`/`textContent`, schema JSON escapes `<`; XML entity/network restrictions | No injection confirmed. Preserve escaping when adding rich previews; shell environment files are executable trusted operator configuration. |
| A06 Insecure design | Quotas, stable-native-validation gate, trusted build sources, explicit merge conflicts, bounded ZIP expansion | **Medium residual risk:** format validation is not malware scanning; Office macros remain in downloaded packages. Define document trust policy and capacity limits. |
| A07 Authentication | Password validators, identifier/IP throttles, short-lived access, rotating refresh, account-state/epoch invalidation | **High** D02; **Medium risk** missing equivalent route-specific rate limits for registration/reset/token APIs. Initial email/mobile ownership is not verified during registration; evaluate product requirements. |
| A08 Data/software integrity | Digest checks, expected-head checks, atomic file replacement, archive validation and acceptance metadata | **Medium** D07 crash-boundary risk; assess recoverability. No claim of cryptographic weakness. |
| A09 Logging/alerting | Security audit logger, model audit events, build logs, Nginx/Gunicorn logs | **Medium operational gap:** no configured alerting/retention or authenticated log-export monitoring. Protect logs from private paths/document metadata exposure. |
| A10 Exceptional conditions | Many validation/permission/conflict exceptions handled; worker timeout/cancel/restart handling | **Medium confirmed** D04/D05; add controlled errors for malformed inputs and unavailable private storage. |

### CSRF, API credentials and sensitive data

Graph and legacy endpoints are CSRF-exempt because they require bearer authentication and do not fall back to browser cookies. Collaboration API explicitly reapplies CSRF when it uses the session (`collaboration_views.py:166`). The token endpoint explicitly disables browser-session authentication. These distinctions matter: removing CSRF exemptions blindly would break clients; adding session fallback without CSRF would change the trust boundary.

Passwords, credential values and private keys are not reproduced here. `.gitignore` excludes `.env`, private keys, databases and secret directories while allowing the public desktop verification key. Ignore rules do not prove history is secret-free; no full-history secret scanner was run. Server `local_secret()` writes a development secret when no environment key exists; deployed services must use the persistent configured key. The desktop's fixed offline Django setting is not used as the server's authentication secret.

Version bytes, profile images, graph data and session drafts can contain private content. Backups inherit that sensitivity. The graph archive is outside public Nginx trees; direct media access returns 404 and release aliases are `internal`. Access control, encrypted disks/backups where required, retention and OS permissions remain operational responsibilities. No actual secret or private data was inspected for the report.

### Container and host boundary

The public web identity is explicitly denied the Docker socket, secrets, build work and cache paths; the build identity alone can execute Docker and write release outputs. This is a useful privilege split (`deploy/docver-gunicorn.service:19`; `docker/docver-build-worker.service`). The worker is not an untrusted-code service: it exports reviewed Git commits only. Root-owned source and signer executable paths are essential assumptions. Default-image root execution outside the supported worker wrapper is a configuration risk; the supported job path overrides the user.

No live network scan, TLS assessment, dependency vulnerability database scan, malware scan or exhaustive fuzzing was performed. `pip check` reports dependency metadata compatibility only; it is not a security audit.

## 9. Performance and scalability

There are no measured production latency, throughput, CPU, peak RAM, image-size or recovery-time results. The following are **estimated risks from code/configuration**.

| Path | Cost/risk | Evidence and practical improvement |
|---|---|---|
| Server write concurrency | One SQLite writer shared by accounts, graph, sessions and release operations | IMMEDIATE transactions; shorten expensive transaction scopes before increasing Gunicorn concurrency; profile busy time |
| Graph fetch/push | Entire JSON DAG serialized, quotas traverse histories; body/base64 copies amplify memory | `user/graph.py:180`, `:266`; metadata capped at 4 MiB, transfer at 34 MiB; consider incremental graph/object APIs |
| Document preview | OOXML decompression, full workbook models and cached formula workbook, semantic alignment | `folio/excel.py:481`; a 64 MiB expanded-package cap does not equal a 64 MiB Python heap cap |
| Excel upload review | Base64 upload in DB-backed session can be large and written each review | `user/repo_views.py:163`; private temporary-object reference with expiry would reduce session pressure |
| Quota/dashboard queries | Per-repo graph scans, repeated role/member lookup, historical BLOB schema | `repositories.py:103`, `:121`; `collaboration_views.py:40`; prefetch/aggregate and measure query counts |
| Desktop scanning | Full inventory, stable delay and changed package parsing; full file hashing | `folio/service.py:55`; watch/debounce avoids some work, periodic scan remains necessary for missed/offline edits |
| Desktop history size | Full file manifest entries per commit and snapshot quota scans | `folio/service.py:123`; data dedup does not eliminate row/history traversal cost |
| GUI responsiveness | Single repository executor and preview workers keep routine parsing off UI; exit waits | `window.py:316`, `:855`; measure large-files and network-timeout shutdown behavior |
| Release publication | Rehash/copy large files while SQLite transaction is open | `releases/services.py` publish; `worker.py` import; prevalidate outside transaction and recheck identity before short finalization |
| Build resources | Wine prefix copies, dual runtimes, memory limits and swap can lengthen builds | No measured build peak; instrument Docker stats and filesystem free-space trend on target host |
| Listings and logs | Several unpaginated repo/release lists; DownloadLog grows per GET | Add pagination and retention with explicit audit requirements |

Cache opportunities include immutable object previews keyed by digest and permission-safe graph metadata keyed by head. Do not cache private responses without scope/identity-aware invalidation. The Word/PowerPoint view already limits prepared version-pair cache to two entries (`office_view.py:97`); sparse browser/Qt spreadsheet rendering avoids creating widgets for every possible cell, but parsing remains whole-workbook.

Vertical scaling helps parser workloads and disk throughput; it does not remove SQLite's writer serialization. Horizontal web scaling requires a deliberate database/storage architecture change, distributed locking/queue semantics and shared credential/session configuration. A network-mounted SQLite file is not a substitute for that design. Adding more build workers would also require changing the explicit one-worker-per-host assumptions and auditing shared cache/operation ordering.

## 10. Code quality and maintainability

Strengths include clear functional module names, shared service checks, database constraints, safe temporary-file patterns, dedicated format processors, explicit compatibility migrations and tests constructed from real Office packages. HTTP and CLI release callers share state transitions. Most operating-system commands use argument lists rather than interpolated shells.

The principal maintenance costs are concentrated behavior and cross-layer coupling. `folio/window.py` is 861 lines, `folio/excel.py` 544, `folio/actions.py` 427 and `user/graph.py` 341. The collaboration dispatcher, repository view actions and release transitions use many action branches. Type annotations and explicit request/result schemas are sparse. Compact compound expressions and local imports make complex invariants harder to follow. Common quota values appear in desktop constants and server settings; their contracts need shared tests even if settings remain separate.

SOLID/separation-of-concerns is partial: services isolate many invariants, but UI orchestration, ORM models, format parsing and transport still interact closely. Django multi-table inheritance reduces duplication while coupling storage models. DRY opportunities include cross-platform safe replacement (D03), role/form validation, uniform error handling and packaging configuration. Avoid refactoring protocol identity or historical migrations without compatibility fixtures.

There is no configured formatter/linter/type checker in the tracked root. Unused imports are visible in some modules, but no lint report was run and this document does not claim an exhaustive unused-code list. The vendored dashboard includes many demo assets; identify actual template references before pruning. Compatibility shims (`website/releases.py`, legacy URLs, old URI schemes, legacy profile migration) should not be removed merely because they are small.

Documentation is extensive and unusually candid about historical acceptance limits. Its main weakness is conflicting active instructions and dated claims (D06). Keep current runbooks authoritative and label historical reports clearly. Add route/schema generation and documentation-link checks so the central reference does not silently drift.

## 11. Testing and quality assurance

### Execution in this analysis

The existing runner `scripts/test-all.py` creates a temporary directory, isolated server/test database paths and internal store, supplies a disposable secret, disables bytecode writes and runs Qt offscreen. Desktop tests execute in a separate process from web tests. Its temporary database removal messages refer to those fixtures, not the user's database.

| Check | Actual result on 2026-12-19 |
|---|---|
| Builder contract tests | 4 passed; subprocess/container interactions are simulated where specified |
| Django `check` | No issues, 0 silenced |
| `makemigrations --check --dry-run` | No changes detected |
| Web/API/release suite | 93 passed in 63.427 seconds |
| Desktop/document suite | 65 passed in 60.405 seconds |
| Complete `scripts/test-all.py` run | Exit 0; **162 tests passed** (4 builder + 93 web/API/release + 65 desktop/document) |
| `.venv\Scripts\python.exe -m pip check` | No broken requirements found |
| All tracked Python AST parse | 163 modules parsed successfully; not a semantic type check |
| Deleted-document text preview probe | Reproduced BadZipFile; D04 |
| Malformed organization filter probe | Reproduced ValueError before DB access; D05 |
| Docker availability | `Get-Command docker` returned no executable in this PowerShell environment |

The test suite's “Build completed” output is produced within test fixtures; it is not proof that Docker/Wine produced a real release. No coverage percentage was collected. Passing test counts are not a measure of exhaustive branch coverage. Historical Linux provisioning checks in `docs/sqlite-deployment-validation.md` were reviewed but **not rerun** in this Windows analysis.

### Existing coverage

| Suites | Important coverage |
|---|---|
| `user/tests.py`, `test_sync.py`, `test_graph.py`, `test_collaboration.py`, `test_excel.py` | Accounts, permissions, quotas, collaboration, sync, graph integrity, protected branches, spreadsheet review and stale state |
| `releases/tests.py` | Trusted source/image capture, duplicate jobs, retries/cancel/timeouts, artifact validation, manager permissions, CSRF, publication, rollback and update correctness |
| `website/tests.py` | Public pages, metadata, contact validation/throttling, platform download routing |
| `folio/tests.py` | Server/internal storage boundaries |
| `tests/test_workflow.py`, `test_office_branches.py`, `test_granular.py` | Real package workflows, staging, stashes, restores, merge and document details |
| `tests/test_excel.py`, `test_excel_workflow.py`, `test_format_comparison.py` | Spreadsheet structural/format changes, macro preservation, slide/paragraph matching, previews |
| `tests/test_desktop.py`, `test_linux.py`, `test_migration_history.py` | Offscreen Qt behavior, selected Linux settings/integration behavior and both author migration paths |
| `scripts/test-builder.py` | Bundle/toolchain contract and prepared-image fingerprint behavior |
| `scripts/test-sqlite-deployment.py` | Linux identity/permission/concurrency/provisioning checks; requires isolated Linux privileges |
| `tests/*packaged_check.py`, `editor_check.py`, `excel_browser_check.py`, installer check script | Optional packaged/native/editor/browser acceptance helpers; not all included in default test discovery |

### Missing or insufficient scenarios

Prioritize Nginx-to-Django body limits and client IP identity, Linux single-document restore, deletion merge-review rendering and malformed list filters. Then add cancellation/crash recovery across SQL/filesystem boundaries, unavailable archive storage, stalled SMTP under write lock, large sparse spreadsheets, Unicode/casefold path collisions, multi-device sync and stale approval cases. Run real Wine-built Windows installer lifecycle and Linux Secret Service/UI workflows; mocks and offscreen Qt cannot certify those environments. Add browser-level tests for collaboration forms and spreadsheet selection, and controlled performance/load tests with recorded dataset sizes.

## 12. DevOps and production readiness

### Delivery and operational model

There is no checked-in GitHub/GitLab CI pipeline. Local validation scripts exist, including `verify-source.py` and `verify-clean-checkout.py`; the latter creates a temporary candidate commit/archive and runs checks independently of ignored working files. Release administrators queue builds through the dashboard or CLI. Image preparation is separate from job execution. The trusted source commit and immutable image selection are persisted in both host environments. Build acceptance, publication, rollback and retention are explicit operator actions.

Systemd accounts and write paths are narrowly defined, and SQLite's shared group/sidecar permissions receive dedicated provisioning logic. Nginx HTTP bootstrap returns 503 except ACME until TLS setup; HTTPS config redirects ordinary HTTP, restricts TLS versions and proxies only to loopback. The certificate renewal hook reloads Nginx only for this domain. No dedicated `/health/` or readiness endpoint exists; public page/API checks and process state are the available probes.

Development uses `runserver` and local SQLite; production uses separate host env files and persistent paths. A staging environment is not provisioned in the repository. Do not reuse production secrets or database files in tests. A single host and SQLite remain a single failure domain; neither automated failover nor a tested disaster-recovery objective is established.

### Production readiness checklist

- [x] Tracked source, complete migrations and current local regression suite available.
- [x] Database constraints, CSRF/session controls and centralized role checks implemented.
- [x] Private artifact delivery and web/worker privilege separation implemented in configuration.
- [x] Immutable build identity and explicit publication/rollback workflow implemented.
- [ ] Resolve D01–D05 and add regression coverage through the affected boundaries.
- [ ] Build the actual pinned image on Ubuntu Docker Engine; record package/toolchain and image-size results.
- [ ] Test the generated installer on Windows 10/11 and Linux bundle on target Ubuntu with real editors/keyring.
- [ ] Verify production TLS, host headers, trusted client IP handling, secure cookies and deployed `check --deploy`.
- [ ] Exercise actual Nginx downloads, range requests, internal-location denial and artifact retention.
- [ ] Install and monitor account purge/archive deletion scheduling.
- [ ] Install backup scheduling, protect recovery material and complete a restore drill.
- [ ] Define and test monitoring/alerts, log retention, disk exhaustion response and queue failure response.
- [ ] Establish a dependency advisory/SBOM process and verify target dependency availability.
- [ ] Create a staging/canary rollout and database-compatible application rollback procedure.
- [ ] Measure concurrency, parser memory and build resource requirements against an agreed workload.

Checked items mean implemented/evidenced locally, not independently verified on the production host.

## 13. Execution and troubleshooting guide

Commands below are **operator instructions, not actions executed against production during this review**. Use the repository root unless a `cd` says otherwise. Replace version/commit/image/domain placeholders with reviewed values. Deploy/update/restart commands change service state and belong in an approved maintenance window.

### Local Windows development

```powershell
cd D:\git\office_version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r doc_ver/requirements.txt
.\.venv\Scripts\python.exe -m pip check
$env:DJANGO_DEBUG = '1'
$env:DJANGO_ALLOWED_HOSTS = 'localhost,127.0.0.1,[::1]'
$env:FOLIO_HTTPS = '0'
.\.venv\Scripts\python.exe doc_ver/manage.py migrate --plan
.\.venv\Scripts\python.exe doc_ver/manage.py migrate
.\.venv\Scripts\python.exe doc_ver/manage.py runserver 127.0.0.1:8000
```

Use a separate shell for the desktop, which selects its own settings/profile:

```powershell
cd D:\git\office_version
.\.venv\Scripts\python.exe doc_ver/launch.py
```

The first command creates an environment only if needed; do not recreate an existing deployment environment blindly. Installability of all pins on a fresh machine was not tested here. Configure SMTP/SMS variables if exercising delivery. Copying `.env.example` alone does not load variables into PowerShell or Django; set them explicitly or use the host wrappers in production. Desktop server origin is selected in onboarding/settings. Do not point a test profile at production data.

### Tests and consistency checks

```powershell
.\.venv\Scripts\python.exe scripts/test-all.py
.\.venv\Scripts\python.exe -m pip check
git diff --check
```

For independent source/archive verification, review and run `scripts/verify-clean-checkout.py` in the test environment. Linux deployment tests require a disposable Linux environment and root privileges; `sudo /path/to/test-venv/bin/python scripts/test-sqlite-deployment.py` is an acceptance command, not a production health probe. Real editor checks launch Office and should be run only in a controlled desktop acceptance session.

### Fresh Ubuntu host and image preparation

Follow `docs/ubuntu-production.md` and `docs/unified-builder.md` for prerequisites, DNS, ownership and verified toolchain values. The source checkout must be root-owned at `/opt/docver/source`. Do not rerun bootstrap over an unrelated host.

```sh
cd /opt/docver/source
sudo sh scripts/setup-ubuntu.sh
sudo sh scripts/enable-https.sh CERTIFICATE_CONTACT_EMAIL
sudo sh scripts/host-manage.sh check --deploy
sudo sh scripts/host-manage.sh migrate --plan
```

Set the required public toolchain/source inputs in the selected restricted environment first. `prepare-builders.sh` invokes the actual `docker build` pipeline from committed context; do not invent a Compose deployment.

```sh
cd /opt/docver/source
sudo env DOCVER_ENV_FILE=/opt/docver/config/worker.env sh scripts/prepare-builders.sh
# After verifying the printed full commit and immutable image ID:
sudo /opt/docver/worker-venv/bin/python scripts/select-build.py FULL_COMMIT sha256:IMAGE_ID
```

`select-build.py` validates both environment files and stops/starts the two Doc-Ver services; it is not read-only. Image preparation requires external network/package access. Per-release containers do not.

### Build, cancel, validate, publish and rollback

```sh
cd /opt/docver/source
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-all.sh 1.3.0
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/build-windows.sh 1.3.0 --rebuild
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/cancel-build.sh 1.3.0 --platform windows
# Only after actual native acceptance, substitute factual result notes:
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate 1.3.0 --platform windows --notes 'ACTUAL_ACCEPTANCE_RESULTS'
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/release-command.sh validate 1.3.0 --platform linux --notes 'ACTUAL_ACCEPTANCE_RESULTS'
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/publish-release.sh 1.3.0
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/rollback-release.sh 1.2.0
sudo env DOCVER_ENV_FILE=/opt/docver/config/web.env sh scripts/cleanup-releases.sh
```

The cleanup command shown is preview-only. Publication/rollback is queued when called through the web environment; wait for worker operation completion. Never enter acceptance notes merely to satisfy the gate. Retain artifacts and the referenced images needed for rollback. Do not manually kill a managed container as the normal cancel workflow; the worker owns cancellation and status reconciliation.

### Service lifecycle, logs and health

```sh
sudo systemctl status docver-gunicorn docver-build-worker nginx
sudo systemctl start docver-gunicorn docver-build-worker
sudo systemctl stop docver-gunicorn docver-build-worker
sudo systemctl restart docver-gunicorn
sudo systemctl restart docver-build-worker
sudo journalctl -u docver-gunicorn -n 100 --no-pager
sudo journalctl -u docver-build-worker -n 100 --no-pager
sudo tail -n 100 /var/log/nginx/docver-error.log
sudo nginx -t
curl --fail --head https://doc-ver.roosso.website/
curl --fail 'https://doc-ver.roosso.website/api/releases/latest/?platform=windows&architecture=x64'
curl --silent --output /dev/null --write-out '%{http_code}\n' https://doc-ver.roosso.website/_releases/example
```

The last request should return 404. Latest-manifest 404 can legitimately mean no published platform release. HTTP success does not test all dependencies; inspect queue progress, database permissions, storage and archive errors separately. Avoid restarting the worker during a healthy active build: restart recovery intentionally fails interrupted work.

### Container diagnostics and networking

```sh
docker version
docker info
docker ps -a --filter name=docver-build-
docker logs --tail 100 docver-build-JOB_ID
docker inspect --format '{{.HostConfig.NetworkMode}}' docver-build-JOB_ID
docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' docver-build-JOB_ID
docker stats --no-stream docver-build-JOB_ID
docker image inspect --format '{{.Id}} {{.Size}}' docver-builder:FULL_COMMIT
sudo ss -ltnp
```

Expect build network mode `none`; failed outbound networking inside a release job is intentional. Inspect public traffic at Nginx and port 8013 on the host, not inside a builder. Containers are removed after processing, so durable logs are `/opt/docver/data/logs/<job>.log` and the release dashboard log endpoint. There are no application containers to start/restart with Compose; use the queue and worker service.

### Application update, backup and recovery procedure

1. Validate the reviewed source revision in an isolated checkout. Record the existing revision, image ID, environment and published release selection.
2. Wait for active operations to finish. In the approved window stop Doc-Ver consumers, take a consistent SQLite backup using the runbook's backup API, and preserve private archive/media/releases/configuration with the same recovery checkpoint.
3. Place the reviewed code at the trusted checkout through the deployment process; avoid destructive resets or overwriting local operator files. Install reviewed backend dependencies in the intended environment.
4. Review/apply committed migrations, collect static files, run deployed checks, restart the Doc-Ver services and validate HTTP plus functional login/upload/sync.
5. If rollback is required, restore a schema-compatible previous application/environment. Use a coordinated backup restore when data/schema changes make code-only rollback unsafe. Repointing the desktop release does not undo server migrations.

```sh
cd /opt/docver/source
sudo sh scripts/host-manage.sh migrate --plan
sudo sh scripts/host-manage.sh migrate --noinput
sudo sh scripts/host-manage.sh collectstatic --noinput
sudo sh scripts/host-manage.sh check --deploy
sudo systemctl restart docver-gunicorn docver-build-worker
sudo systemctl is-active docver-gunicorn docver-build-worker
```

The exact coordinated SQLite backup commands are in `docs/ubuntu-production.md:325`; they include `mode=ro`, the SQLite backup API and `PRAGMA integrity_check`. No one-command automatic server rollback is provided. A maintenance schedule should invoke `sudo sh scripts/host-manage.sh purge_expired_accounts` under the appropriate trusted identity; the command deletes expired accounts, so test the schedule in staging first.

| Symptom | Likely diagnostic path |
|---|---|
| Graph push 413 | Check proxy body cap and encoded payload size; D01 |
| Unrelated users simultaneously throttled | Inspect resolved client address; D02 |
| Linux historical restore failure | Existing-head Windows API path; D03 |
| Review page fails on deletion | Missing-after ZIP preview; D04 |
| SQLite locked/read-only errors | Verify common database path, IMMEDIATE/timeout settings, docver-db group and directory/WAL/SHM permissions; inspect long transactions |
| Build never starts | Check worker service, queued status, full commit/image configuration, disk threshold and worker lock |
| Build fails before packaging | Compare image tag/ID, dependency contract, key pairing and source export; use durable job log |
| Download returns empty bytes in dev | X-Accel-Redirect requires configured Nginx; runserver is not artifact serving infrastructure |
| Missing archived object | Restore correct storage alias/path and coordinated object backup; do not discard the DB reference |
| Contact verification unavailable | Check SMTP/SMS configuration and delivery errors without logging credentials |
| Deletion requests never finalize | Install/inspect purge schedule and pending archive deletion errors |

## 14. Overall assessment

Scores are qualitative engineering judgments based on source and local checks, not compliance grades or measured service-level performance. A 10 would require strong implementation and repeatable target-environment evidence; unverified performance is explicitly not scored.

| Category | Score / 10 | Evidence | Recommendation |
|---|---:|---|---|
| Architecture | 7 | Clear desktop/web/build boundaries; shared engine and explicit services; SQL/filesystem coupling | Formalize service contracts and recovery boundaries |
| Code quality | 6 | Coherent modules and tests; large UI/action handlers, sparse types and no lint gate | Refactor incrementally with typed inputs/results |
| Security | 6 | Role checks, CSRF, private storage, trusted build separation; D02 and operational gaps | Fix proxy identity; add boundary/rate-limit/dependency checks |
| Performance | Not assessed | No load, latency, CPU/RAM or query-plan measurements | Benchmark representative Office/history workloads |
| Scalability | 4 | Shared single-writer SQLite, one host and sequential worker | Define target capacity before changing DB/queue architecture |
| Database design | 7 | Constraints/indexes and migration preservation; JSON DAG and BLOB tradeoffs | Measure graph/query costs and test coordinated recovery |
| API design | 6 | Explicit access and conflicts; mixed adapters/error formats, no versioned schema, D01/D05 | Document/generate contracts and normalize validation |
| Docker configuration | 7 | Immutable inputs, non-root offline jobs, limits, staged toolchain | Execute target builds and capture runtime/resource evidence |
| Testing | 7 | Broad local suite and isolated fixtures; native/proxy gaps | Add regressions and real host/client acceptance |
| Maintainability | 6 | Logical packages but duplicated OS/validation logic and long handlers | Consolidate safe primitives and split orchestration |
| Documentation | 7 | Detailed runbooks and candid validation history; D06 drift | Separate current guidance from historical records |
| Production readiness | 5 | Strong controls in source, no completed live/build/native acceptance or automated recovery | Close high-impact defects and operational acceptance checklist |

## 15. Prioritized improvement roadmap

Complexity is relative (S = localized change; M = several layers/tests; L = architectural or environment-heavy). No delivery-time estimate is implied.

| Priority / item | Affected files | Implementation approach | Dependencies | Complexity | Expected benefit / verification |
|---|---|---|---|---|---|
| P0 — Conditional production blocker: D01 | `deploy/nginx-https.conf`, graph client/server tests | Align route limit or add bounded transfer protocol | Staging Nginx and realistic packages | S for cap, L for protocol | Legal repositories publish through proxy; over-limit requests still rejected |
| P1 — D02 client identity | `user/accounts.py`, `website/views.py`, settings/proxy tests | Shared trusted-proxy resolver and per-client throttle integration | Known proxy boundary | M | Distinct clients retain independent limits; spoofed headers rejected |
| P1 — D03 Linux restore | `folio/service.py`, `folio/remote.py`, `tests/test_workflow.py` | Reuse cross-platform guarded replacement | Native Linux runner | M | Restore/concurrent-edit cases pass on both platforms |
| P1 — D04 deletion preview | `user/packages.py`, `user/reviews.py`, graph/review tests | Empty-package handling and deletion review rows | Generated Office fixtures | S | Deleted/edit-conflict reviews render without 500 |
| P1 — D05 query validation | `user/repo_views.py`, forms/tests | Validate organization filter before ORM | None | S | Invalid requests receive controlled response |
| P1 — Actual release qualification | `docker/*`, `desktop/*`, acceptance scripts, docs | Build pinned image; install/run real outputs; record findings | Ubuntu Docker, Windows 10/11, editors, Secret Service | L | Reproducible native acceptance and resource evidence |
| P1 — Backup, purge and monitoring operations | `deploy/*`, `scripts/*`, runbooks | Add isolated maintenance schedules, protected backups and alerting | Operator retention/RPO/RTO policy | M | Restore drill and scheduled purge observed; stale jobs/disk failures alert |
| P2 — D07 reconciliation | `user/object_store.py`, `releases/worker.py`, `services.py`, local storage | Durable staging/reconciliation and reference-aware cleanup | Crash-injection fixtures and recovery policy | L | Recovery converges after failures without deleting referenced data |
| P2 — Transaction/query costs | `user/graph.py`, `repositories.py`, `collaboration_views.py`, release services | Measure, prefetch, paginate, shorten write locks | Representative dataset and benchmarks | M/L | Document query counts, lock waits and p95 latency improvement |
| P2 — Spreadsheet draft storage | `user/repo_views.py`, temporary storage abstraction | Store private expiring object reference instead of large session payload | Cleanup scheduling and quota rules | M | Small session rows, expired drafts cleaned safely |
| P2 — CI and dependency provenance | test scripts, requirements, vendor inventory, new CI config | Run isolated suites; lock artifact hashes/SBOM/advisory checks | Chosen CI runner and dependency mirror policy | M | Fresh checkout validation and traceable dependency artifacts |
| P2 — API contracts and rate limits | URL/view/form modules and API docs | Versioned schema/error conventions; targeted rate controls | Client compatibility plan | M | Contract tests cover existing clients and abuse/validation boundaries |
| P3 — D06 documentation cleanup | `doc_ver/README.md`, `website/views.py`, historical docs | Correct build commands/filenames and history labels | Current accepted artifact names | S | Link/command checks pass; UI instructions match downloads |
| P3 — UI/service cleanup | `folio/window.py`, `actions.py`, `user/collaboration_views.py` | Extract coherent controllers/services; annotate result types | Regression suite | M | Smaller handlers without workflow regression |
| P3 — Remove unused demo assets | `static/dashboard/assets`, template references | Build reference inventory, remove only proven unused assets | Browser smoke checks and license review | S/M | Smaller static distribution with unchanged rendered pages |

P0 is conditional on deploying the supplied proxy while requiring the supported larger graph pushes; it is not a claim that a live outage was observed. No critical security vulnerability was established that would justify inventing a separate emergency P0.

## 16. Executive summary

Doc-Ver combines a capable offline Office history client, a role-aware collaboration server and a carefully constrained self-hosted release pipeline. Its strengths are explicit transaction/permission rules, retained migration history, real-document regression fixtures, private storage/download handling and immutable build inputs. It is a credible maintained application, not just a scaffold.

The immediate weaknesses are concrete boundary defects: graph payloads exceed the production proxy cap, client throttles share a proxy address, Linux restore calls a Windows API, deleted-document review can crash, and an unvalidated organization filter raises a server error. Documentation also points to obsolete build commands and filenames. Broader debt concerns single-writer scalability, large parser/session workloads, cross-resource crash recovery, unpaginated lists and concentrated UI/action logic.

The existing test suite passes locally, but it does not establish live Nginx behavior, fresh target dependency installation, Wine-built artifact correctness, native editor acceptance, backup recoverability or capacity. Keep deployment qualification open until the high-impact defects and target acceptance checklist are complete. The next practical steps are focused regressions/fixes, a real Ubuntu build and client acceptance cycle, and tested backup/purge/monitoring operations. No production service, source implementation or live data was modified by this analysis.

## Appendix A. Complete tracked repository inventory
Inventory is for the analyzed Git revision, before this report was added. Generated output, ignored environments, databases, secrets, and `.git` internals are excluded. Every tracked text file was decoded and Python files were parsed for structural inventory; this is not a line-by-line security audit of vendored libraries or binary assets.
385 tracked files; 362 readable text files; 163 Python modules parsed successfully.
```text
.dockerignore
.env.example
.gitattributes
.gitignore
README.md
deploy/docver-gunicorn.service
deploy/nginx-http.conf
deploy/nginx-https.conf
deploy/renew-docver.sh
desktop/build.spec
desktop/docver.ico
desktop/docver.svg
desktop/installer.iss
desktop/update-public-key.pem
doc_ver/.gitignore
doc_ver/COLLABORATION.md
doc_ver/README.md
doc_ver/doc_ver/__init__.py
doc_ver/doc_ver/asgi.py
doc_ver/doc_ver/settings.py
doc_ver/doc_ver/urls.py
doc_ver/doc_ver/wsgi.py
doc_ver/folio/__init__.py
doc_ver/folio/actions.py
doc_ver/folio/branches.py
doc_ver/folio/build_config.py
doc_ver/folio/comparison.py
doc_ver/folio/configuration.py
doc_ver/folio/desktop_style.py
doc_ver/folio/diff_delegate.py
doc_ver/folio/diff_table.py
doc_ver/folio/documents.py
doc_ver/folio/excel.py
doc_ver/folio/excel_view.py
doc_ver/folio/graph_format.py
doc_ver/folio/graph_sync.py
doc_ver/folio/integration.py
doc_ver/folio/line_staging.py
doc_ver/folio/merging.py
doc_ver/folio/migration_operations.py
doc_ver/folio/migrations/0001_initial.py
doc_ver/folio/migrations/0002_commit_description_commit_merge_parent_and_more.py
doc_ver/folio/migrations/0003_commit_wire_key_repository_remote_refs_and_more.py
doc_ver/folio/migrations/0004_repository_desktop_description_and_more.py
doc_ver/folio/migrations/0005_stash.py
doc_ver/folio/migrations/0006_commit_author.py
doc_ver/folio/migrations/0006_commit_author_email_commit_author_name.py
doc_ver/folio/migrations/0007_merge_author_history.py
doc_ver/folio/migrations/__init__.py
doc_ver/folio/models.py
doc_ver/folio/monitor.py
doc_ver/folio/office_diff.py
doc_ver/folio/office_names.py
doc_ver/folio/office_view.py
doc_ver/folio/onboarding.py
doc_ver/folio/powerpoint.py
doc_ver/folio/remote.py
doc_ver/folio/service.py
doc_ver/folio/session.py
doc_ver/folio/settings.py
doc_ver/folio/storage.py
doc_ver/folio/tests.py
doc_ver/folio/text_diff.py
doc_ver/folio/updates.py
doc_ver/folio/version.py
doc_ver/folio/window.py
doc_ver/folio/word_preview.py
doc_ver/folio/word_structure.py
doc_ver/folio/working_copy.py
doc_ver/launch.py
doc_ver/manage.py
doc_ver/packaging_hooks/hook-django.py
doc_ver/releases/__init__.py
doc_ver/releases/admin.py
doc_ver/releases/apps.py
doc_ver/releases/forms.py
doc_ver/releases/management/__init__.py
doc_ver/releases/management/commands/__init__.py
doc_ver/releases/management/commands/release.py
doc_ver/releases/management/commands/release_worker.py
doc_ver/releases/migrations/0001_initial.py
doc_ver/releases/migrations/0002_build_inputs.py
doc_ver/releases/migrations/0003_worker_operations_and_update_key.py
doc_ver/releases/migrations/__init__.py
doc_ver/releases/models.py
doc_ver/releases/services.py
doc_ver/releases/tests.py
doc_ver/releases/urls.py
doc_ver/releases/views.py
doc_ver/releases/worker.py
doc_ver/requirements.txt
doc_ver/static/dashboard/assets/css/app.min.css
doc_ver/static/dashboard/assets/css/fonts/tabler-icons8aff.ttf
doc_ver/static/dashboard/assets/css/fonts/tabler-icons8aff.woff2
doc_ver/static/dashboard/assets/css/fonts/tabler-iconsd41d.woff
doc_ver/static/dashboard/assets/css/vendors.min.css
doc_ver/static/dashboard/assets/data/translations/en.json
doc_ver/static/dashboard/assets/images/favicon.ico
doc_ver/static/dashboard/assets/images/flags/au.svg
doc_ver/static/dashboard/assets/images/flags/br.svg
doc_ver/static/dashboard/assets/images/flags/ca.svg
doc_ver/static/dashboard/assets/images/flags/de.svg
doc_ver/static/dashboard/assets/images/flags/es.svg
doc_ver/static/dashboard/assets/images/flags/fr.svg
doc_ver/static/dashboard/assets/images/flags/gb.svg
doc_ver/static/dashboard/assets/images/flags/in.svg
doc_ver/static/dashboard/assets/images/flags/it.svg
doc_ver/static/dashboard/assets/images/flags/jp.svg
doc_ver/static/dashboard/assets/images/flags/kr.svg
doc_ver/static/dashboard/assets/images/flags/nl.svg
doc_ver/static/dashboard/assets/images/flags/ru.svg
doc_ver/static/dashboard/assets/images/flags/se.svg
doc_ver/static/dashboard/assets/images/flags/us.svg
doc_ver/static/dashboard/assets/images/flags/za.svg
doc_ver/static/dashboard/assets/images/layouts/dark.svg
doc_ver/static/dashboard/assets/images/layouts/light.svg
doc_ver/static/dashboard/assets/images/layouts/sidebar-condensed.svg
doc_ver/static/dashboard/assets/images/layouts/sidenav-dark.svg
doc_ver/static/dashboard/assets/images/layouts/topbar-dark.svg
doc_ver/static/dashboard/assets/images/layouts/topbar-light.svg
doc_ver/static/dashboard/assets/images/logo-sm.png
doc_ver/static/dashboard/assets/images/qr.png
doc_ver/static/dashboard/assets/images/sign.png
doc_ver/static/dashboard/assets/images/stock/small-1.jpg
doc_ver/static/dashboard/assets/images/stock/small-10.jpg
doc_ver/static/dashboard/assets/images/stock/small-2.jpg
doc_ver/static/dashboard/assets/images/stock/small-3.jpg
doc_ver/static/dashboard/assets/images/stock/small-4.jpg
doc_ver/static/dashboard/assets/images/stock/small-5.jpg
doc_ver/static/dashboard/assets/images/stock/small-6.jpg
doc_ver/static/dashboard/assets/images/stock/small-7.jpg
doc_ver/static/dashboard/assets/images/stock/small-8.jpg
doc_ver/static/dashboard/assets/images/stock/small-9.jpg
doc_ver/static/dashboard/assets/images/themes/caffieine.svg
doc_ver/static/dashboard/assets/images/themes/corporate.svg
doc_ver/static/dashboard/assets/images/themes/flat.svg
doc_ver/static/dashboard/assets/images/themes/ghibli.svg
doc_ver/static/dashboard/assets/images/themes/leafline.svg
doc_ver/static/dashboard/assets/images/themes/material.svg
doc_ver/static/dashboard/assets/images/themes/nature.svg
doc_ver/static/dashboard/assets/images/themes/pastel.svg
doc_ver/static/dashboard/assets/images/themes/redshift.svg
doc_ver/static/dashboard/assets/images/themes/saas.svg
doc_ver/static/dashboard/assets/images/themes/shadcn.svg
doc_ver/static/dashboard/assets/images/themes/slack.svg
doc_ver/static/dashboard/assets/images/themes/spotify.svg
doc_ver/static/dashboard/assets/images/themes/vintage.svg
doc_ver/static/dashboard/assets/images/user-bg-pattern.png
doc_ver/static/dashboard/assets/images/users/user-2.png
doc_ver/static/dashboard/assets/js/agent_test.js
doc_ver/static/dashboard/assets/js/app.js
doc_ver/static/dashboard/assets/js/config.js
doc_ver/static/dashboard/assets/js/maps/canada.js
doc_ver/static/dashboard/assets/js/maps/in-mill-en.js
doc_ver/static/dashboard/assets/js/maps/iraq.js
doc_ver/static/dashboard/assets/js/maps/leaflet-data.js
doc_ver/static/dashboard/assets/js/maps/russia.js
doc_ver/static/dashboard/assets/js/maps/spain.js
doc_ver/static/dashboard/assets/js/maps/us-aea-en.js
doc_ver/static/dashboard/assets/js/maps/us-lcc-en.js
doc_ver/static/dashboard/assets/js/maps/us-mill-en.js
doc_ver/static/dashboard/assets/js/maps/world-merc.js
doc_ver/static/dashboard/assets/js/maps/world.js
doc_ver/static/dashboard/assets/js/pages/auth-password.js
doc_ver/static/dashboard/assets/js/pages/auth-two-factor.js
doc_ver/static/dashboard/assets/js/pages/calendar.js
doc_ver/static/dashboard/assets/js/pages/chart-area.js
doc_ver/static/dashboard/assets/js/pages/chart-bar.js
doc_ver/static/dashboard/assets/js/pages/chart-line.js
doc_ver/static/dashboard/assets/js/pages/chart-other.js
doc_ver/static/dashboard/assets/js/pages/dashboard.js
doc_ver/static/dashboard/assets/js/pages/datatables-ajax.js
doc_ver/static/dashboard/assets/js/pages/datatables-checkbox-select.js
doc_ver/static/dashboard/assets/js/pages/datatables-child-rows.js
doc_ver/static/dashboard/assets/js/pages/datatables-export-data.js
doc_ver/static/dashboard/assets/js/pages/datatables-javascript-source.js
doc_ver/static/dashboard/assets/js/pages/datatables-rendering.js
doc_ver/static/dashboard/assets/js/pages/datatables-select.js
doc_ver/static/dashboard/assets/js/pages/datatables-show-hide-columns.js
doc_ver/static/dashboard/assets/js/pages/flags-listing.js
doc_ver/static/dashboard/assets/js/pages/form-choice.js
doc_ver/static/dashboard/assets/js/pages/form-fileupload.js
doc_ver/static/dashboard/assets/js/pages/form-quilljs.js
doc_ver/static/dashboard/assets/js/pages/form-typehead.js
doc_ver/static/dashboard/assets/js/pages/form-wizard.js
doc_ver/static/dashboard/assets/js/pages/maps-leaflet.js
doc_ver/static/dashboard/assets/js/pages/maps-vector.js
doc_ver/static/dashboard/assets/js/vendors.min.js
doc_ver/static/dashboard/assets/plugins/choices/choices.min.js
doc_ver/static/dashboard/assets/plugins/datatables/buttons.bootstrap5.min.css
doc_ver/static/dashboard/assets/plugins/datatables/buttons.bootstrap5.min.js
doc_ver/static/dashboard/assets/plugins/datatables/buttons.html5.min.js
doc_ver/static/dashboard/assets/plugins/datatables/buttons.print.min.js
doc_ver/static/dashboard/assets/plugins/datatables/dataTables.bootstrap5.min.js
doc_ver/static/dashboard/assets/plugins/datatables/dataTables.buttons.min.js
doc_ver/static/dashboard/assets/plugins/datatables/dataTables.min.js
doc_ver/static/dashboard/assets/plugins/datatables/dataTables.responsive.min.js
doc_ver/static/dashboard/assets/plugins/datatables/dataTables.select.min.js
doc_ver/static/dashboard/assets/plugins/datatables/jszip.min.js
doc_ver/static/dashboard/assets/plugins/datatables/pdfmake.min.js
doc_ver/static/dashboard/assets/plugins/datatables/responsive.bootstrap5.min.css
doc_ver/static/dashboard/assets/plugins/datatables/responsive.bootstrap5.min.js
doc_ver/static/dashboard/assets/plugins/datatables/select.bootstrap5.min.css
doc_ver/static/dashboard/assets/plugins/datatables/select.bootstrap5.min.js
doc_ver/static/dashboard/assets/plugins/datatables/vfs_fonts.js
doc_ver/static/dashboard/assets/plugins/dropzone/dropzone-min.js
doc_ver/static/dashboard/assets/plugins/dropzone/dropzone.css
doc_ver/static/dashboard/assets/plugins/fullcalendar/index.global.min.js
doc_ver/static/dashboard/assets/plugins/handlebars/handlebars.min.js
doc_ver/static/dashboard/assets/plugins/jsvectormap/jsvectormap.min.css
doc_ver/static/dashboard/assets/plugins/jsvectormap/jsvectormap.min.js
doc_ver/static/dashboard/assets/plugins/leaflet/images/layers-2x.png
doc_ver/static/dashboard/assets/plugins/leaflet/images/layers.png
doc_ver/static/dashboard/assets/plugins/leaflet/images/marker-icon.png
doc_ver/static/dashboard/assets/plugins/leaflet/leaflet.css
doc_ver/static/dashboard/assets/plugins/leaflet/leaflet.js
doc_ver/static/dashboard/assets/plugins/lucide/lucide.min.js
doc_ver/static/dashboard/assets/plugins/quill/quill.bubble.css
doc_ver/static/dashboard/assets/plugins/quill/quill.core.css
doc_ver/static/dashboard/assets/plugins/quill/quill.js
doc_ver/static/dashboard/assets/plugins/quill/quill.snow.css
doc_ver/static/dashboard/assets/plugins/typeahead/typeahead.bundle.min.js
doc_ver/templates/dashboard/account_base.html
doc_ver/templates/dashboard/account_fields.html
doc_ver/templates/dashboard/account_form.html
doc_ver/templates/dashboard/base.html
doc_ver/templates/dashboard/branches.html
doc_ver/templates/dashboard/changes.html
doc_ver/templates/dashboard/clone.html
doc_ver/templates/dashboard/collaboration.html
doc_ver/templates/dashboard/collaborators.html
doc_ver/templates/dashboard/dashboard.html
doc_ver/templates/dashboard/desktop_consent.html
doc_ver/templates/dashboard/desktop_failure.html
doc_ver/templates/dashboard/excel.html
doc_ver/templates/dashboard/fields.html
doc_ver/templates/dashboard/form.html
doc_ver/templates/dashboard/history.html
doc_ver/templates/dashboard/invitation_list.html
doc_ver/templates/dashboard/list.html
doc_ver/templates/dashboard/organization.html
doc_ver/templates/dashboard/preview.html
doc_ver/templates/dashboard/repository.html
doc_ver/templates/dashboard/reset_done.html
doc_ver/templates/dashboard/reset_email.txt
doc_ver/templates/dashboard/reset_form.html
doc_ver/templates/dashboard/sent.html
doc_ver/templates/dashboard/settings.html
doc_ver/templates/dashboard/usage.html
doc_ver/templates/releases/dashboard.html
doc_ver/templates/releases/detail.html
doc_ver/templates/website/about.html
doc_ver/templates/website/base.html
doc_ver/templates/website/contact.html
doc_ver/templates/website/downloads.html
doc_ver/templates/website/home.html
doc_ver/templates/website/robots.txt
doc_ver/tests/__init__.py
doc_ver/tests/editor_check.ps1
doc_ver/tests/editor_check.py
doc_ver/tests/excel_browser_check.py
doc_ver/tests/linux_packaged_check.py
doc_ver/tests/packaged_check.py
doc_ver/tests/test_desktop.py
doc_ver/tests/test_excel.py
doc_ver/tests/test_excel_workflow.py
doc_ver/tests/test_format_comparison.py
doc_ver/tests/test_granular.py
doc_ver/tests/test_linux.py
doc_ver/tests/test_migration_history.py
doc_ver/tests/test_office_branches.py
doc_ver/tests/test_workflow.py
doc_ver/user/__init__.py
doc_ver/user/accounts.py
doc_ver/user/activity.py
doc_ver/user/admin.py
doc_ver/user/api.py
doc_ver/user/apps.py
doc_ver/user/collaboration.py
doc_ver/user/collaboration_views.py
doc_ver/user/context_processors.py
doc_ver/user/copies.py
doc_ver/user/desktop_auth.py
doc_ver/user/forms.py
doc_ver/user/graph.py
doc_ver/user/management/__init__.py
doc_ver/user/management/commands/__init__.py
doc_ver/user/management/commands/purge_expired_accounts.py
doc_ver/user/management/commands/runserver.py
doc_ver/user/migrations/0001_initial.py
doc_ver/user/migrations/0002_account_bio_account_timezone_account_updated_at_and_more.py
doc_ver/user/migrations/0003_desktopsession.py
doc_ver/user/migrations/0004_repositorygraph_graphobject.py
doc_ver/user/migrations/0005_mergerequest.py
doc_ver/user/migrations/0006_graphobject_storage_alias_graphobject_storage_name.py
doc_ver/user/migrations/0007_pendingobjectdeletion.py
doc_ver/user/migrations/0008_organizationinvitation_organizationmembership_and_more.py
doc_ver/user/migrations/0009_preserve_repository_metadata.py
doc_ver/user/migrations/0010_owner_namespaces.py
doc_ver/user/migrations/0011_reserve_existing_namespaces.py
doc_ver/user/migrations/__init__.py
doc_ver/user/models.py
doc_ver/user/namespaces.py
doc_ver/user/object_store.py
doc_ver/user/packages.py
doc_ver/user/permissions.py
doc_ver/user/pictures.py
doc_ver/user/repo_views.py
doc_ver/user/repositories.py
doc_ver/user/reviews.py
doc_ver/user/sms.py
doc_ver/user/static/user/default-profile.svg
doc_ver/user/static/user/excel.css
doc_ver/user/static/user/excel.js
doc_ver/user/static/user/folio.css
doc_ver/user/static/user/forms.js
doc_ver/user/test_collaboration.py
doc_ver/user/test_excel.py
doc_ver/user/test_graph.py
doc_ver/user/test_runner.py
doc_ver/user/test_sync.py
doc_ver/user/tests.py
doc_ver/user/upload_handlers.py
doc_ver/user/urls.py
doc_ver/user/validation.py
doc_ver/user/views.py
doc_ver/website/__init__.py
doc_ver/website/admin.py
doc_ver/website/apps.py
doc_ver/website/forms.py
doc_ver/website/middleware.py
doc_ver/website/migrations/0001_initial.py
doc_ver/website/migrations/__init__.py
doc_ver/website/models.py
doc_ver/website/releases.py
doc_ver/website/sitemaps.py
doc_ver/website/tests.py
doc_ver/website/urls.py
doc_ver/website/views.py
docker/.dockerignore
docker/Dockerfile
docker/build-desktop.py
docker/build-icu.sh
docker/builder-entrypoint.sh
docker/bundle-policy.py
docker/docver-build-worker.service
docker/icu-forwarder.py
docker/nginx-releases.conf
docker/requirements.backend.txt
docker/requirements.desktop.txt
docker/smoke.spec
docker/validate-toolchain.py
docs/build-architecture-changes.md
docs/desktop-improvements.md
docs/format-comparison.md
docs/production-fix-validation.md
docs/self-hosted-releases.md
docs/sqlite-deployment-validation.md
docs/ubuntu-production.md
docs/unified-builder-validation.md
docs/unified-builder.md
docs/validation.md
scripts/build-all.sh
scripts/build-icon.py
scripts/build-linux.sh
scripts/build-windows.sh
scripts/cancel-build.sh
scripts/check-windows-installer.ps1
scripts/cleanup-releases.sh
scripts/enable-https.sh
scripts/host-manage.sh
scripts/install-nginx.py
scripts/prepare-builder.py
scripts/prepare-builders.sh
scripts/provision-host.py
scripts/publish-release.sh
scripts/release-command.sh
scripts/rollback-release.sh
scripts/select-build.py
scripts/setup-ubuntu.sh
scripts/test-all.py
scripts/test-builder.py
scripts/test-sqlite-deployment.py
scripts/verify-clean-checkout.py
scripts/verify-source.py
```

## Appendix B. Declared model field catalog
Extracted from model source without database access. Django adds implicit primary keys, foreign-key indexes, and multi-table inheritance links. `Account` also inherits Django authentication fields; invitation subclasses inherit the abstract invitation fields. See section 5 for relationships and transactional semantics.
### Repository

Source: `doc_ver/folio/models.py:4`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| desktop_description | `models.TextField(blank=True)` |
| publish_public | `models.BooleanField(default=False)` |
| remote_url | `models.URLField(blank=True)` |
| remote_refs | `models.JSONField(default=dict)` |
| active_branch | `models.CharField(max_length=100, default='main')` |
| root_path | `models.TextField(unique=True)` |
| name | `models.TextField()` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
### Stash

Source: `doc_ver/folio/models.py:15`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(Repository, on_delete=models.CASCADE)` |
| branch_name | `models.TextField()` |
| base_files | `models.JSONField()` |
| working_files | `models.JSONField()` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
### TrackedFile

Source: `doc_ver/folio/models.py:23`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(Repository, on_delete=models.PROTECT)` |
| file_path | `models.TextField()` |
| file_name | `models.TextField()` |
| current_hash | `models.CharField(max_length=64, blank=True)` |
| status | `models.CharField(max_length=16)` |
| pending | `models.JSONField(default=list)` |
| previous_path | `models.TextField(blank=True)` |

Metadata: `unique_together = [('repository', 'file_path')]`.
### Snapshot

Source: `doc_ver/folio/models.py:36`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| file | `models.ForeignKey(TrackedFile, on_delete=models.PROTECT)` |
| snapshot_path | `models.TextField()` |
| content_hash | `models.CharField(max_length=64, db_index=True)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
### Commit

Source: `doc_ver/folio/models.py:43`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| author_name | `models.CharField(max_length=200, blank=True)` |
| author_email | `models.EmailField(blank=True)` |
| repository | `models.ForeignKey(Repository, on_delete=models.PROTECT)` |
| commit_message | `models.TextField()` |
| wire_key | `models.CharField(max_length=64, blank=True, db_index=True)` |
| merge_parent | `models.ForeignKey('self', null=True, related_name='+', on_delete=models.PROTECT)` |
| description | `models.TextField(blank=True)` |
| parent_commit | `models.ForeignKey('self', null=True, on_delete=models.PROTECT)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
### CommitFile

Source: `doc_ver/folio/models.py:55`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| commit | `models.ForeignKey(Commit, on_delete=models.PROTECT)` |
| file | `models.ForeignKey(TrackedFile, on_delete=models.PROTECT)` |
| snapshot | `models.ForeignKey(Snapshot, null=True, on_delete=models.PROTECT)` |
| change_type | `models.CharField(max_length=16)` |
| previous_path | `models.TextField(blank=True)` |

Metadata: `unique_together = [('commit', 'file')]`.
### DocumentChange

Source: `doc_ver/folio/models.py:66`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| entry | `models.ForeignKey(CommitFile, on_delete=models.PROTECT)` |
| snapshot | `models.ForeignKey(Snapshot, null=True, on_delete=models.PROTECT)` |
| change_type | `models.TextField()` |
| element_type | `models.TextField()` |
| element_location | `models.TextField()` |
| old_content | `models.TextField()` |
| new_content | `models.TextField()` |
### Branch

Source: `doc_ver/folio/models.py:76`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(Repository, on_delete=models.CASCADE)` |
| name | `models.CharField(max_length=100)` |
| head | `models.ForeignKey(Commit, null=True, on_delete=models.PROTECT)` |

Metadata: `unique_together = [('repository', 'name')]`.
### Account

Source: `doc_ver/user/models.py:11`. Bases: `AbstractUser`.

| Field | Declaration |
|---|---|
| email | `models.EmailField(unique=True)` |
| mobile | `models.CharField(max_length=16, unique=True)` |
| status | `models.CharField(max_length=20, choices=State, default=State.ACTIVE)` |
| bio | `models.TextField(blank=True)` |
| timezone | `models.CharField(max_length=64, default='UTC')` |
| updated_at | `models.DateTimeField(auto_now=True)` |
| session_epoch | `models.UUIDField(default=uuid.uuid4)` |
| picture | `models.BinaryField(default=bytes, blank=True)` |

Metadata: `constraints = [models.UniqueConstraint(Lower('username'), name='account_login_name'), models.UniqueConstraint(Lower('email'), name='account_email')]`.
### DeletionRequest

Source: `doc_ver/user/models.py:46`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| account | `models.OneToOneField(Account, on_delete=models.CASCADE)` |
| requested | `models.DateTimeField()` |
| expires | `models.DateTimeField(db_index=True)` |
### DeletedAccount

Source: `doc_ver/user/models.py:52`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| status | `models.CharField(max_length=8, default='DELETED')` |
| completed | `models.DateTimeField(auto_now_add=True)` |
### ManagedRepository

Source: `doc_ver/user/models.py:57`. Bases: `Repository`.

| Field | Declaration |
|---|---|
| owner | `models.ForeignKey(Account, null=True, blank=True, on_delete=models.CASCADE, related_name='repositories')` |
| organization | `models.ForeignKey('Organization', null=True, blank=True, on_delete=models.PROTECT, related_name='repositories')` |
| created_by | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name='created_repositories')` |
| visibility | `models.CharField(max_length=8, default='private', choices=[(v, v.title()) for v in ('private', 'public', 'internal')])` |
| default_branch | `models.CharField(max_length=100, default='main')` |
| name_key | `models.CharField(max_length=150)` |
| description | `models.TextField(blank=True)` |
| public | `models.BooleanField(default=False)` |
| status | `models.CharField(max_length=16, default='ACTIVE')` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['owner', 'name_key'], name='owner_repo_name'), models.UniqueConstraint(fields=['organization', 'name_key'], name='org_repo_name'), models.CheckConstraint(condition=models.Q(owner__isnull=False, organization__isnull=True) &#124; models.Q(owner__isnull=True, organization__isnull=False), name='repo_exactly_one_owner'), models.CheckConstraint(condition=~models.Q(visibility='internal', organization__isnull=True), name='internal_requires_org')]`.
### Collaborator

Source: `doc_ver/user/models.py:80`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| role | `models.CharField(max_length=8, choices=Role)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['repository', 'account'], name='repo_member')]`.
### RepositoryVisit

Source: `doc_ver/user/models.py:96`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| accessed | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['repository', 'account'], name='repository_visit')]`.
### Version

Source: `doc_ver/user/models.py:105`. Bases: `Snapshot`.

| Field | Declaration |
|---|---|
| data | `models.BinaryField()` |
| size | `models.PositiveBigIntegerField()` |
| message | `models.CharField(max_length=240)` |
| author | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)` |
| approved_by | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name='+')` |
| approved | `models.BooleanField(default=False)` |
### Activity

Source: `doc_ver/user/models.py:114`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| actor | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| repository | `models.ForeignKey(ManagedRepository, null=True, on_delete=models.SET_NULL)` |
| action | `models.CharField(max_length=40)` |
| created | `models.DateTimeField(auto_now_add=True)` |

Metadata: `indexes = [models.Index(fields=['actor', 'created'])]`.
### Verification

Source: `doc_ver/user/models.py:124`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| field | `models.CharField(max_length=8)` |
| target | `models.CharField(max_length=254)` |
| digest | `models.CharField(max_length=128)` |
| expires | `models.DateTimeField()` |
| attempts | `models.PositiveSmallIntegerField(default=0)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['account', 'field'], name='contact_challenge')]`.
### LoginWindow

Source: `doc_ver/user/models.py:136`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| key | `models.CharField(max_length=64, primary_key=True)` |
| attempts | `models.PositiveIntegerField(default=0)` |
| expires | `models.DateTimeField(db_index=True)` |
### DesktopToken

Source: `doc_ver/user/models.py:142`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| digest | `models.CharField(max_length=64, primary_key=True)` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| expires | `models.DateTimeField()` |
| session_hash | `models.CharField(max_length=64)` |
### DesktopSession

Source: `doc_ver/user/models.py:150`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| epoch | `models.CharField(max_length=128)` |
| code | `models.CharField(max_length=128, null=True, unique=True)` |
| challenge | `models.CharField(max_length=64)` |
| access | `models.CharField(max_length=128, null=True, unique=True)` |
| refresh | `models.CharField(max_length=128, null=True, unique=True)` |
| access_expires | `models.DateTimeField(null=True)` |
| expires | `models.DateTimeField()` |
### RepositoryGraph

Source: `doc_ver/user/models.py:161`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.OneToOneField(ManagedRepository, on_delete=models.CASCADE)` |
| nodes | `models.JSONField(default=dict)` |
| refs | `models.JSONField(default=dict)` |
### GraphObject

Source: `doc_ver/user/models.py:167`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| storage_alias | `models.CharField(max_length=100, blank=True)` |
| storage_name | `models.TextField(blank=True)` |
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| digest | `models.CharField(max_length=64)` |
| data | `models.BinaryField()` |
| size | `models.PositiveIntegerField()` |

Metadata: `unique_together = [('repository', 'digest')]`.
### PendingObjectDeletion

Source: `doc_ver/user/models.py:179`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| storage_alias | `models.CharField(max_length=100)` |
| storage_name | `models.TextField()` |
### MergeRequest

Source: `doc_ver/user/models.py:184`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| author | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)` |
| source | `models.CharField(max_length=100)` |
| target | `models.CharField(max_length=100)` |
| source_head | `models.CharField(max_length=64)` |
| target_head | `models.CharField(max_length=64)` |
| status | `models.CharField(max_length=12, default='Open')` |
| created | `models.DateTimeField(auto_now_add=True)` |
### Organization

Source: `doc_ver/user/models.py:195`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| name | `models.CharField(max_length=150)` |
| slug | `models.SlugField(max_length=150, unique=True)` |
| email | `models.EmailField()` |
| description | `models.TextField(blank=True)` |
| logo | `models.BinaryField(default=bytes, blank=True)` |
| website | `models.URLField(blank=True)` |
| visibility | `models.CharField(max_length=8, default='private', choices=[('private', 'Private'), ('public', 'Public')])` |
| default_permission | `models.CharField(max_length=8, blank=True, default='', choices=[('', 'None'), *Collaborator.Role.choices])` |
| members_can_create | `models.BooleanField(default=False)` |
| repository_limit | `models.PositiveIntegerField(default=100)` |
| member_limit | `models.PositiveIntegerField(default=100)` |
| storage_limit | `models.PositiveBigIntegerField(default=2 * 1024 ** 3)` |
| created_by | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)` |
| created | `models.DateTimeField(auto_now_add=True)` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(Lower('slug'), name='organization_slug_ci')]`.
### OrganizationMembership

Source: `doc_ver/user/models.py:226`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| organization | `models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='memberships')` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE, related_name='organization_memberships')` |
| role | `models.CharField(max_length=8, choices=Role, default=Role.MEMBER)` |
| created | `models.DateTimeField(auto_now_add=True)` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['organization', 'account'], name='org_member_unique')]`.
### OrganizationTeam

Source: `doc_ver/user/models.py:242`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| organization | `models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='teams')` |
| name | `models.CharField(max_length=150)` |
| slug | `models.SlugField(max_length=150)` |
| description | `models.TextField(blank=True)` |
| visibility | `models.CharField(max_length=8, default='visible', choices=[('visible', 'Visible'), ('secret', 'Secret')])` |
| created_by | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)` |
| created | `models.DateTimeField(auto_now_add=True)` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['organization', 'slug'], name='org_team_slug')]`.
### TeamMembership

Source: `doc_ver/user/models.py:256`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| team | `models.ForeignKey(OrganizationTeam, on_delete=models.CASCADE, related_name='memberships')` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| maintainer | `models.BooleanField(default=False)` |
| created | `models.DateTimeField(auto_now_add=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['team', 'account'], name='team_member_unique')]`.
### TeamRepositoryPermission

Source: `doc_ver/user/models.py:266`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| team | `models.ForeignKey(OrganizationTeam, on_delete=models.CASCADE)` |
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| role | `models.CharField(max_length=8, choices=Collaborator.Role)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['team', 'repository'], name='team_repo_unique')]`.
### Invitation

Source: `doc_ver/user/models.py:275`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| email | `models.EmailField(db_index=True)` |
| token | `models.UUIDField(default=uuid.uuid4, unique=True, editable=False)` |
| status | `models.CharField(max_length=10, choices=Status, default=Status.PENDING)` |
| expires | `models.DateTimeField()` |
| invited_by | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name='+')` |
| created | `models.DateTimeField(auto_now_add=True)` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `abstract = True`.
### OrganizationInvitation

Source: `doc_ver/user/models.py:294`. Bases: `Invitation`.

| Field | Declaration |
|---|---|
| organization | `models.ForeignKey(Organization, on_delete=models.CASCADE)` |
| role | `models.CharField(max_length=8, choices=OrganizationMembership.Role, default='member')` |
### RepositoryInvitation

Source: `doc_ver/user/models.py:299`. Bases: `Invitation`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| role | `models.CharField(max_length=8, choices=Collaborator.Role, default='read')` |
### RepositoryTransfer

Source: `doc_ver/user/models.py:304`. Bases: `Invitation`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| destination_account | `models.ForeignKey(Account, null=True, blank=True, on_delete=models.CASCADE, related_name='incoming_transfers')` |
| destination_organization | `models.ForeignKey(Organization, null=True, blank=True, on_delete=models.CASCADE)` |
| source_owner_id | `models.PositiveBigIntegerField(null=True)` |
| source_organization_id | `models.PositiveBigIntegerField(null=True)` |

Metadata: `constraints = [models.CheckConstraint(condition=models.Q(destination_account__isnull=False, destination_organization__isnull=True) &#124; models.Q(destination_account__isnull=True, destination_organization__isnull=False), name='transfer_one_destination')]`.
### BranchProtectionRule

Source: `doc_ver/user/models.py:315`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| repository | `models.ForeignKey(ManagedRepository, on_delete=models.CASCADE)` |
| pattern | `models.CharField(max_length=100)` |
| prevent_direct_push | `models.BooleanField(default=True)` |
| require_merge_request | `models.BooleanField(default=True)` |
| minimum_approvals | `models.PositiveSmallIntegerField(default=1)` |
| prevent_self_approval | `models.BooleanField(default=True)` |
| prevent_deletion | `models.BooleanField(default=True)` |
| allowed_pushers | `models.ManyToManyField(Account, blank=True, related_name='+')` |
| allowed_mergers | `models.ManyToManyField(Account, blank=True, related_name='+')` |
| updated | `models.DateTimeField(auto_now=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['repository', 'pattern'], name='branch_rule_unique')]`.
### MergeApproval

Source: `doc_ver/user/models.py:331`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| request | `models.ForeignKey(MergeRequest, on_delete=models.CASCADE, related_name='approvals')` |
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| source_head | `models.CharField(max_length=64)` |
| target_head | `models.CharField(max_length=64)` |
| created | `models.DateTimeField(auto_now_add=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['request', 'account'], name='merge_approval_unique')]`.
### AuditLog

Source: `doc_ver/user/models.py:342`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| actor | `models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)` |
| organization | `models.ForeignKey(Organization, null=True, on_delete=models.SET_NULL)` |
| repository | `models.ForeignKey(ManagedRepository, null=True, on_delete=models.SET_NULL)` |
| action | `models.CharField(max_length=100)` |
| resource | `models.CharField(max_length=254)` |
| previous | `models.JSONField(default=dict)` |
| updated | `models.JSONField(default=dict)` |
| created | `models.DateTimeField(auto_now_add=True, db_index=True)` |
### Notification

Source: `doc_ver/user/models.py:353`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| account | `models.ForeignKey(Account, on_delete=models.CASCADE)` |
| message | `models.CharField(max_length=254)` |
| url | `models.CharField(max_length=254, blank=True)` |
| read | `models.BooleanField(default=False)` |
| created | `models.DateTimeField(auto_now_add=True)` |
### OwnerNamespace

Source: `doc_ver/user/models.py:361`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| key | `models.CharField(max_length=150, primary_key=True)` |
| account | `models.OneToOneField(Account, null=True, blank=True, on_delete=models.CASCADE)` |
| organization | `models.OneToOneField(Organization, null=True, blank=True, on_delete=models.CASCADE)` |

Metadata: `constraints = [models.CheckConstraint(condition=models.Q(account__isnull=False, organization__isnull=True) &#124; models.Q(account__isnull=True, organization__isnull=False), name='namespace_one_owner')]`.
### ApplicationRelease

Source: `doc_ver/releases/models.py:11`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| version | `models.CharField(max_length=40, unique=True, validators=[version_validator])` |
| title | `models.CharField(max_length=160)` |
| notes | `models.TextField(blank=True)` |
| channel | `models.CharField(max_length=8, choices=[(s, s.title()) for s in ('stable', 'beta', 'alpha')], default='stable')` |
| status | `models.CharField(max_length=12, choices=[(s, s.title()) for s in ('draft', 'published', 'withdrawn')], default='draft')` |
| created_by | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
| published_at | `models.DateTimeField(null=True, blank=True)` |
| is_latest | `models.BooleanField(default=False)` |
| mandatory_update | `models.BooleanField(default=False)` |
| manifest | `models.JSONField(default=dict, blank=True)` |

Metadata: `ordering = ['-created_at', '-pk']`.

Metadata: `constraints = [models.UniqueConstraint(fields=['channel'], condition=Q(is_latest=True), name='one_latest_per_channel'), models.CheckConstraint(condition=Q(is_latest=False) &#124; Q(status='published'), name='latest_is_published')]`.
### ReleaseArtifact

Source: `doc_ver/releases/models.py:33`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| release | `models.ForeignKey(ApplicationRelease, on_delete=models.CASCADE, related_name='artifacts')` |
| platform | `models.CharField(max_length=8, choices=PLATFORMS)` |
| architecture | `models.CharField(max_length=8, default='x64', choices=[('x64', 'x64')])` |
| filename | `models.CharField(max_length=100)` |
| relative_path | `models.CharField(max_length=200)` |
| file_size | `models.PositiveBigIntegerField()` |
| sha256 | `models.CharField(max_length=64, validators=[RegexValidator('\\A[0-9a-f]{64}\\Z')])` |
| update_key_sha256 | `models.CharField(max_length=64, blank=True)` |
| download_count | `models.PositiveBigIntegerField(default=0)` |
| build_status | `models.CharField(max_length=12, default='succeeded', choices=STATES)` |
| packaging | `models.CharField(max_length=8, default='onefile', choices=[('onefile', 'Single file'), ('onedir', 'Directory archive')])` |
| validation_notes | `models.TextField(blank=True, help_text='Record native OS launch and workflow test results before publishing.')` |
| validated_at | `models.DateTimeField(null=True, blank=True)` |
| validated_by | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['release', 'platform', 'architecture'], name='release_platform_arch')]`.
### BuildJob

Source: `doc_ver/releases/models.py:54`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| release | `models.ForeignKey(ApplicationRelease, on_delete=models.CASCADE, related_name='jobs')` |
| platform | `models.CharField(max_length=8, choices=PLATFORMS)` |
| source_commit | `models.CharField(max_length=40, validators=[RegexValidator('\\A[0-9a-f]{40}\\Z')])` |
| builder_image | `models.CharField(max_length=255, blank=True)` |
| server_url | `models.URLField(blank=True)` |
| packaging | `models.CharField(max_length=8, default='onefile', choices=[('onefile', 'Single file'), ('onedir', 'Directory archive')])` |
| status | `models.CharField(max_length=12, choices=STATES, default='queued', db_index=True)` |
| started_at | `models.DateTimeField(null=True)` |
| completed_at | `models.DateTimeField(null=True)` |
| duration | `models.DurationField(null=True)` |
| log_path | `models.CharField(max_length=100, blank=True)` |
| error | `models.TextField(blank=True)` |
| cancel_requested | `models.BooleanField(default=False)` |
| requested_by | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |

Metadata: `constraints = [models.UniqueConstraint(fields=['release', 'platform'], condition=Q(status__in=['queued', 'running']), name='one_active_platform_build')]`.

Metadata: `ordering = ['created_at', 'pk']`.
### DownloadLog

Source: `doc_ver/releases/models.py:76`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| artifact | `models.ForeignKey(ReleaseArtifact, on_delete=models.CASCADE)` |
| timestamp | `models.DateTimeField(auto_now_add=True, db_index=True)` |
| user | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| status | `models.CharField(max_length=20, default='authorized')` |
### ReleaseOperation

Source: `doc_ver/releases/models.py:83`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| release | `models.ForeignKey(ApplicationRelease, null=True, on_delete=models.SET_NULL, related_name='operations')` |
| action | `models.CharField(max_length=12, choices=[('publish', 'Publish'), ('delete', 'Delete')])` |
| status | `models.CharField(max_length=12, choices=STATES, default='queued', db_index=True)` |
| requested_by | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
| completed_at | `models.DateTimeField(null=True)` |
| error | `models.TextField(blank=True)` |

Metadata: `ordering = ['created_at', 'pk']`.

Metadata: `constraints = [models.UniqueConstraint(fields=['release'], condition=Q(status__in=['queued', 'running']), name='one_active_release_operation')]`.
### ReleaseActivity

Source: `doc_ver/releases/models.py:98`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| release | `models.ForeignKey(ApplicationRelease, null=True, on_delete=models.SET_NULL)` |
| actor | `models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)` |
| action | `models.CharField(max_length=40)` |
| detail | `models.TextField(blank=True)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
### ContactInquiry

Source: `doc_ver/website/models.py:4`. Bases: `models.Model`.

| Field | Declaration |
|---|---|
| full_name | `models.CharField(max_length=120)` |
| email | `models.EmailField()` |
| mobile_number | `models.CharField(max_length=32, blank=True)` |
| subject | `models.CharField(max_length=180)` |
| inquiry_type | `models.CharField(max_length=16, choices=Type)` |
| message | `models.TextField(max_length=5000)` |
| status | `models.CharField(max_length=16, choices=Status, default=Status.PENDING)` |
| created_at | `models.DateTimeField(auto_now_add=True)` |
| updated_at | `models.DateTimeField(auto_now=True)` |
