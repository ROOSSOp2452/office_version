from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.urls import reverse
from releases.models import ApplicationRelease


class WebsiteSitemap(Sitemap):
    protocol = "https"
    domain = settings.PUBLIC_SITE_URL.removeprefix("https://").removeprefix("http://")

    def items(self):
        return ("home", "about", "contact", "desktop_download_select", "release_history",
                "document_version_control", "document_comparison", "git_for_documents")

    def location(self, item):
        return reverse(item)

    def get_domain(self, site=None):
        return self.domain

    def lastmod(self, item):
        if item == "release_history":
            return ApplicationRelease.objects.filter(status="published").exclude(published_at=None).order_by("-published_at").values_list("published_at", flat=True).first()
        return None
