# Folio History

Folio History is a native Windows application for tracking DOCX documents edited in external programs. It uses PySide6 for the interface, Watchdog for filesystem notifications, and Django's ORM with SQLite in the desktop process. Local operations work offline.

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
- `build_exe.py` and `packaging_hooks/` package the desktop application. The pre-existing `doc_ver/` Django starter is independent of the desktop entry point.
