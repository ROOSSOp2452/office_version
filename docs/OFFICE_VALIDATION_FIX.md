# Office validation and repository push fix

## Findings

The desktop graph publisher reads content addressed blobs as bytes, base64 encodes them, and sends JSON. The server decodes with strict base64 validation and checks SHA-256 before package validation. The pull path verifies the received object hash before storing it; the repository graph endpoint is wrapped in a database transaction. The Hugging Face backend is not implicated by the available source evidence.

The previous validator required `word/document.xml`, `xl/workbook.xml`, or `ppt/presentation.xml`, only accepted a fixed Transitional relationship target, and mapped all ZIP/XML/relationship/content type failures to one generic message. That rejects valid packages whose root relationship points to another valid part path. No affected production document was available in this workspace, so the precise historical trigger remains unconfirmed. The new fixtures reproduce the fixed-path rejection class with nonstandard valid internal part names.

## Validation flow

Validation now checks filename and the configurable compressed/document limits, inspects ZIP paths, duplicate entries, entry count and expanded sizes, verifies ZIP CRCs, parses XML with network and entity resolution disabled, rejects DTDs, parses the root OPC relationship, resolves one internal target safely, checks that target exists and its content type matches the extension, then checks the document XML root and Strict or Transitional namespace. Macro-enabled XLSM packages remain byte-preserved; validation does not rewrite ZIP members.

Validation errors retain the API's existing `error` string response shape and include stable codes such as `INVALID_OFFICE_PACKAGE`, `PACKAGE_SIZE_EXCEEDED`, `PACKAGE_ENTRY_LIMIT_EXCEEDED`, `INVALID_OFFICE_RELATIONSHIP`, `INVALID_CONTENT_TYPE`, `INVALID_DOCUMENT_XML`, and `UNSUPPORTED_OFFICE_FORMAT`. Server diagnostics record stage, exception class, extension, size, and a sanitized `X-Request-ID`; they exclude file contents and credentials.

## Limits

These settings can be supplied as Django environment variables:

| Environment variable | Default | Purpose |
| --- | ---: | --- |
| `OFFICE_PACKAGE_MAX_COMPRESSED_BYTES` | `DOCUMENT_BYTES` (10 MiB by default) | Compressed upload size |
| `OFFICE_PACKAGE_MAX_UNCOMPRESSED_BYTES` | 64 MiB | Total expanded package size |
| `OFFICE_PACKAGE_MAX_ENTRIES` | 4096 | ZIP entry count |
| `OFFICE_PACKAGE_MAX_ENTRY_BYTES` | 32 MiB | One expanded ZIP entry |

The existing `DOCUMENT_BYTES` logical document limit still applies. These limits preserve ZIP bomb, traversal, duplicate entry, CRC, XML entity and unsafe relationship protections.

## Final regression fixes and verification

The existing Office round-trip test was decoupled from the validator's `FORMATS` internals. It now builds independent OPC fixtures with nonstandard document part names for DOCX, XLSX, XLSM, and PPTX, then checks exact bytes in the saved version and downloaded response. Package tests are discovered by Django's default runner and cover all four extensions, Strict OOXML, Unicode nested paths, invalid ZIP, compressed/uncompressed/per-entry/count limits, and invalid relationships/content types. Unsafe root relationship targets now receive `INVALID_OFFICE_RELATIONSHIP`.

Repository detail pages use `login_required` and intentionally redirect anonymous browser requests to `/login/?next=<requested path>`, including for public repositories. Authenticated users can view public repositories; unauthorized requests to private repositories return 404 without repository metadata. The tests also retain authenticated desktop clone/push/pull coverage. No authentication policy was weakened.

Verification used the project Windows `.venv` with both `STORAGE_BACKEND=database` and `DOCVER_STORAGE_BACKEND=database`:

| Command | Result |
| --- | --- |
| `python manage.py test user.tests user.test_graph --verbosity 2` | 27 passed |
| `python manage.py test user.test_packages user.tests.ModuleTests.test_all_office_formats_round_trip_exact_bytes --verbosity 2` | 9 passed, including XLSM macro payload preservation |
| `python manage.py test --verbosity 2` | 146 passed, 3 skipped |
| `python manage.py check` | Passed, no issues |
| `python manage.py makemigrations --check --dry-run` | Passed, no changes detected |
| `git diff --check` | Passed |

The three full-suite skips require file-backed SQLite for production lock semantics. No database model or migration changes are included. The fix is server-side; Windows and Linux desktop installers do not need rebuilding. Live Hugging Face integration and native desktop workflows were not performed.

On the production host, after deploying the source and setting any desired limit variables in `/opt/docver/config/web.env`:

```sh
cd /opt/docver/source/doc_ver
sudo -u docver-web python manage.py check --deploy
sudo -u docver-web python manage.py makemigrations --check --dry-run
sudo -u docver-web python manage.py test user.test_packages user.test_graph --noinput
git diff --check
sudo systemctl restart docver-gunicorn
sudo systemctl is-active docver-gunicorn
sudo journalctl -u docver-gunicorn -n 100 --no-pager
```

Do not run schema migrations for this change. Live Hugging Face integration and native desktop push/pull were not performed. Existing object storage, pending upload and cleanup architecture is unchanged.
