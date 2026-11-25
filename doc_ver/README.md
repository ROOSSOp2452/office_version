# Folio History

Folio History is a native Windows application for tracking DOCX documents edited in external programs. It uses PySide6 for the interface, Watchdog for filesystem notifications, and Django's ORM with SQLite in the desktop process. Local operations work offline.

For the web dashboard, desktop synchronization, deployment settings and test commands, see [Django account and repository server](#django-account-and-repository-server).

## Run the Windows build

Open `dist\FolioHistory\FolioHistory.exe`. When distributing the application, copy the **entire FolioHistory folder**, including `_internal`. The packaged app includes Python and its runtime libraries.

1. Choose **Add folder…** and select an existing document folder, or choose **Create repository** for a new empty folder. Folio scans subfolders and commits an initial baseline.
2. Open a tracked document in your usual editor. Change a line, add another, then save. Leave Folio running while you work, or reopen it to rescan after an offline edit.
3. Select the file in **Changes**. The two location numbers refer to positions in the original and revised documents, starting at 1. Double-click a row to read its full contents.
4. Enter a message and choose **Commit all changes**. This includes new documents, shown as **Untracked** until their first **Added** commit. A change during commit review requires a fresh review.
5. In **History**, choose the **From** and **To** commits, then **Compare**. The file selector beneath the commit selectors lists the files changed in the destination commit. The bottom selector includes every document present at that commit.
6. Choose a version in the bottom selector and click **Restore document…**. Confirm to restore that document at its historical path. Commit pending edits or deletions affecting that path first. Restoration becomes a working change against the current commit. Commit it explicitly to record it.

Use the repository selector to switch folders. **Settings…** shows the active folder, history location and fallback scan interval. Closing the window stops monitoring.

## Install and build from source

Use 64-bit Windows with Python 3.12. From the project folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launch.py
```

Build the windowed executable with:

```powershell
.\.venv\Scripts\python.exe build_exe.py
```

Close the packaged application before rebuilding. PyInstaller replaces the generated distribution folder on a rebuild. The source and packaged versions use the same per-user history store by default.

## Storage and recovery

The application creates `%LOCALAPPDATA%\FolioHistory` on first launch. It contains the SQLite database, SHA-256 objects and application log. The `FOLIO_HOME` environment variable selects an alternate store before startup. Keep the store separate from tracked folders. To back up repository history, close Folio and copy the whole store. Back up the working folders separately to preserve edits since the last scan.

Each commit has a parent, timestamp and complete manifest. Identical DOCX byte streams share a stored object across files and commits. The app validates hashes on reads and keeps the entire original DOCX package. Working changes and their semantic differences are cached separately. The POC retains cached objects, so repeated editing increases disk usage. The store uses local filesystem hard links when publishing new objects and is intended for an NTFS Windows profile.

Watchdog events trigger a debounced background scan. Folio checks directory inventories across a quiet interval, hashes complete files, validates changed DOCX packages and checks the inventory again. Temporary Office names are ignored. A locked or incomplete file postpones the scan, including other changes in the same scan, and the app retries. A periodic full scan also detects missed events. Only the selected repository is monitored live.

Restore verifies the stored SHA-256 before writing. For an existing file it uses Windows ReplaceFileW to preserve displaced bytes until it verifies their hash. If another editor changed the file during replacement, Folio reports the path of the preserved backup.

## Comparison scope

Body text is compared line by line. Enter and Shift+Enter each start a numbered line, including blank lines. Automatic wrapping depends on the editor layout and stays within the same numbered line. Table comparisons use top-level cell text. Image comparison tracks embedded media part names and hashes. Header, footer, formatting, comments, tracked revisions and drawing layout can affect the file hash without producing a semantic diff. Complete snapshots retain those features. Exact line moves and unique same-content file renames are inferred. An edited rename or ambiguous duplicate may appear as a deletion and an addition. Text comparison aligns unmatched lines within each changed block.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m tests.packaged_check
.\.venv\Scripts\python.exe -m tests.editor_check
```

The suite uses disposable stores and documents. It covers the desktop workflow, snapshots, change detection, stable atomic replacement, repeated scans, history, comparison, restart, stale commit review and safe restoration. After building, the packaged check launches the EXE twice and verifies that its background scanner detects an external edit. The editor check drives installed Microsoft Word through COM, checks the observed edit, commits, restores and reopens the document. An installation exposing the WPS Writer COM interface can use `python -m tests.editor_check kwps.Application`.

For a manual compatibility check, use a disposable document with text, an image and a table. Initialize its folder, save an edit in Word, inspect the diff and commit. Restore the baseline and reopen it in Word. Commit the restoration, then repeat the same sequence on the same document using WPS Writer. Check the line numbers, restored formatting and image, and the new pending change after restoration.

This machine passed the automated real-Word round trip. WPS compatibility requires validation on a machine with WPS Writer installed.

## Source layout

- `launch.py` initializes the local store, applies migrations, acquires a single-instance lock and opens the window.
- `folio/window.py` and `folio/diff_table.py` implement the desktop views and asynchronous work dispatch.
- `folio/monitor.py` handles Watchdog events and stable inventory checks.
- `folio/documents.py` extracts DOCX content and computes semantic differences.
- `folio/storage.py` maintains verified, content-addressed objects.
- `folio/service.py` manages repositories, scans, transactional commits, comparisons and restoration.
- `folio/models.py` and `folio/migrations/` define the persistent schema.
- `build_exe.py` and `packaging_hooks/` package the desktop application. The Django web server uses its own settings and database alongside the desktop entry point.

## Django account and repository server

Run these PowerShell commands from the directory containing `manage.py`. The existing Python 3.12 environment and pinned requirements cover both the server and the Windows client.

```powershell
# For a new checkout
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt

# Start a local server with development static-file serving
$env:DJANGO_DEBUG = '1'
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open [local registration](http://127.0.0.1:8000/register/), create an account, and create a repository from the dashboard. Owners manage visibility, members and retention. Readers can download and clone. Editors can upload, approve, restore, merge and push. Anyone can browse public repositories and download their individual versions. Cloning and synchronization require authentication. A merge accepts the document the editor has combined locally against the displayed head version.

**Configuration**

| Setting or environment variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Set a persistent secret shared by the web service and scheduled jobs in deployment. Local development creates a Git-ignored `.folio-secret`. |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_DEBUG` | Comma-separated service hostnames and optional development debug mode. |
| `FOLIO_HTTPS=1` | Enable secure session and CSRF cookies when serving over HTTPS. The desktop accepts HTTP only for loopback. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_TLS`, `DEFAULT_FROM_EMAIL` | SMTP delivery for reset links and contact verification. Set TLS to `1` for STARTTLS. |
| `FOLIO_SMS_GATEWAY_URL`, `FOLIO_SMS_GATEWAY_TOKEN` | HTTPS endpoint receiving a JSON object with `to` and `message` and a bearer authorization header. A successful gateway returns HTTP 2xx. |
| `FOLIO_SMS_SENDER` | Optional dotted Python callable accepting the normalized destination and a six-digit code for a provider with another API. |
| `REPOSITORY_LIMIT`, `DOCUMENT_BYTES`, `REPOSITORY_BYTES`, `ACCOUNT_BYTES` | Django settings for slot and byte limits. Defaults are 10 repositories, 10 MiB per logical file across versions, 20 MiB per repository and 200 MiB per owner. |
| `FOLIO_TEST_DATABASE` | Disposable SQLite test path for exercising concurrent writers. The test runner deletes this database. |

Serve `STATIC_ROOT` at `/static/` after `manage.py collectstatic` in deployment. The Django security logger `django.security.folio` sends audit events to standard error. Configure the service to retain these logs. The web database holds the original version bytes and normalized avatar thumbnails, so database backups contain private files. Manage access and retention for those backups separately.

**Database and routes**

The server reuses `folio.Repository`, `TrackedFile` and `Snapshot`. `ManagedRepository` extends a repository with ownership, name uniqueness and visibility. `Version` extends a snapshot with the original bytes, size, commit message, author and approval. Each accepted content change creates one document commit. Repository, document and account totals are calculated from retained versions. SQLite acquires an immediate write transaction before quota checks. The desktop's separate offline history database retains its existing schema.

`Account` owns repositories, activity, visit timestamps, verification challenges and deletion requests. Collaborator rows relate an account to a repository with a read or write role. Desktop tokens store a digest, scope and expiry. A session epoch invalidates prior credentials on lifecycle changes. Permanent deletion removes owner data and membership rows. Contributions to another owner's documents retain the document and clear the deleted author's reference. The completion audit contains a timestamp and status.

| Entry point | Workflow |
|---|---|
| `/`, `/activity/`, `/profile/` | Live dashboard, contribution calendar and personal profile |
| `/register/`, `/login/`, `/logout/` | Registration, identifier login and POST logout |
| `/password/forgot/`, `/password/reset/<uid>/<token>/`, `/password/change/` | Password recovery and authenticated password change |
| `/settings/`, `/settings/deactivate/`, `/settings/delete/`, `/recovery/` | Profile updates, verified contacts and account lifecycle |
| `/repositories/`, `/repositories/new/` | Search, scope filters and creation |
| `/repositories/<id>/` | File explorer, folder navigation, commits and repository activity |
| Under the repository URL: `settings/`, `members/`, `delete/`, `upload/`, `storage/`, `archive/` | Owner settings, collaborators, confirmed removal, commits, quotas and ZIP download |
| `files/<file_id>/`, `versions/<version_id>/<action>/` | History, download, change inspection, approval, merge, restoration and permanent version deletion |
| `clone/`, `copy/` | Issue a one-hour desktop token or create a private server copy |
| `/api/repositories/<id>/`, `/api/repositories/<id>/versions/<version_id>/` | Authorized manifest, push and exact version bytes |

**Desktop synchronization**

Open **Clone and synchronize** on a repository, generate a desktop token, and copy the displayed API URL. In the Windows client select **Remote sync ? Clone** and choose an empty folder. Edit DOCX, XLSX or PPTX files in Office or WPS, then select **Status**, **Push** or **Pull**. Local clones consume no remote slot. **Clone to your account** copies all retained versions into a new private repository and enforces the destination quotas.

The working copy keeps version metadata and last-synchronized identifiers in `.folio-remote.json`. The token stays in memory. Pushes send the expected version and the server rejects a stale base. A pushed removal retains historical versions. A pull preserves a local copy of a remotely removed file. Resolve concurrent edits by saving a separate copy of local work, downloading the current remote document, merging in an Office editor, and committing the result. Remote synchronization covers the three Office formats. The original offline semantic comparison workflow covers DOCX.

API clients send `Authorization: Bearer <token>`. GET the repository manifest for version IDs, relative names, hashes, sizes, messages and timestamps. POST multipart fields `document`, `base`, optional `folder` and `message`; use base `0` for a new working file. To record a removal, POST `action=remove`, `name` and `base`. Each document transfer commits independently. Working copies can retry after a partial multi-file push.

**Scheduled deletion**

Run `manage.py purge_expired_accounts` periodically under the deployment service account. Recovery closes exactly 30 days after the request. The next successful scheduled run removes the records and stored version bytes. Re-running the command is safe. This Windows Task Scheduler configuration runs it daily and starts missed runs when possible. Run it on the host that owns the server database.

```powershell
$project = (Resolve-Path .).Path
$python = Join-Path $project 'venv\Scripts\python.exe'
$action = New-ScheduledTaskAction -Execute $python -Argument 'manage.py purge_expired_accounts' -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName 'Folio expired account deletion' -Action $action -Trigger $trigger -Settings $options
```

**Verification**

```powershell
$env:FOLIO_TEST_DATABASE = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.sqlite3')
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\venv\Scripts\python.exe -m unittest tests.test_workflow
.\venv\Scripts\python.exe -m unittest tests.test_desktop
```

Run the two original desktop suites in separate processes because their fixtures share an offline history store within one process. The web tests include a live HTTP desktop round trip, stale pushes, OTP and password recovery, timezone-based streaks, simultaneous uploads, storage release and repeatable account purging. Provider delivery requires deployment credentials. Office package validation and byte-preserving round trips are automated; rendering in each installed Office or WPS application requires application-level verification.

The verified Windows build for this change is `dist/remote/FolioHistory/FolioHistory.exe`. Distribute its entire containing directory. On November 25, 2026, all 18 web and sync tests, 12 offline workflow tests and one desktop UI test passed. The packaged executable also passed its startup, reopen and external-edit smoke test. Both user migrations are applied locally and the migration consistency check passed.

**Implementation inventory**

- Updated project files: `doc_ver/settings.py`, `doc_ver/urls.py`, `.gitignore`, `README.md` and `folio/window.py`.
- Updated existing app files: `user/models.py`, `user/views.py` and `user/tests.py`.
- Added backend modules under `user/`: `accounts.py`, `activity.py`, `api.py`, `copies.py`, `forms.py`, `packages.py`, `pictures.py`, `repo_views.py`, `repositories.py`, `sms.py`, `upload_handlers.py`, `urls.py`, `validation.py`, `test_runner.py` and `test_sync.py`.
- Added `user/management/__init__.py`, `user/management/commands/__init__.py`, `user/management/commands/purge_expired_accounts.py`, `user/migrations/0001_initial.py` and `user/migrations/0002_account_bio_account_timezone_account_updated_at_and_more.py`. Apply these to the web database. The original web database was empty.
- Added desktop helpers `folio/office_names.py` and `folio/remote.py`. The build uses the existing package requirements.
- Adapted `templates/dashboard/base.html`, `dashboard.html` and `settings.html`. Added `changes.html`, `clone.html`, `form.html`, `history.html`, `list.html`, `repository.html`, `reset_done.html`, `reset_email.txt`, `sent.html` and `usage.html` under that directory. The shared shell uses the existing local theme, sidebar, icons, vendor assets and JavaScript from `static/dashboard/`. Added `user/static/user/folio.css` and `forms.js`.
- Removed unused legacy templates under `templates/dashboard/`: `account_settings.html`, `agent_create.html`, `agent_edit.html`, `agent_output_config.html`, `agents.html`, `analytics.html`, `api_endpoint_create.html`, `api_endpoint_list.html`, `api_kb_links.html`, `api_page.html`, `api_request_logs.html`, `api_source_create.html`, `api_source_edit.html`, `api_source_list.html`, `billing.html`, `call_dashboard.html`, `call_history.html`, `campaign.html`, `campaign_create.html`, `campaign_responses.html`, `chat.html`, `configure.html`, `crm_configuration.html`, `crm_modules.html`, `external_db_config.html`, `external_db_create.html`, `external_db_edit.html`, `index.html`, `kb_database_links.html`, `knowledge_base.html`, `login_base.html`, `monthly_bills.html`, `normaltest.html`, `notification_agents.html`, `phone_numbers.html`, `profile.html`, `purchase_credits.html`, `query_logs.html`, `query_template_create.html`, `query_template_edit.html`, `query_template_list.html`, `raja.html`, `room_test.html`, `team_members.html`, `templates.html`, `webhooks.html`.
- No source files were renamed.

