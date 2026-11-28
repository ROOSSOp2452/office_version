from django.contrib.sitemaps import Sitemap
from django.urls import reverse


class WebsiteSitemap(Sitemap):
    def items(self):
        return ("home", "about", "contact")

    def location(self, item):
        return reverse(item)
