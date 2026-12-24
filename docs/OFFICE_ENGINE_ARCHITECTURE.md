# Office engine architecture

## Data flow and boundaries

```text
local file -> admission/security -> immutable SHA-256 object -> graph commit/ref
                         |                              |
                         +-> OPC inspection -> analysis cache/results
                                              -> package/semantic diff and preview
```

The binary object is authoritative. Admission may reject an unsafe, malformed or policy-exceeding file. Once admitted, optional analysis must not modify the bytes or block download/restore. Preview output is derived and disposable. Repository graph and authorization remain in Django.

## Current implementation map

| Boundary | Current code | Notes |
|---|---|---|
| Admission | `doc_ver/user/packages.py`, `file_api.py`, `graph.py` | ZIP and main-part validation uses the shared content-type resolver and bounded OPC relationship/XML inspection. |
| Immutable objects | `doc_ver/user/object_store.py`, `GraphObject` | Digest identity and verified storage reads/writes. |
| Graph/sync | `doc_ver/user/graph.py`, `file_api.py`, `folio/graph_sync.py`, `folio/remote.py` | Branch refs, manifests, upload/download and conflict bases. |
| Package compare | `doc_ver/folio/opc.py` | Read-only part hashes, canonical XML, relationship, embedded resource, image and placement comparison. |
| Semantic compare | `doc_ver/folio/office_diff.py`, `excel.py`, `powerpoint.py`, `word_structure.py` | Desktop file/history compare combines existing semantics with package rows. `compare_for_storage` validates before degrading to package/binary results. |
| Merge | `doc_ver/user/reviews.py`, `doc_ver/folio/merging.py` | Supported semantic merge paths with manual conflict fallback. |
| Desktop | `doc_ver/folio/monitor.py`, `working_copy.py`, `window.py` | File detection, staging, UI and sync; comparison can run in the UI request/action path. |

## OPC inspection API

`folio.opc.inspect` reads bounded ZIP members without rewriting them and records resolved MIME types, hashes, sizes, XML canonical forms, and relationships. `folio.opc.compare` distinguishes binary equality from part changes, relationships, embedded resources, image bytes and relationship-linked geometry. Internal relationship targets resolve against their source part; external targets are inert metadata. Unknown parts remain represented by hash and size. The validator handles Strict and Transitional main namespaces. Server preview/merge and desktop comparison consume these results. The shared reader still needs broader OPC conformance testing and uses conservative analysis limits; admission uses configured per-part and package limits.

The inspector should report structural/security validation separately from analysis support. It should not rewrite a package. Resource budgets must cover entry count, compressed and expanded bytes, per-part bytes, XML bytes/depth, and analysis work.

## Difference contract

* Binary: input SHA-256 equality; always available after successful storage.
* Package: part additions/removals/hash changes and relationship changes; unknown resources remain visible.
* Semantic: best-effort document-aware results, with explicit partial/unsupported/failure state.

If hashes differ, the UI must not imply binary identity. Volatile metadata may be labeled separately but not silently ignored. Merge is allowed only when all changed components can be preserved safely; otherwise return manual conflict.

## Storage and transaction design

Object keys are content addressed. Verify a completed write before storing its reference. Graph refs and object metadata are transactional in Django; bucket writes are not part of the database transaction. Retain retryable orphan cleanup and idempotent upload behavior. Deletion must check every version/branch reference before removing an object. Existing migration/production data changes are out of scope without separate approval.
