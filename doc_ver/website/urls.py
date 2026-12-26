from django.contrib.sitemaps.views import sitemap
from django.urls import path
from django.views.generic import RedirectView

from . import views
from .sitemaps import WebsiteSitemap

urlpatterns = [
    path("", views.home, name="home"),
    path("about/", views.about, name="about"),
    path("contact/", views.contact, name="contact"),
    path("document-version-control/", views.document_version_control, name="document_version_control"),
    path("document-comparison/", views.document_comparison, name="document_comparison"),
    path("git-for-documents/", views.git_for_documents, name="git_for_documents"),
    path("welcome/", RedirectView.as_view(pattern_name="home", permanent=True), name="landing"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", sitemap, {"sitemaps": {"website": WebsiteSitemap}}, name="sitemap"),
]
