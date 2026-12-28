# SEO deployment guide

## Modified areas

The search indexing middleware and `website/tests.py`. Django's built-in sitemap view, sitemap routes, robots policy, settings, and infrastructure configuration are unchanged. No database migrations or third-party dependencies are required.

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
sudo systemctl restart docver-gunicorn
```

There are no database migrations or static asset changes. Restart only the existing Gunicorn service; do not restart or reconfigure the build worker.

## Post-deploy verification

```sh
curl --fail --silent --show-error https://doc-ver.roosso.website/robots.txt
curl --fail --silent --show-error https://doc-ver.roosso.website/sitemap.xml
curl --silent --show-error --head https://doc-ver.roosso.website/sitemap.xml
curl --silent --show-error --output /dev/null --write-out 'HTTP %{http_code}; redirect %{redirect_url}\n' http://doc-ver.roosso.website/sitemap.xml
curl --fail --silent --show-error https://doc-ver.roosso.website/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/document-version-control/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/document-comparison/ | head
curl --fail --silent --show-error https://doc-ver.roosso.website/git-for-documents/ | head
```

Confirm both sitemap requests return HTTP 200 and `Content-Type: application/xml`; neither sitemap response should include `X-Robots-Tag`. The plain HTTP request should return HTTP 301 with an HTTPS `Location`. Confirm `robots.txt` names `https://doc-ver.roosso.website/sitemap.xml`, sitemap XML contains only HTTPS public canonical pages, and private repository URLs, dashboard, authentication, admin, API and error responses retain `X-Robots-Tag: noindex`. Public HTML should remain indexable. Also verify `/releases/` and `/download/` have distinct canonicals and artifact downloads still require a published release.

## Search Console actions

After deployment, inspect the existing property (do not change DNS verification), use URL Inspection for the sitemap and the new canonical landing URLs, and submit `/sitemap.xml` once if needed. Review the sitemap's last read/status and fetch details. Avoid repeated indexing requests. Monitor Page indexing and Core Web Vitals reports; field data may take time to appear.

## Rollback

If public routes, metadata or crawl behavior regress, restore the previous application revision using the established source deployment process, collect static files from that revision, and restart only the existing Gunicorn service. No schema rollback is needed. Preserve the existing database and all release artifacts. Confirm homepage, download, authenticated dashboard and artifact authorization after rollback.
