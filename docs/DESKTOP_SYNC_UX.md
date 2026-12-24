# Doc-Ver desktop terminology and synchronization

## Terminology

| Previous wording | Desktop wording |
| --- | --- |
| Commit | Save Version |
| Commit message | Change Summary |
| Commit description | Additional Notes |
| Commit history | Version History |
| Push | Upload Changes |
| Pull | Download Updates |
| Fetch / Fetch Origin | Check for Updates |
| Revert commit | Undo Version |
| Restore version | Restore Version |
| Clone repository | Download Project |
| Create repository | Create Project |
| Repository / workspace | Project |
| Branch | Working Copy |
| Merge | Combine Changes |
| Merge conflict | Conflicting Changes |
| Remote | Cloud |
| Local | This Computer |
| Stash | Set Changes Aside |
| Uncommitted changes | Unsaved Changes |
| Untracked files | New Files |
| Working directory | Project Folder |
| HEAD | Current Version |
| Origin | Cloud Project |
| Diff | Document Changes |
| Checkout | Switch Working Copy |

`folio/desktop_style.py` centralizes terminology used by desktop controls and friendly error summaries. Internal model, service, graph, and API names are unchanged.

## Synchronization button states

| State | Button | Description and action |
| --- | --- | --- |
| No known pending changes | Check for Updates, refresh icon | Fetches graph metadata and history only; reports the last check. |
| Versions waiting locally | Upload Changes, outgoing count | Uploads the saved local graph versions. |
| Versions available in cloud | Download Updates, incoming count | Downloads the graph versions and materializes documents only when no working edits would be overwritten. |
| Local and cloud both changed | Sync Changes, incoming and outgoing counts | Fetches first, uses the existing merge planner and conflict review, then uploads after a successful merge. |
| In progress | Operation specific label and icon | Disables the sync button and runs the operation on the worker thread. |
| Connection or operation failure | Retry Connection | Keeps local content and versions; tooltip and status retain the technical error. |
| Not connected | Publish Project | Opens the existing project publication workflow. |

The startup check, project switch, version save, window focus, and periodic timer all request status refresh. A single worker and `sync_running` guard prevent overlapping requests. The interval is configurable through the `sync/interval` desktop preference in seconds and defaults to 300 seconds (minimum 30 seconds). Background checks do not write into project folders or upload documents.

## UI changes

- Consolidated primary toolbar synchronization into one state driven control with refresh, upload, download, and synchronize icons.
- Saving a version is always local. The save panel asks for a required Change Summary, optional Additional Notes, and uses the existing selectable changed document list.
- The panel explains the difference between saving a Microsoft Office file and recording a Doc-Ver version.
- Version History keeps author, time, document list, document comparisons, and identifiers. Undo Version uses the existing reversal operation; Restore Version restores the selected historical document and warns when unsaved changes exist.
- Project, working copy, history, and change actions use office language while the dark theme and Office comparison views remain in place.

## Existing synchronization functions reused

- `graph_sync.synchronize(..., "Fetch")` for metadata and graph refresh.
- `graph_sync.synchronize(..., "Push")` and `(..., "Pull")` for one direction operations.
- `branches.plan`, the existing `resolve_merge` conflict interface, and `branches.merge` for divergent histories.
- `graph_sync.publish` through `publish_to_owner` for new cloud projects.
- `graph_sync.clone` through the existing Download Project flow.
- `service.record`, `working_copy.revert`, and `service.restore` for version operations.

## Error handling

Failed sync retains the local history and document bytes. The status line and button tooltip include the underlying error to support troubleshooting, and detailed exceptions continue to be written to application logs. A merge review canceled by the user stops the sync before upload. Pull and merge use existing working-file checks to avoid replacing unsaved documents.

## Modified files

- `doc_ver/folio/window.py`: local-only Save Version, state-driven sync button, background refresh, merge-then-upload path, restoration warning, and office terminology.
- `doc_ver/folio/desktop_style.py`: centralized user-facing terms, error wording, and state-specific sync icons.
- `doc_ver/folio/actions.py`: optional non-modal sync execution and completion hook for merge-then-upload.
- `doc_ver/tests/test_desktop.py`: local-only save and synchronization state assertions.

## Test results

- `scripts/test-all.py` with `STORAGE_BACKEND=database`: passed builder checks, Django system checks, migration checks, all 146 Django tests, and all 80 standalone tests (including native Qt offscreen UI checks).
- `compileall` for the desktop modules and changed desktop tests: passed.
- The default production storage mode requires private Hugging Face credentials; the suite used the repository's supported database storage mode and disposable test stores. No production storage configuration was changed.

## Known limitations

- The existing merge interface resolves file and Office content conflicts; unsupported package structures can still require choosing a complete document.
- Version restoration is document-level through the existing restore operation. Project-wide history remains available and is not rewritten.
- Native UI automation uses Qt offscreen rendering. It does not replace interactive acceptance on supported Windows and Linux desktop environments.

## Desktop installer rebuild

Rebuild the Windows and Linux desktop packages so they bundle the updated `folio` Python modules and toolbar assets. Existing installed copies do not update until a rebuilt installer or application package is distributed. No backend deployment, database reset, or production infrastructure change is required.
