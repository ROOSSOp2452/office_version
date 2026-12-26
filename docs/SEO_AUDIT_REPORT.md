# Doc-Ver SEO audit and implementation

## Executive summary

The public Django site already had page metadata, canonical links, a sitemap, JSON-LD and an indexing middleware. The audit found a robots policy that blocked the complete site except five exact URL patterns, including no path for required static assets, and two sitemap entries (`/download/` and `/releases/`) that rendered the same page. These are fixed in this change. Three useful capability pages were added, metadata uses the configured official HTTPS origin, and public content is linked from the homepage.

## Existing architecture

- Public pages are Django views in `website` and the release app, rendered through `templates/website/base.html`.
- `SearchIndexMiddleware` marks non-public routes and error responses `noindex, nofollow`.
- `WebsiteSitemap` supplies static public routes. Published release records remain the source for download content.
- Static assets are served from Django's public static root in production. User media, repository objects and release files have separate private or internal paths.
- There is no public article CMS or published article model. No CMS or database migration was added.

## Findings and severity

| Severity | Finding | Status / evidence |
|---|---|---|
| High | `robots.txt` used `Disallow: /`, with a small exact allowlist. Marketing pages not listed and `/static/` were blocked to crawlers. | Fixed: public routes are crawlable; application, API and private paths are disallowed; `/static/` is allowed. |
| High | Download and release-history sitemap URLs rendered the same view and content, while each had self-referencing canonicals. | Fixed: `/download/` presents installation and latest release information; `/releases/` presents the published version archive. Both have distinct metadata and canonical URLs. |
| Medium | Homepage title and H1 did not use the requested primary positioning. | Fixed: page title and H1 now describe version control for Word, Excel and PowerPoint. |
| Medium | New public capability topics had no landing pages or contextual links. | Fixed: document version control, document comparison and Git-style document workflow pages added and linked. |
| Medium | Canonical URLs used the request host, which could vary by host alias or scheme. | Fixed: generated using `DOCVER_PUBLIC_SITE_URL` (defaults to the official HTTPS origin). |
| Low | X-Robots-Tag policy did not explicitly noindex error responses or non-GET submissions. | Fixed in middleware. |
| Low | JSON-LD's software version could become “Coming soon.” | Fixed: softwareVersion is emitted only for an actual published stable release. |

## Root cause and sitemap fetch report

The duplicate was caused by both named URL routes calling `releases.views.downloads` without route-aware content or metadata. The robots issue was the literal deny-all rule in `templates/website/robots.txt`. Sitemap code itself uses Django's sitemap framework and includes the intended public canonical routes with HTTPS and the configured domain.

The supplied history says Search Console once reported “Couldn't fetch” while local and Googlebot user-agent requests succeeded. A live fetch of the production homepage, robots file and sitemap was attempted with the available web fetcher during this audit, but all three endpoints were reported inaccessible by that tool. This does not establish that the origin is down or explain the past Search Console warning. Check the current Search Console details and the production Nginx/Gunicorn access logs around Google's fetch time; verify HTTP status, TLS, DNS/IPv6, redirects, response body and timeout from an external network. No production request or infrastructure configuration was changed.

The sitemap's `X-Robots-Tag: noindex, noodp, noarchive` comes from Django's built-in `django.contrib.sitemaps.views.sitemap` response, not the project's search middleware or Nginx configuration. It is left in place: sitemap XML is a discovery feed, and this header does not by itself prevent Google from processing submitted sitemap URLs. Regression coverage records the framework behavior and separately checks that public HTML responses are not marked noindex.

## Implemented

- Public crawl rules that expose public routes and static resources while excluding internal application and storage paths.
- Stable, HTTPS canonical origin setting.
- Unique download and release-history content and metadata.
- Three capability pages with product-specific descriptions and links.
- Shared OG/Twitter metadata slots, WebSite/software JSON-LD and visible/structured breadcrumbs on capability pages.
- Published release-derived software version and release-history `lastmod`; no per-request generated dates.
- Automated sitemap, robots, canonical, route metadata and noindex regression coverage.

## Before and after

| Area | Before | After |
|---|---|---|
| Crawl policy | Deny all with five exact allow paths | Public site and static files crawlable; private route families excluded |
| Sitemap | Eight entries including duplicate download/release output | Eight distinct public pages with official HTTPS absolute URLs |
| Download/release | Same body and title/description | Separate installation and historical release experiences |
| Canonicals | Built from request host | Built from `DOCVER_PUBLIC_SITE_URL` |
| Landing content | No capability pages | Three substantive pages linked from home and each other |

## Security and privacy

Robots rules are crawler guidance, not access control. Authenticated views and release authorization remain enforced by their existing views. Sitemap membership excludes all account, dashboard, repository, API and artifact-download routes. Private media and repository graph paths are not referenced by SEO metadata. Only published release information is shown publicly.

## Remaining issues and limitations

- The social metadata template supports image overrides, but no approved public 1200×630 brand image is currently present; `og:image` is therefore omitted.
- No public blog/article CMS was created; existing project documentation is not automatically published as web content.
- No live Core Web Vitals or Lighthouse measurements were available. The pages use inline CSS and a small existing menu script; no performance score or improvement is claimed.
- No analytics was added because it requires a privacy and consent decision.
- Live Google Search Console processing and production headers remain unverified.
- Public-page competitor research is directional only; reliable search volume, ranking and difficulty data was unavailable and is not claimed.

## Verification

`python manage.py test website` passed (9 tests). `python manage.py check` passed. The full project suite discovered 99 tests and ran 99, with one skipped; it finished with two import errors because this checkout's virtual environment lacks `botocore` and `cryptography` (`user.test_object_storage` and `releases.tests`). Those are environment dependency gaps and occur before those test modules execute. No production system or external Search Console property was changed.
