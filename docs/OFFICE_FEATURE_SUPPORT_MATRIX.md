# Office feature support matrix

Status reflects checked-in implementation and currently available tests. “Preserved-only” means exact original bytes remain stored; it does not mean the feature was semantically inspected.

| Area | Current status | Evidence / limitation |
|---|---|---|
| DOCX/XLSX/XLSM/PPTX container | Partial validation; original bytes stored | `user/packages.py`, `user/object_store.py`; only main relationship/content type and root XML are checked. |
| SHA-256 identity and exact downloads | Implemented in code | Graph object write/read verifies size and digest; end-to-end production bucket evidence is absent. |
| ZIP entries and basic resource limits | Partial | Duplicate names, paths, CRC, entry and byte limits checked. |
| Strict OOXML | Partially tested | Strict main namespaces and root relationship are recognized by package tests. |
| Nonstandard main part path | Tested | Root relationship locates main part instead of fixed path. |
| Default content type declaration | Implemented; regression added | Override precedence and Default fallback in `user/packages.py`. |
| Nested relationships | Partial package inspection and comparison | `folio/opc.py` resolves internal targets, records external links without fetching, and detects relationship edits. Edge-case URI/layout coverage remains incomplete. |
| Word paragraphs/tables/formatting | Partial semantic analysis | Existing `documents.py` and `word_structure.py`; nested tables, headers/footers and tracked changes are not complete. |
| Word media/comments/revisions/embedded objects | Preserved-only plus package-level comparison | Image hashes and relationships are reported; comment/revision meaning is not fully analyzed. |
| Excel sheets/cells/formulas/basic formatting | Partial semantic analysis | openpyxl-based compare; formulas are parsed as data, not executed. |
| Excel pivots, macros/VBA, external links, advanced features | Preserved-only | No openpyxl save path should be used for authoritative storage. |
| PowerPoint text/shapes/tables/images/slides | Partial semantic analysis | python-pptx-based compare includes slide order, text, shape geometry, tables, image hashes, layout and transitions/animations as package-derived values. |
| PowerPoint masters, animations, media, SmartArt, embedded objects | Preserved-only unless package diff detects bytes | Full semantic fidelity unverified. |
| PNG/JPEG/GIF/BMP/TIFF/SVG/EMF/WMF media | Partial package analysis; preserved as original parts | Hash changes, same-byte path relocation, placement/geometry changes including resize/crop/rotation metadata where present. No conversion or perceptual comparison. Unknown media remain opaque. |
| WPS/LibreOffice/Google exports and current Microsoft versions | Not claimed | No representative independent-editor corpus results recorded. |

“Preserved-only” claims are conditional on successful admission and verified object storage. Structural validation is not malware scanning.
