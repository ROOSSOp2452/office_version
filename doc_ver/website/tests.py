import json
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import ContactInquiry


class Metadata(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class WebsiteTests(TestCase):
    data = {"full_name": "Alex Smith", "email": "alex@example.com", "subject": "Office files",
            "inquiry_type": "product", "message": "Which file formats can I compare?"}

    def test_signed_in_navigation_to_public_pages(self):
        account = get_user_model().objects.create_user(
            "website-reader", "reader@example.com", mobile="+919111111119")
        self.client.force_login(account)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        tags = Metadata(response.content.decode()).tags
        links = {attrs.get("href") for tag, attrs in tags if tag == "a"}
        for name in ("home", "about", "contact"):
            with self.subTest(page=name):
                self.assertIn(reverse(name), links)
                page = self.client.get(reverse(name))
                self.assertTemplateUsed(page, f"website/{name}.html")
                self.assertContains(page, f'href="{reverse("dashboard")}"')
                self.assertTrue(page.wsgi_request.user.is_authenticated)
        self.assertIn(reverse("desktop_download"), links)
        self.assertIn(reverse("desktop_download_linux"), links)
        self.assertNotIn(reverse("desktop_download_select"), links)

    def test_public_pages_and_metadata(self):
        titles = set()
        for name in ("home", "about", "contact"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name), {"source": "test"})
                self.assertTemplateUsed(response, "website/base.html")
                self.assertTemplateNotUsed(response, "dashboard/base.html")
                self.assertContains(response, "<h1>", count=1)
                tags = Metadata(response.content.decode()).tags
                url = "https://doc-ver.roosso.website" + reverse(name)
                self.assertIn(("link", {"rel": "canonical", "href": url}), tags)
                self.assertIn(("meta", {"property": "og:url", "content": url}), tags)
                self.assertIn(("meta", {"name": "twitter:card", "content": "summary"}), tags)
                titles.add(response.context["title"])
                graph = json.loads(response.context["schema"])["@graph"]
                self.assertEqual(graph[0]["@type"], "Organization")
                self.assertEqual(graph[1]["@type"], "WebSite")
                if name == "home":
                    self.assertEqual(graph[2]["@type"], "SoftwareApplication")
                    for item in graph[3]["mainEntity"]:
                        self.assertContains(response, item["name"])
        self.assertEqual(len(titles), 3)

    def test_indexing_and_legacy_route(self):
        for method in ("get", "head"):
            with self.subTest(sitemap_method=method.upper()):
                response = getattr(self.client, method)(reverse("sitemap"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/xml")
                self.assertIsNone(response.get("X-Robots-Tag"))
        response = self.client.get(reverse("sitemap"))
        locations = ElementTree.fromstring(response.content).findall(".//{*}loc")
        public_names = ("home", "about", "contact", "desktop_download_select", "release_history",
                        "document_version_control", "document_comparison", "git_for_documents")
        self.assertEqual({x.text for x in locations},
                         {"https://doc-ver.roosso.website" + reverse(x) for x in public_names})
        robots = self.client.get(reverse("robots"))
        self.assertContains(robots, "Allow: /static/")
        self.assertContains(robots, "Disallow: /dashboard/")
        self.assertContains(robots, "Sitemap: https://doc-ver.roosso.website/sitemap.xml")
        self.assertRedirects(self.client.get("/welcome/"), "/", status_code=301)
        private_paths = ("/dashboard/", "/repositories/", "/login/", "/settings/", "/admin/", "/api/",
                         "/private-owner/private-repository/")
        for path in private_paths:
            with self.subTest(private_path=path):
                self.assertIn("noindex", self.client.get(path)["X-Robots-Tag"])
        self.assertIn("noindex", self.client.get("/does-not-exist/")["X-Robots-Tag"])
        self.assertRedirects(self.client.get("/dashboard/"), "/login/?next=/dashboard/")

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_http_requests_redirect_permanently_to_https(self):
        response = self.client.get(reverse("sitemap"))
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "https://testserver/sitemap.xml")

    def test_landing_and_release_pages_have_distinct_metadata(self):
        pages = ("document_version_control", "document_comparison", "git_for_documents")
        canonicals = set()
        titles = set()
        for name in pages:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)
            tags = Metadata(response.content.decode()).tags
            canonical = next(attrs["href"] for tag, attrs in tags if tag == "link" and attrs.get("rel") == "canonical")
            title = next(attrs["content"] for tag, attrs in tags if tag == "meta" and attrs.get("name") == "description")
            canonicals.add(canonical)
            titles.add(title)
            self.assertNotIn("noindex", response.get("X-Robots-Tag", ""))
            self.assertContains(response, "Download Doc-Ver")
            graph = json.loads(response.context["schema"])["@graph"]
            self.assertEqual(graph[0]["@type"], "SoftwareApplication")
            self.assertEqual(graph[1]["@type"], "BreadcrumbList")
        self.assertEqual(len(canonicals), len(pages))
        self.assertEqual(len(titles), len(pages))
        download = self.client.get("/download/")
        history = self.client.get("/releases/")
        self.assertNotEqual(download.context["title"], history.context["title"])
        self.assertNotEqual(download.context["canonical"], history.context["canonical"])
        self.assertEqual(download.context["canonical"], "https://doc-ver.roosso.website/download/")
        self.assertEqual(history.context["canonical"], "https://doc-ver.roosso.website/releases/")
        self.assertEqual(json.loads(download.context["schema"])["@graph"][0]["@type"], "WebSite")

    def test_installer_download_requires_published_release(self):
        self.assertEqual(self.client.get(reverse("desktop_download")).status_code, 404)

    def test_operating_system_selection(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'name="os" required')
        self.assertContains(response, 'value="windows"')
        self.assertContains(response, 'value="linux"')
        for platform, route in (("windows", "desktop_download"), ("linux", "desktop_download_linux")):
            self.assertRedirects(self.client.get(reverse("desktop_download_select"), {"os": platform}),
                                 reverse(route), fetch_redirect_response=False)
        for platform in ("", "macos", "../../secret"):
            self.assertTemplateUsed(self.client.get(reverse("desktop_download_select"), {"os": platform}),
                                    "website/downloads.html")

    def test_linux_download_requires_published_release(self):
        self.assertEqual(self.client.get(reverse("desktop_download_linux")).status_code, 404)

    def test_contact_validation_storage_and_confirmation(self):
        self.assertTrue(admin.site.is_registered(ContactInquiry))
        self.assertContains(self.client.post("/contact/", {**self.data, "email": "invalid"}),
                            "Enter a valid email")
        self.assertFalse(ContactInquiry.objects.exists())
        response = self.client.post("/contact/", self.data, follow=True)
        self.assertContains(response, "Your inquiry has been received")
        inquiry = ContactInquiry.objects.get()
        self.assertEqual(inquiry.status, ContactInquiry.Status.PENDING)
        self.assertEqual(inquiry.email, self.data["email"])
        self.client.get("/contact/")
        self.assertEqual(ContactInquiry.objects.count(), 1)

    def test_spam_and_throttling(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post("/contact/", self.data).status_code, 403)
        for _ in range(5):
            self.assertRedirects(self.client.post("/contact/", {**self.data, "website": "bot"}), "/contact/")
        self.assertEqual(self.client.post("/contact/", self.data).status_code, 429)
        self.assertFalse(ContactInquiry.objects.exists())

    def test_contact_rate_limit_separates_proxy_visitors_and_ignores_direct_spoof(self):
        proxied_a = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_REAL_IP": "198.51.100.20",
                     "HTTP_X_FORWARDED_FOR": "203.0.113.99"}
        for _ in range(5):
            self.assertEqual(self.client.post("/contact/", {**self.data, "website": "bot"},
                                              **proxied_a).status_code, 302)
        self.assertEqual(self.client.post("/contact/", {**self.data, "website": "bot"},
                                          **proxied_a).status_code, 429)
        proxied_b = {**proxied_a, "HTTP_X_REAL_IP": "198.51.100.21"}
        self.assertEqual(self.client.post("/contact/", {**self.data, "website": "bot"},
                                          **proxied_b).status_code, 302)
        direct = {"REMOTE_ADDR": "198.51.100.22", "HTTP_X_REAL_IP": "198.51.100.20"}
        self.assertEqual(self.client.post("/contact/", {**self.data, "website": "bot"},
                                          **direct).status_code, 302)
