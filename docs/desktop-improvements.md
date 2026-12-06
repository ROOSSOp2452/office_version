# Doc-Ver desktop update

This update extends the existing PySide6 desktop and Django server. It does not
replace the repository store, Django application labels, or commit graph.

## Changes

- `folio/text_diff.py`, `diff_delegate.py`, `diff_table.py`, `office_diff.py`:
  escaped word/character highlights with neutral context, side-by-side comparison,
  per-cell Word/PowerPoint table diffs, and separate Excel values and formatting.
  Package hashes remain available even alongside semantic text changes.
- `folio/merging.py`: removed a server-only import that broke packaged merging;
  independent edits in a single text run now merge using their common ancestor.
  Overlapping edits and incompatible package structures require resolution.
- `folio/window.py`, `onboarding.py`, `desktop_style.py`: first-run author/folder/server
  configuration, account entry points, explicit pull/push controls, themes, change
  navigation, side-by-side review, and keyboard shortcuts. Existing repository,
  staging, history, branch, revert, restore, stash and conflict workflows are reused.
- `folio/models.py`, migration `0006`, `service.py`, `graph_format.py`, `graph_sync.py`,
  `user/graph.py`: optional commit authors are stored locally and synchronized.
  Old commit identities remain unchanged. Deploy the updated backend before
  pushing authored commits; older servers reject the new optional author field.
- `configuration.py`, `session.py`: new profiles use `Doc-Ver`; existing legacy
  stores are reused in place because snapshots contain absolute paths. Preferences
  are copied once and credentials migrate after a successful vault write.
  `DOCVER_HOME` takes precedence over the compatible `FOLIO_HOME` override.
- Authentication templates and public pages use Doc-Ver branding. Registration
  preserves the desktop authorization destination. State, PKCE, short-lived codes,
  single-use code redemption and refresh-token rotation remain enforced.
- `desktop/installer.iss`, `desktop/build.spec`, `docker/build-desktop.py`, Windows
  Dockerfile and release worker: per-user Inno Setup wizard, `Doc-Ver.exe`,
  `Doc-Ver-Setup.exe`, shortcuts, registered links and uninstaller. The signed
  manifest validator also accepts older portable releases for update compatibility.

## Build on Windows

Install the project requirements and Inno Setup from its
[official download page](https://jrsoftware.org/inno-setup/downloads).
From the repository root, using the existing virtual environment:

```powershell
$env:DOCVER_VERSION = '1.2.0'
$env:DOCVER_SOURCE_ROOT = (Get-Location).Path
$env:DOCVER_OUTPUT_DIR = Join-Path (Get-Location) 'build_work\release'
$env:DOCVER_PACKAGING = 'onedir'
$env:DOCVER_ISCC = 'C:\Path\To\Inno Setup\ISCC.exe'
.\.venv\Scripts\python.exe docker/build-desktop.py
```

Both packaging modes produce the wizard. `onedir` additionally produces
`Doc-Ver.zip`; `onefile` additionally produces the portable `Doc-Ver.exe`.
The wizard includes the bundled Qt runtime and platform plugins. It shows welcome,
directory, shortcut tasks, confirmation, progress and completion screens; launch
is optional. No project license is supplied, so no license agreement is invented.
Silent setup requires explicit Inno command-line flags. A stable AppId supports
future upgrades. Uninstallation removes installed application files, not history,
repositories, preferences or credentials. Older custom-installer binaries are not
automatically deleted; their data is reused by the new application.

For Docker, set the verified `INNO_SHA256` and `INNO_VERSION` build arguments in
`.env`, alongside the existing verified Python checksum. Compiler installation
happens during image preparation; artifact builds remain offline. Windows
`onefile` jobs publish the wizard through the existing release pipeline; `onedir`
jobs publish the portable ZIP. Publication still requires native acceptance.

Set `DOCVER_SERVER_URL` in the desktop environment or enter your HTTPS origin in
first-run setup. There is no fabricated production URL or implicit localhost
fallback. Loopback HTTP remains supported explicitly for development and callbacks.

## Supported granularity and limits

The display highlights individual words/characters, but selective staging remains
at supported Word body-text line changes. It preserves unrelated package parts.
Excel cells, slide elements, formatting, tables and embedded content currently
require whole-document staging/discard; per-word accept/reject and arbitrary
structural patching are not implemented. The UI exposes package details and says
when whole-document staging is required. A diff is a semantic review, not an
Office-fidelity page renderer. Table matching is positional; inserted rows and
moved slides may yield multiple element differences. Theme/font inheritance and
all Office extensions are not exhaustively interpreted. Unknown changes remain
visible as package hashes. Branch synchronization still requires an explicit
fetch/pull/push/retry; there is no background network availability service.

Commit author is descriptive metadata, not an authenticated signature. Existing
commits, automatic baseline/revert/merge commits without supplied authors show
`Unknown author`. The installer is unsigned unless the operator supplies signing.
No production signing key or deployment URL has been configured in this workspace.

## Validation

Run desktop GUI tests separately from workflow tests because workflow fixtures
leave repository rows pointing at removed temporary folders:

```powershell
cd doc_ver
..\.venv\Scripts\python.exe -m unittest tests.test_workflow tests.test_office_branches tests.test_linux tests.test_granular
$env:QT_QPA_PLATFORM = 'offscreen'
..\.venv\Scripts\python.exe -m unittest tests.test_desktop
..\.venv\Scripts\python.exe manage.py test --noinput
..\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

See `validation.md` for actual results. Production browser registration, real
multi-device synchronization, Microsoft Office/WPS editing, Windows 10/11 graphical
installer acceptance, legacy installation upgrades and Docker/Wine execution must
be validated in their target environments before publishing. Do not interpret the
implementation or automated checks as completion of every original acceptance item.
