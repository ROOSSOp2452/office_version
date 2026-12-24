# Document integrity report

## Current guarantees in code

Repository object identity uses SHA-256. `object_store.persist` checks the supplied digest and writes content-addressed data; storage-backed writes are read back and verified before metadata is published. `object_store.read` verifies both size and digest. Downloads return stored object bytes. This architecture supports byte-exact restoration when the object exists and passes verification.

Office admission checks do not transform or reserialize uploaded bytes. Semantic libraries are used by comparison/preview code, not as the normal object storage representation. A semantic merge can produce a new binary, so that output must be treated as a separately validated object and must not be assumed to preserve unknown content.

## Limitations and remaining verification

* Storage backend failure and Django transaction failure are not one atomic transaction. Failed later graph operations can leave an unreferenced external object; cleanup/reconciliation needs explicit operational verification.
* Existing repository history and production object contents were not inspected or modified.
* Hugging Face production read/write and lifecycle round-trip have not been proven by this workspace audit.
* No native Office open/repair acceptance run or broad cross-editor corpus was available.
* Hash equality proves byte equality, not safety or successful native rendering.

## Continued implementation evidence

Tests exercise XLSX Default resolution and Override precedence, relative relationship resolution, independently generated DOCX/XLSX/PPTX package inspection, Strict/Transitional DOCX validation, unknown part preservation in analysis, and exact-byte object upload/download through existing graph/storage tests. No live Hugging Face backend was tested.

Restore behavior is covered in the complete passing desktop suite, including restore after edits, restoring deleted files, dirty working-copy handling, and rejecting corrupt snapshots. The restart subprocess now uses the explicit temporary test database path.
