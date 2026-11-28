import json
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from django.contrib import admin
from django.test import Client, TestCase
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

    def test_public_pages_and_metadata(self):
        titles = set()
        for name in ("home", "about", "contact"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name), {"source": "test"})
                self.assertTemplateUsed(response, "website/base.html")
                self.assertTemplateNotUsed(response, "dashboard/base.html")
                self.assertContains(response, "<h1>", count=1)
                tags = Metadata(response.content.decode()).tags
                url = "http://testserver" + reverse(name)
                self.assertIn(("link", {"rel": "canonical", "href": url}), tags)
                self.assertIn(("meta", {"property": "og:url", "content": url}), tags)
                self.assertIn(("meta", {"name": "twitter:card", "content": "summary"}), tags)
                titles.add(response.context["title"])
                graph = json.loads(response.context["schema"])["@graph"]
                self.assertEqual(graph[0]["@type"], "Organization")
                if name == "home":
                    self.assertEqual(graph[1]["@type"], "SoftwareApplication")
                    for item in graph[2]["mainEntity"]:
                        self.assertContains(response, item["name"])
        self.assertEqual(len(titles), 3)

    def test_indexing_and_legacy_route(self):
        response = self.client.get(reverse("sitemap"))
        locations = ElementTree.fromstring(response.content).findall(".//{*}loc")
        self.assertEqual({x.text for x in locations},
                         {"http://testserver" + reverse(x) for x in ("home", "about", "contact")})
        self.assertContains(self.client.get(reverse("robots")), "Disallow: /")
        self.assertRedirects(self.client.get("/welcome/"), "/", status_code=301)
        for path in ("/dashboard/", "/repositories/", "/login/"):
            self.assertIn("noindex", self.client.get(path)["X-Robots-Tag"])
        self.assertRedirects(self.client.get("/dashboard/"), "/login/?next=/dashboard/")

    def test_installer_download(self):
        with TemporaryDirectory() as temp:
            installer = Path(temp) / "setup.exe"
            installer.write_bytes(b"installer fixture")
            with self.settings(DESKTOP_INSTALLER=installer):
                response = self.client.get(reverse("desktop_download"))
                self.assertIn("FolioHistorySetup.exe", response["Content-Disposition"])
                self.assertEqual(b"".join(response.streaming_content), installer.read_bytes())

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
