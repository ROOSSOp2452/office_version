# Doc-Ver desktop redesign

The native PySide6 interface now uses a charcoal and teal application theme. Existing Django storage, Office comparison engines, repository APIs, staging, restoration, branches and remote synchronization remain in place. No dependencies were added.

## Workspace and controls

- The document/history sidebar starts at 210 pixels; the comparison region is 955 pixels of a 1170-pixel window (about 82% of its width). Drag either splitter to resize. View → Document sidebar / Ctrl+B hides the sidebar.
- The spreadsheet grid occupies over 75% of its own comparison pane at the tested 960×640 and 1440×900 sizes with filters collapsed. This is not a claim that 82% of the entire window area is grid cells.
- Original and revised sheets have explicit headings and synchronized scrollbars. Unified changes shows old and new values, including deletions; double-click a change for its complete values.
- Filters and selection actions expand only when needed. Search matches change values, types and locations, uses a short debounce, and has a clear button. Active filters appear as removable chips; Reset clears every filter. Previous/Next differences also use Shift+F7/F7.
- The bottom comparison strip reports counts, navigation position, processing state or selected cell values. Long selected values are available in tooltips.
- The application, menus, dialogs, controls and scrollbars use the shared dark theme. Qt file dialogs use that theme too.

## Removed or consolidated UI

| Before | After |
| --- | --- |
| Light default plus optional dark toggle | One consistent dark application theme |
| Always-visible Pull and Push buttons | Repository menu actions, retaining shortcuts |
| Always-visible commit description | Expandable Add description field |
| Tall historical document list | Compact, scrollable file list |
| Word/PowerPoint preview and change details shown together | Page preview toggle selects the focused view |
| Stacked spreadsheet filters and selection tools | Collapsible compact toolbars |
| Spreadsheet “Unified” merely hid the original sheet | Unified semantic change list includes deleted content |

## Spreadsheet clarity and correctness

Added cells/rows/columns use green, deleted content red, modified values amber, and cell formatting blue. Borders and + / − / ~ / F markers supplement color; moved and conflict indicators remain distinct. Markers have their own gutter so they do not obscure right-aligned values. A compact colored legend identifies the categories. Headers indicate axes containing changes. Tooltips and accessibility text identify the change and original/revised values.

Neutral cells use charcoal; custom workbook fills and readable font colors are retained. Font emphasis, alignment, merged ranges, borders, row heights and column widths remain represented. Font colors with insufficient contrast are replaced for readability. Switching sheets resets previous hidden rows/columns and custom dimensions.

The existing sparse QAbstractTableModel and background preview worker are retained. No per-cell widgets or dense million-row arrays were introduced. Search filtering uses a set to select matching original-coordinate changes, avoiding repeated full-list membership scans for each change.

## Before and after

The spreadsheet screenshots use the same generated workbook and 1170×720 widget size. The before capture loads the original committed Excel widget and light stylesheet; the after captures load the working-tree implementation. Screenshots use Qt offscreen rendering with Windows fonts explicitly loaded into the capture process.

| Before | After |
| --- | --- |
| ![Original spreadsheet](ui-redesign/excel-before.png) | ![Dark spreadsheet](ui-redesign/excel-after.png) |

![Redesigned application](ui-redesign/workspace-after.png)

[960×640 workspace](ui-redesign/workspace-960.png) · [Unified changes](ui-redesign/excel-unified.png)

## Modified components

- `doc_ver/folio/desktop_style.py`: application stylesheet, palette and compact repository controls.
- `doc_ver/launch.py`: apply the theme before startup dialogs and isolate preferences for EXE smoke tests.
- `doc_ver/folio/window.py`: workspace proportions, navigation consolidation, preview/detail selection, sidebar toggle and bounded summaries.
- `doc_ver/folio/excel_view.py`: accessible highlights, contrast, compact filters/search/chips, unified changes, navigation and sheet state resets.
- `doc_ver/tests/test_ui_redesign.py`: seven automated native UI/model regression checks.
- `doc_ver/tests/packaged_check.py`: extend packaged restart/change detection to Excel additions, deletions, values and formatting.
- `docs/desktop-redesign.md` and `docs/ui-redesign/*.png`: implementation report and visual comparisons.

## Validation

Validation results and the final local EXE location are recorded below after the packaging checks complete.

## Remaining limitations

- Unified Excel changes is a review view. Select Side by side to stage, unstage, discard or restore spreadsheet selections.
- Word/PowerPoint page content can remain white or retain authored colors; it represents document content, while application controls are dark. Their existing structural preview fidelity limitations still apply.
- Excel formulas use saved cached results and are not recalculated. Existing preview size limits and unsupported Office constructs remain unchanged. The sparse million-row model test does not establish end-to-end performance for importing a million populated cells.
- Screenshots and layout tests do not replace manual multi-monitor/high-DPI, screen-reader, and Windows 10/11 acceptance testing.
- This is a local working-tree validation build. No installer, signed release, deployment or publication is performed by this change.

