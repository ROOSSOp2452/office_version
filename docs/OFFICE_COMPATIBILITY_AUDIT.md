# Office compatibility audit

## Scope and evidence

This audit covers the checked-in Django repository and graph APIs, `user/packages.py`, `user/object_store.py`, `folio` comparison and merge modules, and the desktop synchronization modules. It does not inspect a production database, live Hugging Face bucket, or independently generated editor corpus. Existing tests are evidence of exercised cases, not proof of general editor compatibility.

## Lifecycle observed

1. Desktop synchronization stages files in the Folio working copy and builds graph commits from file manifests and SHA-256 digests.
2. Desktop push and authenticated web upload reach `user.graph.push` or `user.file_api.operate`. Admission checks filename, size, ZIP structure, content types, root relationship and main XML root.
3. Graph objects are keyed by digest. `user.object_store.persist` writes the bytes to configured Django storage, reads them back and checks size and SHA-256 before publishing storage metadata. Reads repeat integrity verification.
4. Repository graph manifests and branch refs retain version history. Downloads materialize stored bytes; web restore/merge paths reuse graph objects or produce a merged package.
5. `folio.office_diff` and document-specific modules parse documents for previews and semantic differences. This work is separate in code from object storage, but some review/merge flows invoke it synchronously and depend on its success.

## Confirmed findings, prioritized

| Priority | Finding | Impact and next action |
|---|---|---|
| P0 fixed | Main-part content type lookup considered only `Override`; legal `Default` declarations failed, including the reported XLSX shape. | Resolver now applies Override precedence then extension-based Default and compares MIME case-insensitively. Regression coverage added. |
| P1 in progress | Admission validates the package root relationship. A shared bounded reader now records nested relationships and resolves internal targets, but it does not yet handle every legal OPC URI/layout variation. | Expand conformance corpus and integrate the shared reader where parser paths are still hardcoded. |
| P1 | Semantic processors use hardcoded Word/Excel/PowerPoint paths and libraries that parse/reconstruct semantic models. | Resolve parts through relationships and treat parser errors as analysis outcomes after admission. Never use semantic output as stored bytes. |
| P1 in progress | New `folio.opc` results separate exact binary SHA-256, part-level changes, canonical XML equality, relationships, media hashes and placement metadata. Volatile metadata is still visible as a part change. | Present volatile parts distinctly in UI and add XML semantic coverage. |
| P1 | Excel semantic code uses openpyxl and presentation/Word code use python-pptx/python-docx. These are not lossless serializers for all OOXML features. | Continue storing original bytes; do not route accepted documents through these libraries for storage, restore or merge. Establish unsupported-feature notices. |
| P1 | `user.graph.push` persists new objects before graph/ref save completes. Existing object-storage tests prove a failed write does not publish a reference, but an external write followed by a later database failure can leave an orphan. | Add orphan reconciliation and failure-injection coverage around post-write graph failures. |
| P1 | Merge uses semantic package merging for supported structures and falls back to manual conflicts for others. | Verify preservation of unknown parts and relationships for every automatic merge; otherwise require manual resolution. |
| P2 | Comparison and preview are performed in request/review code paths; no controlled background job boundary was found for document analysis. | Add bounded async analysis only if deployment can support it; preserve downloads and history during failures. |
| P2 | Current validation covers a useful but narrow ZIP/XML/security subset; no comprehensive cross-editor corpus was evidenced. | Build the corpus and report only observed compatibility. |

## Continued implementation evidence

`folio.opc` now provides read-only OPC inspection and binary/package comparison. The validator uses its content-type resolver and relationship inspection. Desktop history comparisons add package and binary details using the existing five-field row schema; website previews and merge review use the same package diff. Local version comparison validates the package before falling back when a semantic parser fails. Graph sync and restore continue to use immutable hashes and original bytes. It reports part changes, canonicalized XML equality, internal/external relationships, image hashes, same-byte relocations, embedded-part changes and relationship-linked placement metadata. Independent DOCX/XLSX/PPTX fixtures generated with python-docx, openpyxl and python-pptx exercise tables, formatting, images and charts. The three specifically named user documents were not found in the workspace and were not tested.

## Existing safeguards

The inspected code rejects duplicate ZIP names, unsafe ZIP paths, oversized packages/entries, bad CRCs, XML DTDs, malformed roots, unsafe main relationship targets and missing main parts. Object storage verifies SHA-256 on write/read. Graph pushes enforce permissions and expected branch base. These controls do not establish malware safety or full OPC conformance.

## Implementation order

1. OPC declarations, path/relationship resolver, and bounded package inspection.
2. Binary/package/semantic comparison result separation and graceful analysis states.
3. Preserve-only handling for unsupported OOXML plus merge safety checks.
4. Storage failure reconciliation and lifecycle tests.
5. UI background analysis and explicit warnings.
6. Independent corpus, negative security cases and deployment validation.

See the architecture, support matrix and security analysis for boundaries and limitations.
