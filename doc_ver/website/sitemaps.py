from django.contrib.sitemaps import Sitemap
from django.urls import reverse


class WebsiteSitemap(Sitemap):
    def items(self):
        return ("home", "about", "contact", "desktop_download_select", "release_history")

    def location(self, item):
        return reverse(item)
