# Format-aware comparison

The desktop keeps its repository navigation, commit controls, history and
existing logical-text/cell staging. Word and PowerPoint previews appear inside
the comparison panel alongside the existing change details. Excel opens in
side-by-side mode. No comparison writes to the source document.

## Implemented

- A format processor registry dispatches DOCX, XLSX/XLSM and PPTX through the
  existing five-column change schema. Existing stored history is unchanged.
- Word formatting is matched to unchanged text, rather than global run
  ordinals. Run splitting and inserted paragraphs do not produce cascading
  formatting changes. Headers and footers have semantic text records.
- Qt lays out Word text with explicit run properties, paragraph properties,
  manual line breaks and basic page-break handling. The preview paints one
  selected page at a time, numbers actual Qt-rendered lines, and highlights
  changed words. Source paragraph matching occurs before pagination.
- PowerPoint matches unique slide content and persistent slide IDs, including
  editors that regenerate IDs. Added/deleted/duplicate/reordered slides,
  individual shape text, image bytes, geometry, rotation, text properties,
  notes, backgrounds, layouts, transitions and animation XML are compared.
- Slide previews position text and images using document coordinates and keep
  the source aspect ratio. Only the selected slide is drawn.
- Excel retains sparse native grids, formula/value/style comparisons, merged
  ranges, dimensions, hidden state and existing safe cell patches. Unique,
  exact row/column permutations are now moves; ambiguous moves remain edits.
  Renamed worksheets appear as paired tabs. Filters and unchanged-sheet
  visibility apply to review and selection.
- XLSM goes through desktop scanning, validation, web spreadsheet preview,
  merge and partial staging paths. Patches preserve opaque macro parts and
  never execute macros.
- Preview parsing uses background workers. The Word/PowerPoint view retains
  at most two prepared version pairs and lazily paints pages/slides. Repository
  parsing continues through the existing background scan worker.
- Added/deleted/modified/moved/formatting use green/red/yellow/blue/purple.
  Unknown package changes remain available in details. Corrupt-package errors
  preserve the scanner's existing `BadZipFile` exception contract.

## Current limitations and remaining acceptance work

This is an incremental implementation, **not complete native Office rendering**.

- Word page numbers are explicitly labeled *preview pages*. Qt is not a Word
  layout engine. Inherited styles, font substitution, fields, floating objects,
  tables, images, headers/footers and multiple sections prevent native-layout
  fidelity. Tables and images remain in semantic/package details; they are not
  drawn in the text preview. Page breaks embedded in a paragraph are currently
  applied after that paragraph. Native pagination acceptance requires a real
  Office-compatible layout adapter and representative rendered fixtures.
- Word preview pages are selected in a dropdown, not collapsible page sections.
  Pages are paired by preview number; text identity is matched independently
  so unchanged words are not highlighted merely because pagination changed.
- Existing `Line` records remain logical staging units for backward
  compatibility. They must not be interpreted as source-document visual lines.
- Slide previews are structural. Theme rendering, text metrics, charts,
  SmartArt/grouped objects, backgrounds and animation playback are incomplete.
  Navigation uses slide labels rather than slide thumbnails. XML/package
  changes expose features that cannot yet be rendered.
- Partial PowerPoint element acceptance/rejection is not implemented. Existing
  Word logical-text staging, Excel safe cell staging/restore and whole-document
  restore remain the supported granular operations.
- Office filters select pages/slides containing a change category; they do not
  remove other categories from a selected page. Excel filters select records.
- Parsing is bounded by package limits but is not streaming. Very large
  spreadsheet preview preparation still parses the workbook in full. Cell
  change records retain revised coordinates for compatibility; the desktop
  projects highlights onto original coordinates using the same axis matcher.

## Verification

Run from `doc_ver` with the project's Python environment:

```text
python -m unittest tests.test_format_comparison tests.test_granular tests.test_excel
python -m unittest tests.test_workflow tests.test_excel_workflow tests.test_office_branches
python -m unittest tests.test_desktop
```

Run desktop UI tests in a separate process from workflow tests: workflow suites
can leave repository records in the shared temporary database, while the desktop
welcome-screen test requires an empty repository list. Tests construct real
Office packages, including reorder, insertion, notes, geometry, macro-part
preservation and long-paragraph wrapping scenarios. Native Word pagination and
cross-editor visual fidelity are not verified by these tests.
