# Doc-Ver cloning architecture

Implementation and verification: 2026-12-21–22. This change extends Folio; it does not implement the Git transport protocol. Native Git clients cannot clone these URLs. No production configuration, deployments, existing migrations, commits, or snapshots were replaced.

## Existing flow

The website exposed `/api/repositories/<pk>/` as the clone address. Desktop `DesktopActions.clone_remote` selected an empty folder and called `graph_sync.clone`. The latter initialized a local baseline, fetched the graph, imported commits, created nonempty branches, and materialized `main`. Credentials came from the desktop session/keyring. Legacy working-copy synchronization separately supports repository-scoped, one-hour tokens and per-file APIs.

Existing reusable components are `Remote`/`NoRedirect`, `session.access`, `graph_sync.import_graph`, content-addressed `storage`, branch/working-copy services, `repositories.access`, and the `OwnerNamespace` registry. Windows installer registration and portable Windows/Linux registration already support `docver://`; the desktop launcher already forwards links to the running process using a user-scoped socket.

## Proposed and implemented flow

```mermaid
flowchart LR
    Website[Website Clone menu] --> URL[HTTPS namespace/repository.docver]
    URL --> Desktop[Desktop confirmation and progress]
    URL --> CLI[docver clone]
    Desktop --> Clone[Shared folio.cloning service]
    CLI --> Clone
    Clone --> Session[Existing desktop session and OS keyring]
    Clone --> Resolver[Authenticated URL resolver]
    Resolver --> Permissions[Existing repository permissions]
    Clone --> Graph[Existing graph and object API]
    Graph --> Import[Folio parent-first graph import]
    Import --> Store[Verified local object store]
    Import --> Stage[Temporary working tree]
    Stage --> Destination[No-overwrite destination installation]
```

```mermaid
sequenceDiagram
    actor User
    participant Client as Desktop or CLI
    participant Session as Existing desktop session
    participant Server as Doc-Ver server
    participant Local as Local Folio store
    User->>Client: Canonical URL and destination
    Client->>Client: Validate selected origin and destination
    Note over Client: Desktop requires confirmation before cloning
    Client->>Session: Obtain access token for selected origin
    Client->>Server: Authenticated resolve(path)
    Server->>Server: Namespace lookup and repository permission check
    Server-->>Client: Canonical URL, UUID, numeric ID, relative endpoints
    Client->>Client: Validate identity and endpoint contract
    Client->>Server: GET graph
    Client->>Client: Validate nodes, refs, hashes, paths and DAG
    loop Missing content-addressed objects
        Client->>Server: GET graph object
        Client->>Local: Verify SHA-256 and store immutable object
    end
    Client->>Local: Import all graph nodes in parent-first order
    Client->>Local: Create all refs, including empty branches
    Client->>Local: Prepare selected branch in temporary directory
    Client->>Client: Install files without replacing existing paths
    Client->>Local: Commit canonical URL and stable remote identity
```

## URL and resolution contract

Canonical form:

```text
https://doc-ver.roosso.website/<namespace>/<repository>.docver
```

Personal usernames and organization slugs use the existing `OwnerNamespace.key` case-folded registry. Repository lookup uses the existing case-folded `name_key`. Display spelling is retained in the returned URL. Spaces and Unicode are percent-encoded. Components reject empty names, traversal components, slashes, backslashes, controls, URL delimiters, and ambiguous percent encoding. Repository names retain the existing 100-character form limit; namespaces retain 150 characters. New repository saves validate these rules.

The canonical URL also opens the authenticated clone page in a browser. Normal clone controls hide internal API addresses; an explicit legacy section retains them.

`GET /api/clone/resolve/?path=<percent-encoded repository path>` accepts canonical paths or the legacy `/api/repositories/<pk>/` path. `GET /api/repositories/<pk>/resolve/` resolves an already-bound remote after a rename or owner transfer. Both require a valid bearer credential and return `Cache-Control: ... no-store`.

Example response (identifiers are illustrative):

```json
{
  "version": 1,
  "repository": 42,
  "identity": "0739fa25-972c-49ea-962a-606144c1a937",
  "canonical_url": "https://doc-ver.roosso.website/writer/Budget.docver",
  "legacy_only": false,
  "default_branch": "main",
  "api_path": "/api/repositories/42/",
  "graph_path": "/api/repositories/42/graph/"
}
```

Errors: `400` invalid address, `401` missing/expired credentials, `404` unavailable repository or insufficient access. Public repositories still require authentication for graph cloning, matching the desktop graph authentication model. Deleted/inactive repositories cannot resolve through the permission service. Scoped credentials cannot resolve or fetch another repository.

Renames do not create aliases: an old URL is unavailable unless that name has subsequently been reused. Existing clones resolve their saved numeric ID and verify their saved UUID, so reuse of the old name cannot silently switch their remote. Fresh clones of a reused URL identify the repository currently at that URL. UUIDs are populated individually for existing repositories by a new migration.

Older repository names that cannot be represented safely remain available through existing APIs. Numeric resolution for such repositories returns `legacy_only: true` and the numeric URL. The website explains that renaming is required for a canonical URL. Nothing automatically renames existing data.

## Desktop and shared clone service

`folio.cloning.clone` is the orchestration entry point; `graph_sync.clone` remains a compatibility wrapper. Desktop browsing prefers `clone_path` while preserving `api_url` in listing responses. Canonical clones store `Repository.remote_url` and a separate `remote_identity` JSON object containing origin, numeric ID, and UUID. Fetch updates the displayed canonical URL after a verified rename.

The service validates the complete graph, including disconnected retained nodes, parent links, merge parents, branch heads, dates, commit identities, safe document paths, and case-colliding filenames. It imports the complete supported graph through the existing importer, preserves authors and timestamps, and creates every reference, including empty branches. No synthetic baseline is added. A selected branch or the server's configured default branch is materialized using existing Folio working-copy code.

Object downloads retain the existing content hash format. Previously cached objects are also verified before reuse. Existing 10 MiB per-document and 20 MiB local repository history quotas remain in force. Responses are bounded at the existing 34 MiB transfer scale. Oversized histories fail rather than being silently truncated.

History import is transactional. Working files are prepared in a private temporary sibling directory before destination installation. An empty destination is checked both before network activity and before installation. Existing repositories, nested repositories, history-store paths, symlinks, unsafe paths, and nonempty destinations are rejected. Installation uses the existing no-overwrite primitive. On an ordinary failure or cancellation, database changes roll back, installed unchanged files are removed, and concurrent edits are preserved. Verified immutable objects remain cached for retry.

Progress is delivered through callbacks. Desktop queues progress for a Qt timer and exposes Cancel through a progress dialog. Cancellation is checked between requests, commits, and file installations. Network failures and selected transient HTTP errors are retried up to twice after the initial attempt. Authentication, permission, and integrity failures are not automatically retried. Users can rerun a cancelled clone to reuse verified objects.

## CLI

The root `pyproject.toml` defines `docver = folio.cli:main` using `argparse` and the existing desktop dependency lock. In an environment with the repository's dependencies already installed:

```text
python -m pip install --no-deps -e .
docver clone "https://doc-ver.roosso.website/writer/Budget.docver" ./Budget
docver clone "https://doc-ver.roosso.website/team/Reports.docver" ./Reports --branch review
docver status ./Budget
docver remote -v --path ./Budget
```

Without installing the command, run `python -m folio.cli ...` from `doc_ver`. Sign in through Desktop first, then close Desktop before running the CLI. The CLI uses the same profile, keyring, preferences, migrations, and per-store `QLockFile`. `DOCVER_HOME` selects an isolated profile. `--server` explicitly selects a trusted server for self-hosted cloning; it does not create a session or transfer credentials from a different origin.

`status` uses Folio's local working-copy scan; it does not fetch remote changes. `remote -v` prints the saved origin. Clone supports an optional destination and `--branch`; Ctrl+C returns 130. Future commit/push/pull/fetch/branch/checkout/log/diff/merge commands can be added to the parser and dispatch to existing Folio services. No alternate version-control engine is introduced.

## URI integration and security

The existing OS registration remains unchanged. Windows uses a quoted executable plus quoted `%1`; Linux uses a quoted desktop-entry executable, `%u`, and `xdg-mime` with an argument vector. Both enter the same validated desktop handler:

```text
docver://clone?url=https%3A%2F%2Fdoc-ver.roosso.website%2Fwriter%2FBudget.docver
```

Exactly one `url` parameter is accepted. Unknown parameters, fragments, extra paths, credentials, malformed URLs, and unselected origins are rejected. `foliohistory://clone` and `docver://open` retain compatibility. Selecting the destination is followed by explicit confirmation before clone filesystem changes.

Credentials are retrieved only for the selected origin. HTTPS is required except for existing loopback development support. URLs cannot contain userinfo, queries, or fragments. Resolver responses must name the same origin and exact expected relative API/graph paths. Redirects are refused by `NoRedirect`; bearer credentials are never forwarded to a redirect destination. Canonical URLs, stored remote metadata, clipboard output, and CLI commands contain no credentials. Existing scoped tokens remain separate from URLs and are accepted by resolution and graph endpoints with their original repository scope, expiry, account state, and session revocation checks.

## Backward compatibility and migrations

- Existing numeric API routes, per-file synchronization, repository token creation, branch operations, graph identity format, and graph endpoints remain available.
- Existing local repositories with numeric remotes continue using their original remote transport. New clones upgrade numeric URLs to canonical URLs when representable.
- `folio/0008_repository_remote_identity` adds optional remote metadata and extends remote URL length; `user/0012_repository_clone_identity` adds and individually backfills immutable UUIDs.
- Existing migration branches and merge migration are untouched. Operators must apply the new server migrations through their normal release process. Desktop/CLI use their existing local migration mechanism.
- Existing unsupported names are not rewritten. A rename is needed only to obtain a canonical URL for those names.

## Verification

Automated tests cover personal/organization resolution, namespace case folding, public/private access, expired and scoped credentials, stale names, deleted repositories, legacy URLs, browser clone controls, malicious URLs, redirect rejection, endpoint-origin validation, full merge history, all references, empty branches, authors, missing/corrupted objects, verified-cache reuse, cancellation, retries, concurrent destination files, and install failure rollback. CLI dispatch/status/remote/locking and Windows/Linux registration are exercised separately, with OS registration calls mocked.

Validation used the existing Windows `.venv`, isolated databases/object stores, and offscreen Qt:

| Check | Result |
|---|---|
| `python scripts/test-all.py` | Passed: 4 builder tests, 111 web tests, 78 desktop/document tests; Django system check and migration consistency check also passed |
| Additional resolver/recovery tests: `manage.py test user.test_clone --noinput` | 21 passed, including three tests added after the full run |
| Existing-history upgrades: `python -m unittest tests.test_migration_history` | 3 passed, including the newly added server UUID backfill test and both released local migration histories |
| CLI wheel: `pip wheel --no-deps --no-build-isolation --no-cache-dir .` | Built successfully; console entry point and local migration verified in the wheel; generated workspace build artifacts removed |
| `git -c core.whitespace=cr-at-eol diff --check` | Passed; existing Windows line endings retained |

The full and targeted runs cover 197 distinct automated tests. Initial test runs exposed a mutated mock transport, an existing auth mock seam, and CLI test database leakage; these were corrected before the passing runs. Builder-test output uses mocked release operations; no production build or deployment occurred.

## Remaining limitations

- Native Windows shell activation, Linux desktop activation, installed CLI packaging, clipboard behavior, and interactive progress/cancellation still need acceptance testing on packaged applications. Mocked registration tests do not establish native OS behavior.
- No production server or real network service was contacted. TLS/proxy routing and deployed migrations remain operator verification tasks.
- Cancellation cannot interrupt a blocking HTTP read immediately; the existing request timeout is 40 seconds. Resolution/session refresh is not automatically retried, and there is no resumable byte-range download.
- A process kill or power loss during final filesystem installation can leave a partial destination or a temporary sibling directory. Database transactions prevent partial committed history, but database and filesystem changes are not one atomic transaction. Retrying refuses nonempty folders: preserve/review residual files and choose another empty folder. Automatic cleanup of arbitrary preexisting directories is deliberately unavailable.
- Concurrent local edits during failure recovery are preserved and may leave a nonempty destination that requires review before retry. Corrupted cached objects fail closed and require store repair; they are not silently overwritten.
- Cloning requires the resolver-enabled server. Older clients and APIs continue to work, but the new clone service does not silently fall back when the server lacks a resolver.
- All *supported* server graph history is retained. Existing quota limits, portable filename rules, and transfer limits can reject a repository; there is no shallow clone or history truncation fallback.
- The desktop uses its server default branch. Explicit branch selection is available in the shared service and CLI, not a new desktop branch picker.
- This is Doc-Ver transport, not Git wire-protocol compatibility.

## Changed files

Paths below are relative to the repository root and exclude preexisting user edits.

| Files | Purpose |
|---|---|
| `doc_ver/folio/repository_urls.py` | Shared URL/path/URI parsing and validation |
| `doc_ver/folio/cloning.py` | Resolution client and unified clone orchestration |
| `doc_ver/folio/graph_sync.py` | Reuse importer, verify cached objects, bind stable remotes, wrapper |
| `doc_ver/folio/graph_format.py` | Complete graph validation |
| `doc_ver/folio/remote.py` | Bounded responses and typed HTTP failures |
| `doc_ver/folio/models.py` | Local remote identity metadata and URL length |
| `doc_ver/folio/migrations/0008_repository_remote_identity.py` | Additive local schema migration |
| `doc_ver/folio/actions.py` | Desktop confirmation, progress, cancellation, trusted origins |
| `doc_ver/folio/configuration.py` | Canonical default server fallback |
| `doc_ver/folio/cli.py`, `pyproject.toml` | CLI and executable entry point |
| `doc_ver/user/clone.py` | Authenticated resolver and browser canonical route |
| `doc_ver/user/models.py`, `doc_ver/user/migrations/0012_repository_clone_identity.py` | Server UUID identity and safe backfill |
| `doc_ver/user/urls.py` | New resolver/canonical routes |
| `doc_ver/user/graph.py` | Preserve desktop auth and accept repository-scoped credentials |
| `doc_ver/user/repositories.py`, `doc_ver/user/forms.py` | Validate new repository names |
| `doc_ver/user/repo_views.py`, `doc_ver/user/collaboration_views.py` | Supply canonical clone information |
| `doc_ver/templates/dashboard/clone.html`, `doc_ver/templates/dashboard/clone_controls.html`, `doc_ver/templates/dashboard/repository.html` | Website clone controls and explicit legacy section |
| `doc_ver/static/dashboard/assets/js/clone.js` | Clipboard copy with accessible feedback |
| `doc_ver/user/test_clone.py`, `doc_ver/user/test_graph.py` | Resolver/clone tests and existing graph integration adaptation |
| `doc_ver/tests/test_clone_cli.py` | CLI, URI confirmation and platform registration tests |
| `doc_ver/tests/test_migration_history.py` | Populated server UUID backfill and existing-history upgrade verification |
| `docs/CLONE_ARCHITECTURE.md` | This architecture, contract, inventory, and verification record |

Preexisting edits to `folio/desktop_style.py`, `folio/excel_view.py`, `folio/window.py`, `launch.py`, `tests/packaged_check.py`, `PROJECT_ANALYSIS.md`, and UI redesign files were preserved and are not claimed as part of this implementation.
