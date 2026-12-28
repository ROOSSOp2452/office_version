# Super Admin console

The platform console is served at `/super-admin/` by the `superadmin` Django app. The dedicated login is `/super-admin/login` (also accepts a trailing slash). It uses the same username, email or mobile number and password as the regular Doc-Ver sign-in, then admits only active Django superusers. Regular accounts cannot enter the console, even when they are staff or organisation administrators. A Super Admin authenticating through regular sign-in is routed to the console, and direct requests to the ordinary dashboard are redirected there as well.

## Provision access

Apply database migrations and create the first platform administrator through Django's standard management command:

```powershell
cd doc_ver
python manage.py migrate
python manage.py createsuperuser
```

The configured `Account` model prompts for username, email and mobile. Keep platform administrator accounts limited to trusted operators. Do not set admin status from a public registration endpoint.

## What the console currently covers

- Overview counts and activity pulled from accounts, repositories, organisations, tracked files, snapshots, graph objects and releases.
- Search and pagination for users, repositories, organisations, documents, storage references, releases and console audit events.
- User profile view with personal repositories and organisation memberships.
- Account suspend, restore and session/token revocation. These operations require a reason, are POST-only and are recorded in `AdminAuditEvent`. Suspending the last active Super Admin is rejected.
- Release, artifact and worker job status from the existing release models. Build execution and release publication remain on the established release workflow and trusted worker.
- Database query, local media free-space, failed build, pending upload and pending object-deletion status.

No document body or graph object bytes are displayed. Storage entries show metadata and references only. The console does not delete repositories, clean up object storage, transfer ownership, alter organisation membership, change historical versions, publish releases, or modify platform settings.

## Audit records

`AdminAuditEvent` is append-only through the Django model API and is not registered in the ordinary Django Admin. Events include the actor, action, resource, required reason for account actions, before/after status, request IP and result. Database administrators can still modify database rows; deployments that require tamper evidence should export audit events to an independently controlled append-only log service.

## Model boundaries and remaining work

The current `Account` model has no persistent email/mobile verification flags, so the console does not claim to show verified status. Organisation and repository records do not currently define platform suspension states or admin ownership-transfer service APIs. Storage does not expose a safe inventory/reconciliation API for listing remote Hugging Face objects, and there is no recorded system telemetry for CPU, memory or failed API requests. The console therefore displays recorded database facts and local disk/database checks without fabricating those statuses or performing destructive cleanup. The current platform settings are deployment constants, so no runtime settings editor is provided.

## Architecture

`superadmin.views` handles access checks, query composition, pagination and responses. It reuses existing platform models and account revocation logic from `user.accounts`. `AdminAuditEvent` is the only new model and stores console audit events. Templates are isolated under `templates/superadmin`; routes use the `superadmin` namespace. The module adds no service, dependency, storage backend or deployment process.
