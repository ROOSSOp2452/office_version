# Doc-Ver

Doc-Ver tracks Word, Excel and PowerPoint documents edited in Microsoft Office, WPS or another OOXML-compatible editor. The Windows desktop app keeps working files in the selected directory and records local commits in SQLite with SHA-256 verified snapshots. The Django service hosts accounts, shared repositories, branch history and merge reviews.

## Windows installation

Run `Doc-Ver-Setup.exe` and follow the graphical per-user wizard. Choose the
installation directory and shortcuts; optionally launch Doc-Ver on completion.
First-run setup configures your author identity, repository folder and server.
Use Windows Settings > Apps to uninstall. History and repositories are preserved.
See [desktop build instructions and limitations](../docs/desktop-improvements.md).

The self-hosted release system serves published artifacts from `/download/`.
Follow [deployment operations](../docs/self-hosted-releases.md) for signing and
publication. Portable `Doc-Ver.zip` must be fully extracted before launching.

## Linux executable

The public download page lists published Linux artifacts from persistent release storage. Docker releases use `DocVer-linux-x64`; the legacy native build command below continues to produce `dist/linux/Doc-Ver`. The old hard-coded executable settings no longer control public downloads.

Build on Linux using Linux Python 3.12 or newer, on the same CPU architecture as the target computers. Windows cannot directly build a Linux binary with PyInstaller. From `doc_ver`:

```bash
python3 -m venv venv-linux
venv-linux/bin/python -m pip install -r requirements.txt
venv-linux/bin/python build_linux.py
venv-linux/bin/python -m tests.linux_packaged_check
./dist/linux/Doc-Ver
```

The output `dist/linux/Doc-Ver` is a single native executable with Python bundled; Linux executables do not use the `.exe` extension. After downloading or copying it, run `chmod +x Doc-Ver` if needed, then `./Doc-Ver`. Build on the oldest Linux distribution you intend to support; the target must provide compatible system libraries and a graphical desktop with Qt's system dependencies. On Ubuntu, install `libxcb-cursor0` if Qt reports a missing xcb platform dependency. The build produced in this workspace uses x86-64 Linux with glibc 2.39 (Ubuntu 24.04); older distributions require a separate compatible build. When building through WSL, keep the virtual environment on Linux's native filesystem for faster packaging.

This is a portable executable. Use **Tools > Register desktop links** to opt into per-user desktop-menu and `docver://` registration after placing the executable in its permanent location, or paste the repository API URL in **File > Clone repository**.

New Linux profiles store history in `$XDG_DATA_HOME/Doc-Ver` (default `~/.local/share/Doc-Ver`). Existing legacy stores are reused in place; `DOCVER_HOME` overrides the location, with `FOLIO_HOME` retained for compatibility. Sign-in requires an unlocked Secret Service credential store, such as GNOME Keyring, in the desktop session. Local document history works without signing in.

## Run the server and desktop from source

From the directory containing `manage.py`, use Python 3.12 x64 in PowerShell.

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
$env:DJANGO_DEBUG = '1'
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Visit `http://127.0.0.1:8000/welcome/`. In another shell, run `.\venv\Scripts\python.exe launch.py`. The web and desktop processes use separate settings and databases. Deploy the server behind HTTPS. The Windows client accepts plain HTTP only on loopback.

## Work locally and collaborate

1. **File > New repository** makes a new directory. Set its name, description and intended visibility. **File > Add local repository** baselines existing documents, including subfolders. The active folder is monitored while Doc-Ver is open. A full scan at startup also picks up offline changes.
2. Edit DOCX, XLSX or PPTX files in your usual editor. Doc-Ver waits for a quiet interval, checks the inventory before and after parsing, hashes the original packages and ignores Office lock files. Review changed files under **Changes**. Clear a file checkbox to leave that document pending. For Word body text, tick the line changes to include in the commit. A partially checked file includes the selected text edits. Tick the file itself to include all formatting and embedded content. Enter a summary and optional description, then choose **Commit to** followed by the active branch name.
3. Open **Tools > Settings**, enter the server origin and choose **Sign in**. After sign-in, Settings shows the account email and a **Sign out** button. Sign in to the existing website using your username, email or mobile, then authorize the application. A one-time code returns to a temporary loopback listener. The Windows client verifies state and exchanges the code with its PKCE verifier. Windows Credential Manager stores the rotating refresh token. **Sign out** revokes the session. Account settings can revoke all desktop sessions. Password changes and account suspension also invalidate desktop credentials.
4. Choose **Publish repository** on the toolbar to create the server repository and upload local branch history. A retry of repository creation uses the same publication identifier. For a web repository, use **Open in Desktop Application**, or choose **File > Clone repository**, paste the repository API URL and choose an empty destination.
5. **Status** and **Fetch** update local history and show how many commits the selected branch is ahead or behind. **Push** sends committed snapshots. **Pull** integrates a fast-forward into a clean working directory. **Sync** pulls and pushes. If both sides have commits, fetch, use **Branch > Manage branches > Merge** with the fetched remote branch, review the result, then push. The server compares the expected branch head inside a transaction. Retry an interrupted transfer after reconnecting.
6. Use **Current branch** to switch branches or create a branch from a commit. Use **Branch > Manage branches** to compare, rename, merge, delete or revert the latest commit. Switching to a fetched branch creates its local tracking branch. Publish a new branch with **Push**. Remote rename and delete are explicit operations. The default branch is `main`.
7. **History** compares two commits and restores a single document at its historical path. Restoration is a working change until committed. On the web, **Branches and reviews** provides branch files, text previews, commit history, merge requests and conflict review. Existing file histories, downloads, ZIP archives and document approvals remain available in the repository overview.

Under **Changes > Manage changes**, choose **Stash selected changes** to save the checked documents locally and return them to their committed state. **Restore stash** reapplies a saved stash as pending edits and removes it from the list after success. **Discard selected changes** asks for confirmation before restoring tracked documents and removing selected new documents.

Under **History**, select a commit after the baseline and choose **Revert commit** to record its reversal on the current branch. Commit, stash or discard pending edits first. Later commits remain in history. If a later edit conflicts with the reversal, Doc-Ver identifies the affected document. Reverting a merge reverses its changes relative to its first parent.

## Document comparison and merging

Word comparison covers lines, sentence changes, paragraph text, tables, media and formatting properties. Excel comparison shows worksheets, cell values, formulas and separate formatting properties. PowerPoint comparison shows slides, shapes, text, tables and package changes. Package-part hashes expose additional binary or structural changes. Browser previews show up to 100 extracted text changes and are intended for review. Download the original package for full Office layout fidelity.

The merger finds a common ancestor and combines independent file changes. For compatible packages it also merges independent edits within unchanged XML structures, including Word and slide text and supported spreadsheet cells. Both original branch snapshots remain in history. Overlapping edits can be resolved by choosing the current or incoming file, choosing individual supported text changes, or supplying a document merged in the desktop editor. Changes to package structure, complex formatting, embedded media or unsupported formulas can require whole-document resolution. A successful merge records both parent commits.

## Storage and packaging

The desktop stores its database, verified snapshot objects and log under `%LOCALAPPDATA%\Doc-Ver` for new profiles; existing legacy stores are reused. Set `DOCVER_HOME` before launch to use a separate store. Back up the store and working folders. Byte limits are 10 MiB across versions of a logical file and 20 MiB per repository. An account can own ten remote repositories. Committed historical data continues to consume storage after a working file is removed.

Graph object bytes default to the Django database. Set `FOLIO_GRAPH_STORAGE_DIR` to a private directory to archive graph objects through Django file storage, or configure a private storage alias in `STORAGES` and set `FOLIO_GRAPH_STORAGE_ALIAS`. Keep that alias available for previously archived objects. Archive writes run after database commit and preserve the database copy when an archive write fails. Back up the private storage together with the web database. The existing document-version download API retains its database-backed originals.

Build the Windows application and its installer with the project environment:

```powershell
.\venv\Scripts\python.exe build_exe.py
```

PyInstaller builds `dist/Doc-Ver/Doc-Ver.exe` with its runtime directory. Set `DOCVER_ISCC` to your Inno Setup compiler before running `build_exe.py`; it produces `dist/Doc-Ver-Setup.exe`. Prefer the shared builder documented above for release artifacts. Configure signing before production distribution.

## Desktop API

| Method and route | Inputs and result |
|---|---|
| GET, POST `/desktop/authorize/` | Browser session, URL parameters `port`, `state`, `challenge`. GET shows consent. CSRF-protected POST returns a two-minute, single-use code and state to the loopback callback. The challenge is unpadded base64url of the SHA-256 verifier digest. |
| POST `/api/desktop/token/` | Form fields `grant_type=authorization_code`, `code`, `verifier`. Returns `access_token`, `refresh_token`, `expires_in` and username. Access tokens last 15 minutes. Refresh with `grant_type=refresh_token` and `refresh_token` within 30 days. Revoke using `grant_type=revoke` and the refresh token. |
| GET, POST `/api/desktop/repositories/` | Bearer access token. GET lists visible repositories. POST form fields `name`, `description`, `public` and optional UUID `publish_key` create or recover the requesting owner's publication. |
| GET `/api/repositories/<id>/graph/` | Bearer access token. Returns branch heads in `refs` and immutable commit objects in `nodes`. Each node has a message, description, ISO date, ordered parent identifiers and a path-to-SHA-256 manifest. |
| GET `/api/repositories/<id>/graph/?object=<sha256>` | Exact authorized document bytes. Clients verify the digest before recording the snapshot. |
| POST `/api/repositories/<id>/graph/` | JSON fields `branch`, expected `base` (null for a new head), `head`, parent-first `nodes`, and `objects` mapping missing digests to base64 bytes. Commit identifiers hash sorted, ASCII-escaped compact JSON. Success returns the graph. A stale head returns HTTP 409. A failed push rolls back. |
| POST `/api/repositories/<id>/graph/` | To maintain published branches send `operation=rename` or `delete`, `branch`, expected `base` and, for rename, `target` in JSON. |
| GET, POST `/api/repositories/<id>/` | Legacy working-copy manifest and per-document upload/removal. The one-hour repository token and **Legacy working copy** desktop workflow remain supported. GET `versions/<version_id>/` under this URL downloads the exact version. |

Readers can fetch and clone. Owners and write collaborators can push and review merges. Visibility, collaborator administration and deletion remain owner operations.

## Verification

```powershell
$env:FOLIO_TEST_DATABASE = Join-Path $env:TEMP ([guid]::NewGuid().ToString() + '.sqlite3')
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\venv\Scripts\python.exe -m unittest tests.test_workflow
.\venv\Scripts\python.exe -m unittest tests.test_desktop
.\venv\Scripts\python.exe -m unittest tests.test_office_branches
.\venv\Scripts\python.exe -m tests.packaged_check
.\venv\Scripts\python.exe -m tests.editor_check
```

Run desktop suites in separate processes to isolate their SQLite fixtures. The last command uses installed Microsoft Word. Pass `--format xlsx` or `--format pptx` to exercise installed Excel or PowerPoint. To exercise WPS Writer on a machine where its COM interface is registered, supply `kwps.Application` to the same command.

## Account service and deployment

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

**Scheduled deletion**

When the private archive backend is unavailable, pending file deletions remain in the database. The purge command retries them on each run and reports how many remain.

Run `manage.py purge_expired_accounts` periodically under the deployment service account. Recovery closes exactly 30 days after the request. The next successful scheduled run removes the records and stored version bytes. Re-running the command is safe. This Windows Task Scheduler configuration runs it daily and starts missed runs when possible. Run it on the host that owns the server database.

```powershell
$project = (Resolve-Path .).Path
$python = Join-Path $project 'venv\Scripts\python.exe'
$action = New-ScheduledTaskAction -Execute $python -Argument 'manage.py purge_expired_accounts' -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At 2am
$options = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName 'Doc-Ver expired account deletion' -Action $action -Trigger $trigger -Settings $options
```

## Excel workbook review

XLSX files use a sparse spreadsheet viewer in desktop changes/history and web
version/branch previews. Worksheet tabs, saved dimensions, merged cells, fonts,
fills, borders, alignment, saved formula results, and common number formats are
shown in unified or synchronized side-by-side views. Select a cell for its value
and formula, or use change navigation. The web viewer paints only the viewport;
the desktop viewer uses a virtual Qt table model.

Desktop selections can be staged or discarded by cell, range, row, column,
worksheet, or workbook. Historical selections can be restored into a clean
working workbook. Excel uploads on the web first open a review; selected changes
are committed against the reviewed head. Historical web selections create a new
restore commit. The original uploaded file retains any changes omitted from a
selective web commit; upload it again to review those remaining changes.

Excel comparisons and merges use `folio/excel.py`. Independent cell edits merge
through the existing branch workflow. Conflicting values can be resolved by
choosing either side or entering a manual value (prefix `=` for formulas or an
apostrophe to force text). Selective operations patch OOXML parts rather than
re-saving the workbook through openpyxl, preserving unrelated package contents.

Supported boundaries:

- Row and column shifts require unambiguous unchanged anchors. Worksheet renames
  require a unique content match; ambiguous changes remain additions/deletions.
- Structural changes, shared/array formulas, changed calculation chains, and
  unsupported dependencies require the complete workbook. These operations are
  refused for partial selections rather than guessing how references should move.
- Excel calculates formulas; previews show saved cached results, which may be
  blank. Partial snapshots request full recalculation when opened in Excel.
- Charts, drawings, pivots, external links, conditional formatting, and custom
  number formats are not fully rendered. File contents are retained, and changed
  unsupported parts are surfaced in the comparison. Common number formats and
  explicit cell styles are rendered; this is not an Excel calculation engine.
- Editor monitoring applies to the local desktop working copy. Browser users
  upload saved workbooks or synchronize them through the desktop application.

Validation commands (from `doc_ver`):

```text
python -m unittest tests.test_excel tests.test_excel_workflow tests.test_granular tests.test_desktop
python -m unittest tests.test_workflow tests.test_office_branches
python manage.py test user --noinput
python tests/excel_browser_check.py
```

