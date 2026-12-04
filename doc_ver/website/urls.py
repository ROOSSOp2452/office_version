from django.contrib.sitemaps.views import sitemap
from django.urls import path
from django.views.generic import RedirectView

from . import releases, views
from .sitemaps import WebsiteSitemap

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.about, name="about"),
    path("contact/", views.contact, name="contact"),
    path("welcome/", RedirectView.as_view(pattern_name="home", permanent=True), name="landing"),
    path("download/windows/", releases.download, name="desktop_download"),
    path("download/linux/", releases.download, {"platform": "linux"}, name="desktop_download_linux"),
    path("download/", releases.select_download, name="desktop_download_select"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", sitemap, {"sitemaps": {"website": WebsiteSitemap}}, name="sitemap"),
]
