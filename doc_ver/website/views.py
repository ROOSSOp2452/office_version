import json

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from user.accounts import limited
from .forms import ContactForm
from releases.models import ApplicationRelease


PAGES = {
    "home": ("Doc-Ver | Document version control for Office",
             "Track Word, Excel and PowerPoint changes locally. Compare versions, merge branches and share document history with your team."),
    "about": ("About Doc-Ver | Git for documents",
              "Learn how Doc-Ver brings local-first version control to documents edited in Microsoft Office and WPS Office."),
    "contact": ("Contact Doc-Ver | Product questions and support",
                "Contact the Doc-Ver team about desktop installation, document repositories, collaboration or product feedback."),
}

FAQ = (
    ("Which documents can I track?", "Doc-Ver tracks Word (.docx), Excel (.xlsx) and PowerPoint (.pptx) files saved in Microsoft Office, WPS Office or another compatible editor."),
    ("Can I use Doc-Ver offline?", "Yes. Create a local repository, review changes and commit versions offline. Connect to your account when you want to publish or sync a repository."),
    ("Can I restore an earlier document?", "Yes. Choose a document from a previous commit in History and restore it to your working folder. Review the restored file and commit it when ready."),
    ("How do I install the desktop app?", "Choose Windows or Linux on the download page. On Windows 10 or 11, open DocVer-windows-x64.exe. On Ubuntu 24.04 x64, make DocVer-linux-x64 executable and open it. Extract directory archives completely before launching. Then choose your document folder."),
)


def page(request, name, *, status=200, **context):
    title, description = PAGES[name]
    canonical = request.build_absolute_uri(reverse(name))
    origin = request.build_absolute_uri(reverse("home"))
    graph = [{"@type": "Organization", "@id": origin + "#organization", "name": "Doc-Ver", "url": origin}]
    if name == "home":
        graph.extend([
            {"@type": "SoftwareApplication", "name": "Doc-Ver", "applicationCategory": "BusinessApplication",
             "operatingSystem": "Windows 10, Windows 11, Linux", "softwareVersion": context.get("version", ""),
             "downloadUrl": request.build_absolute_uri(reverse("home") + "#download"), "description": description},
            {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in FAQ]},
        ])
    schema = json.dumps({"@context": "https://schema.org", "@graph": graph}).replace("<", "\\u003c")
    return render(request, f"website/{name}.html", {"title": title, "description": description,
                  "canonical": canonical, "schema": schema, "active": name, **context}, status=status)


@require_safe
def home(request):
    latest = ApplicationRelease.objects.filter(channel="stable", status="published", is_latest=True).first()
    return page(request, "home", faq=FAQ, version=latest.version if latest else "Coming soon")


@require_safe
def about(request):
    return page(request, "about")


@require_http_methods(["GET", "POST"])
def contact(request):
    form = ContactForm(request.POST if request.method == "POST" else None)
    status = 200
    if request.method == "POST":
        if limited(["website/contact/" + request.META.get("REMOTE_ADDR", "")], 5, 10):
            form.add_error(None, "Too many submissions. Please try again in ten minutes.")
            status = 429
        elif form.is_valid():
            if not form.cleaned_data["website"]:
                form.save()
            messages.success(request, "Your inquiry has been received. Thank you for contacting Doc-Ver.")
            return redirect("contact")
    return page(request, "contact", form=form, status=status)


@require_safe
def robots(request):
    return render(request, "website/robots.txt", {"sitemap": request.build_absolute_uri(reverse("sitemap"))},
                  content_type="text/plain")
