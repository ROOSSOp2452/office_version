# Office security analysis

## Existing controls observed

Admission limits compressed size, expanded total size, entry count and individual entry size; rejects duplicate ZIP names, absolute/backslash/dot-segment paths and failed CRC checks. XML parsing disables entity resolution, network access and DTD loading, and rejects a declared doctype. The main relationship must be a single internal Office document relationship with a safe target. Upload and graph endpoints apply repository authorization and branch-base checks. Stored objects are checked against their SHA-256 and size.

## Gaps and risks

* `ZipFile.testzip()` and XML parsing consume resources; explicit CPU/time and XML node/depth limits are not established in this code.
* Nested relationship targets and external relationships are now recorded by `folio.opc`; external targets are never fetched. The shared engine is an analysis reader, not a replacement for admission validation of every relationship.
* Office parsers are complex native-format libraries and may encounter hostile structures. A structurally valid package is not proof of malware-free content.
* Embedded executables, macros, formulas, external links and OLE objects must remain inert. The application should never launch Office automation or evaluate these features.
* Preview rendering is not demonstrated to run in an isolated, resource-limited, network-restricted worker.
* Comparison parsers have package-specific resource checks in some modules, not one shared budget.

## Required policy

Security/admission failures block storage. Analysis or preview failures after admission must not remove or hide the original verified object. External relationship URLs remain inert strings. Unknown and executable-like parts are preserved as bytes and are never executed. Any future renderer must use a separate process/container with resource and network limits. Add adversarial tests for traversal, duplicate and ambiguous entries, bombs, malformed XML, relationship escapes, encrypted archives and authorization boundaries.

This review is a code-level assessment, not a malware certification or production penetration test.
