# SEO deployment guide

## Modified areas

Website settings, public view and sitemap logic, robots and indexing middleware, public templates, and `website/tests.py`. No database migrations, third-party dependencies, infrastructure files, release worker code or desktop build configuration are changed.

## Prerequisites

- Deploy the application source to the existing authoritative production checkout, `/opt/docver/source` as described by [Ubuntu production deployment](ubuntu-production.md).
- Keep the existing `web.env`, database, release worker, Nginx configuration and signing keys unchanged.
- `DOCVER_PUBLIC_SITE_URL` is optional; the default is `https://doc-ver.roosso.website`. If configured, set it to the canonical HTTPS origin without a trailing slash.

## Application deploy and checks

From the existing production checkout, following the project's established controlled deploy procedure:

```sh
cd /opt/docver/source
git pull --ff-only
cd doc_ver
set -a
. /opt/docver/config/web.env
set +a
/opt/docver/worker-venv/bin/python manage.py test website
/opt/docver/worker-venv/bin/python manage.py check
/opt/docver/worker-venv/bin/python manage.py collectstatic --noinput
```

There are no database migrations. Static collection is safe and required by the existing deployment because robots now allows public static assets. Restart only the existing Gunicorn service through the approved host procedure after review; do not restart or reconfigure the build worker for these website-only changes.

## Post-deploy verification

```sh
curl --fail --silent --show-error https://doc-ver.roosso.website/robots.txt
curl --fail --silent --show-error https://doc-ver.roosso.website/sitemap.xml
curl --fail --silent --show-error https://doc-ver.roosso.website/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/document-version-control/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/document-comparison/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/git-for-documents/ | head
```

Confirm sitemap XML contains only HTTPS canonical pages, public static resources load, private routes still redirect or return authorization failures, `/releases/` and `/download/` have distinct canonicals, and artifact downloads still require a published release. Check response headers: public HTML must not carry noindex; dashboard, APIs, admin and errors should. Confirm no `X-Robots-Tag: noindex` on the sitemap.

## Search Console actions

After deployment, inspect the existing property (do not change DNS verification), use URL Inspection for the sitemap and the new canonical landing URLs, and submit `/sitemap.xml` once if needed. Review the sitemap's last read/status and fetch details. Avoid repeated indexing requests. Monitor Page indexing and Core Web Vitals reports; field data may take time to appear.

## Rollback

If public routes, metadata or crawl behavior regress, restore the previous application revision using the established source deployment process, collect static files from that revision, and restart only the existing Gunicorn service. No schema rollback is needed. Preserve the existing database and all release artifacts. Confirm homepage, download, authenticated dashboard and artifact authorization after rollback.
