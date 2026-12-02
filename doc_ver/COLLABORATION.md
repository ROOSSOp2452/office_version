# Organization and repository collaboration

## Run and upgrade

From `doc_ver`, with the existing virtual environment activated:

```powershell
python manage.py migrate
python manage.py check
python manage.py runserver
```

Migrations 0008-0011 add collaboration models, preserve existing public visibility and creator metadata, and reserve personal/organization namespaces in one unique table. Existing repository IDs, document versions, graph objects, commits and branches remain in place. Migration 0008 was generated and applied during implementation; do not regenerate or replace it on an existing installation. The remaining migrations were also applied in this workspace.

Open `/dashboard/collaboration/` for organizations, teams, invitations and notifications. Organization management pages are `/organizations/<id>/<section>/`, where section is overview, repositories, members, teams, invitations, activity or settings. Repository access settings are `/repositories/<id>/collaboration/`. Existing repository settings and document views remain available. Namespaced repository URLs are `/<username-or-organization-slug>/<repository-name>/`.

## Behavior

- Organization creation establishes the creator as owner. Private organization resources require membership; outside collaborators receive only explicit repository access.
- Organization members receive no private repository access by default. Owners can configure defaults and member repository creation. Internal repositories grant ordinary organization members read access; outside collaborators do not inherit it.
- Direct sharing uses invitations. Acceptance is tied to the authenticated account's email, expiration and pending status. Tokens are single use; resend rotates them. Existing direct collaborator records remain valid after migration.
- Team grants apply only within their organization. Removing team membership removes that grant while preserving other valid sources. The highest applicable role wins.
- The permission service is consulted by repository views, downloads, document commits, graph sync and merge operations. Revocation affects subsequent remote requests and never deletes local desktop documents.
- Branch rules use case-sensitive shell patterns (`main`, `release/*`). All matching rules apply. Rules can restrict pushers/mergers, prevent direct pushes and deletion, require review and approvals, and prohibit self approval. Approvals bind to both reviewed heads, and revoked reviewers stop counting. The existing merge planner requires every conflict to be resolved before writing the format-preserving result.
- Repository transfer requires destination acceptance. Transfer checks source authorization again, namespace conflicts and destination quotas, then changes ownership without rewriting history. Direct collaborators remain; organization-team grants are cleared and pending repository invitations cancelled. An internal repository becomes private on transfer to a person.
- Sole organization owners cannot leave, be removed, demoted or deactivate their account. Ownership transfer promotes another active member before demoting the transferring owner. Organizations must be emptied of repositories before deletion.
- Shared repositories do not count toward personal repository quotas. Personal limits remain 10 repositories, 10 MiB per document, 20 MiB per repository and the existing account limit. Organization accounting is separate, including branch history.

## Permission matrix

| Operation | Read | Triage | Write | Maintain | Admin |
| --- | --- | --- | --- | --- | --- |
| View, diff, download, clone, fetch, pull | Yes | Yes | Yes | Yes | Yes |
| Approve/reject merge requests | No | Yes | Yes | Yes | Yes |
| Commit, push, create branches/reviews | No | No | Yes | Yes | Yes |
| Merge subject to protection | No | No | Yes | Yes | Yes |
| Edit name/description | No | No | No | Yes | Yes |
| Purge versions, subject to protection | No | No | No | Yes | Yes |
| Collaborators, teams, visibility, protection | No | No | No | No | Yes |
| Delete or request transfer | No | No | No | No | Yes |

| Organization role | Authority |
| --- | --- |
| Owner | All management, ownership transfer and empty-organization deletion |
| Admin | Members except ownership, teams, settings, repositories and repository access |
| Member | Explicit, team and default repository access; create only if enabled |
| Outside | Explicit repository grants; no private organization management/resources |

## API

The collaboration API uses the existing browser session plus CSRF token, or the existing desktop `Authorization: Bearer <access-token>` mechanism. The bearer credential must come from the existing desktop authorization/token flow. Do not send browser session credentials without CSRF protection.

GET endpoints:

| Endpoint | Response |
| --- | --- |
| `/api/collaboration/` | Accessible repositories with namespace/category/effective role, organizations with roles/creation permission, account invitations, notifications |
| `/api/organizations/<id>/` | Authorized overview, visible repositories/teams/members; admins also receive invitations and audit records |
| `/api/repositories/<id>/access/` | Effective role and visibility; admins also receive collaborators, invitations, team grants and protection summaries |
| `/api/organizations/<id>/?q=<username-or-email>` | Authorized member search, maximum 20 results |
| `/api/repositories/<id>/access/?q=<username-or-email>` | Authorized collaborator search, maximum 20 results |
| `/api/desktop/repositories/` | Repository and organization catalog for desktop clients |
| `/api/repositories/<id>/graph/` | Existing graph protocol, permission checked on every request |
| `/api/repositories/<id>/` | Existing version manifest and legacy synchronization |

POST JSON objects (or form fields) to the relevant collaboration endpoint with an `action` field. These action routes intentionally follow the project's existing GET/POST API style rather than adding a new REST framework dependency.

| Scope | Action | Fields |
| --- | --- | --- |
| Root, or organization for edit | `organization.save` | name, slug, email, description, website, visibility, default_permission, members_can_create |
| Organization | `organization.delete` | none; owner only, organization must have no repositories |
| Organization | `organization.transfer` | account: active member ID |
| Organization | `organization.leave` | none |
| Organization | `member.save` | account, role; empty role removes membership |
| Organization or repository | `invitation.create` | identifier: username/email, role |
| Root | `invitation.respond` | kind: organization/repository/transfer, token, response: accept/decline/cancel/resend |
| Organization | `team.save` | optional team ID, name, slug, description, visibility: visible/secret |
| Organization | `team.delete` | team |
| Organization | `team.member` | team, account, maintainer boolean, remove boolean |
| Repository | `team.access` | team, role; empty role revokes grant |
| Repository | `collaborator.save` | account, role; modifies accepted collaborators only; empty role revokes |
| Root, or repository for edit | `repository.save` | name, description, organization ID for creation, visibility: private/public/internal |
| Repository | `repository.delete` | none |
| Repository | `repository.transfer` | destination username/slug, organization boolean |
| Repository | `protection.save` | optional rule ID, pattern, prevent_direct_push, require_merge_request, minimum_approvals, prevent_self_approval, prevent_deletion, allowed_pushers/allowed_mergers lists of account IDs |
| Repository | `protection.delete` | rule |
| Root | `notification.read` | notification ID |

Example invitation:

```json
{"action":"invitation.create","identifier":"colleague@example.com","role":"write"}
```

Example acceptance, posted to `/api/collaboration/`:

```json
{"action":"invitation.respond","kind":"repository","token":"<returned-token>","response":"accept"}
```

Success returns JSON identifiers/status or `{ "ok": true }`. Errors: 400 invalid fields, 401 unauthenticated, 403 insufficient authority/CSRF failure, 404 inaccessible resources, 409 reuse/transfer/uniqueness conflicts. Expired invitation responses return `status: expired` without granting access. Existing merge request creation, review, approval and selective merge remain under `/repositories/<id>/branches/` with session/CSRF authentication.

## Desktop integration

Remote operations now include **Browse repositories**, with an account selector and repository namespace, category and effective role. Publishing offers the personal account or an organization that permits repository creation. Existing Clone/Fetch/Pull/Push/Sync continue through authenticated APIs; server-side permission and branch checks remain authoritative. Repository settings and merge-request review open the authenticated browser workflow. Local edits and commits remain possible offline; pushing requires current authorization.

The existing desktop OAuth-like PKCE flow, credential storage and document synchronization format are preserved. Rebuild the Windows executable separately to distribute these source changes; no packaged installer was produced by this implementation.

## Quotas, email and operational limits

New organizations copy defaults from `FOLIO_ORG_REPOSITORY_LIMIT` (100), `FOLIO_ORG_MEMBER_LIMIT` (100), and `FOLIO_ORG_STORAGE_BYTES` (2147483648). Existing organization limits are configurable in Django admin; they are not editable by organization admins. Invite delivery reuses the configured Django mailer. An unavailable mailer leaves the dashboard invitation usable and it can be resent. Registration/sign-in must use the invited email.

The existing document graph and desktop working-copy protocol still use `main` as the default branch; changing the stored default-branch value directly is unsupported. Organization logos are uploaded after creation through settings, using the existing validated PNG/JPEG thumbnail processor. API lists are bounded for notifications, invitations and audit events but repository catalogs are not paginated. Audit retention/exports and queued email delivery are not implemented. No Windows installer or production deployment was performed. Production-scale database concurrency and load testing remain deployment work; the configured SQLite database serializes write transactions.

## Validation

```powershell
python manage.py test user website --noinput
python manage.py test user.test_collaboration --noinput
python manage.py makemigrations --check --dry-run
$env:QT_QPA_PLATFORM = 'offscreen'
python -m unittest tests.test_workflow tests.test_office_branches
python -m unittest tests.test_desktop
```

Run desktop UI tests in a separate process: the older workflow tests leave database references to their removed temporary directories, so combining all desktop suites in a single process causes watcher failures unrelated to collaboration. The collaboration tests cover invitations, identity, expiry, reuse, role restrictions, team/direct grants and revocation, isolation, protected branches, approval revocation, transfer preservation/conflicts, quotas, namespaces, sole-owner safety, CSRF, API privacy, organization pages and desktop authorization revocation. The web suite retains its existing skipped concurrency test for in-memory SQLite.

## Source changes

New files:

- `user/permissions.py`: centralized effective access and protected-branch checks.
- `user/collaboration.py`: transactional organization/team/invitation/transfer services.
- `user/collaboration_views.py`: dashboard adapters and authenticated API.
- `user/namespaces.py`: transactionally reserved owner namespaces.
- `user/context_processors.py`: organization switcher and notification counters.
- `user/test_collaboration.py`: authorization and workflow regression coverage.
- `user/migrations/0008_organizationinvitation_organizationmembership_and_more.py`, `0009_preserve_repository_metadata.py`, `0010_owner_namespaces.py`, `0011_reserve_existing_namespaces.py`.
- `templates/dashboard/collaboration.html`, `organization.html`, `collaborators.html`, `invitation_list.html`.
- `COLLABORATION.md`.

Modified files:

- `.gitignore`: retain schema migration source; ignore caches, local database and virtual environment.
- `user/models.py`, `repositories.py`, `repo_views.py`, `reviews.py`, `graph.py`, `forms.py`, `accounts.py`, `views.py`, `urls.py`, `admin.py`.
- `doc_ver/settings.py`, `doc_ver/urls.py`.
- `folio/actions.py`, `folio/graph_sync.py`.
- `templates/dashboard/base.html`, `form.html`, `repository.html`, `list.html`, `history.html`, `clone.html`, `branches.html`.

Existing website templates, document comparison engines and Office format handling were retained.
