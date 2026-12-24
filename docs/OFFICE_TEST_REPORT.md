# Office test report

## Scope

Existing tests include package validation (`user/test_packages.py`), storage integrity (`user/test_object_storage.py`), graph/synchronization, clone, Excel and desktop workflow tests. They do not constitute the requested complete lifecycle or cross-editor corpus.

## Regression added

* XLSX main part declared through OPC `Default` is accepted when the MIME type matches.
* A matching part-specific `Override` takes precedence over a Default declaration.
* Relationship targets resolve relative to a source part, permit valid parent navigation within the package, decode URI escapes, and reject package escape, external URI and backslash targets.
* Independently generated DOCX/XLSX/PPTX documents with tables, formatting, images and charts pass validation and package inspection.
* Strict and Transitional DOCX main-part namespaces pass validation.
* Package diff reports exact binary changes, XML part changes, media byte changes and relationship-linked placement changes. Unknown embedded parts remain visible in package inspection.
* Analysis failures retain binary SHA-256 results.

## Verification status

`STORAGE_BACKEND=database` `scripts/test-all.py` run: 4 builder tests, 149 Django tests, and 91 desktop tests passed. Django system and migration checks passed. `test_restart` now receives the active file-backed database path explicitly. `folio.settings` honors the runner's temporary `FOLIO_TEST_DATABASE`; module-specific temporary homes take precedence, and the runner cleans up its database directory. The object-storage suite uses Django in-memory storage; it is not a live Hugging Face test. Default server storage startup still requires private Hugging Face configuration, and no credentials were read or changed. The three named documents were not found. No compatibility claim is made for Microsoft Office, WPS, LibreOffice or Google Workspace exports. No native application open/repair or interrupted-network run is available.

## Required future corpus

Record source editor/version, document features, SHA-256 before upload and after download/restore, validation result, package diff, semantic result, and native open result. Keep independently generated fixtures separate from fixtures built with production constants. Include Strict and Transitional OOXML, unusual relationship paths, VBA, embedded media, malformed packages, authorization failures and synchronization interruptions.
