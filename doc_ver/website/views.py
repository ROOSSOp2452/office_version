import json

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_safe

from user.accounts import limited
from .forms import ContactForm
from releases.models import ApplicationRelease


PAGES = {
    "home": ("Doc-Ver | Version Control for Word, Excel & PowerPoint",
             "Track Word, Excel and PowerPoint changes locally. Compare versions, merge branches and share document history with your team."),
    "about": ("About Doc-Ver | Git for documents",
              "Learn how Doc-Ver brings local-first version control to documents edited in Microsoft Office and WPS Office."),
    "contact": ("Contact Doc-Ver | Product questions and support",
                "Contact the Doc-Ver team about desktop installation, document repositories, collaboration or product feedback."),
}

LANDING_PAGES = {
    "document_version_control": {
        "title": "Document Version Control for Office Files | Doc-Ver",
        "description": "Keep a local, reviewable history of Word, Excel and PowerPoint files. Compare revisions, restore earlier versions and sync branches with Doc-Ver.",
        "heading": "Document version control for Office files",
        "intro": "Doc-Ver gives saved Word, Excel and PowerPoint files a clear history of commits, branches and comparisons, with local work available offline.",
        "sections": (
            ("Keep revisions connected to the file", "Create a repository from a document folder, review saved changes and commit selected files with a message. History stays with the repository instead of being split across filenames and email attachments."),
            ("Compare and restore versions", "Review supported text and structural changes in Word, Excel and PowerPoint documents. Open an earlier version, restore a file to your working folder and commit the restoration when you are ready."),
            ("Work locally, sync when ready", "Use local history without signing in. When you want to collaborate, publish a repository, fetch teammates’ branches, and push or merge changes through Doc-Ver."),
        ),
    },
    "document_comparison": {
        "title": "Compare Word, Excel & PowerPoint Documents | Doc-Ver",
        "description": "Review changes between saved Word, Excel and PowerPoint versions with Doc-Ver. Compare document text, spreadsheet cells, formulas and slide content.",
        "heading": "Compare changes across document versions",
        "intro": "Doc-Ver compares saved revisions inside a document’s local history so you can review what changed before restoring or sharing a version.",
        "sections": (
            ("Word documents", "Review paragraph and sentence changes, tables, media and formatting properties in supported DOCX files. The original Office package remains available for full layout review."),
            ("Excel workbooks", "Inspect worksheet changes, cell values, formulas and separate formatting properties in supported XLSX files."),
            ("PowerPoint presentations", "Review slide, shape, text and table changes in supported PPTX files. Package-part comparisons can also surface structural or binary changes."),
            ("Compare, then decide", "Choose two commits from history to compare. Restore a file from an earlier version or use branches to review an alternative before merging it."),
        ),
    },
    "git_for_documents": {
        "title": "Git-Style Version Control for Documents | Doc-Ver",
        "description": "Use commits, branches and merges for Office documents without managing a command-line Git workflow. Doc-Ver keeps local history and supports optional repository sync.",
        "heading": "Git-style version control for documents",
        "intro": "Doc-Ver brings familiar version control ideas to Office document folders through a desktop workflow built for reviewing saved files.",
        "sections": (
            ("Commit selected changes", "Review pending document changes in the desktop app, select the files to include and add a summary that helps explain the revision."),
            ("Use branches for alternatives", "Create a branch from a commit to explore a draft separately. Compare the branch with its starting point, review conflicts and merge when the result is ready."),
            ("Keep local ownership", "The desktop app stores local history and supports offline work. Connect to Doc-Ver when you choose to publish a repository and collaborate through shared branches."),
        ),
    },
}

FAQ = (
    ("Which documents can I track?", "Doc-Ver tracks Word (.docx), Excel (.xlsx) and PowerPoint (.pptx) files saved in Microsoft Office, WPS Office or another compatible editor."),
    ("Can I use Doc-Ver offline?", "Yes. Create a local repository, review changes and commit versions offline. Connect to your account when you want to publish or sync a repository."),
    ("Can I restore an earlier document?", "Yes. Choose a document from a previous commit in History and restore it to your working folder. Review the restored file and commit it when ready."),
    ("How do I install the desktop app?", "Choose Windows or Linux on the download page. On Windows 10 or 11, open DocVer-windows-x64.exe. On Ubuntu 24.04 x64, make DocVer-linux-x64 executable and open it. Extract directory archives completely before launching. Then choose your document folder."),
)


def page(request, name, *, status=200, **context):
    title, description = PAGES[name]
    origin = settings.PUBLIC_SITE_URL + "/"
    canonical = settings.PUBLIC_SITE_URL + reverse(name)
    graph = [
        {"@type": "Organization", "@id": origin + "#organization", "name": "Doc-Ver", "url": origin},
        {"@type": "WebSite", "@id": origin + "#website", "name": "Doc-Ver", "url": origin},
    ]
    if name == "home":
        graph.extend([
            {"@type": "SoftwareApplication", "name": "Doc-Ver", "applicationCategory": "BusinessApplication",
             "operatingSystem": "Windows 10, Windows 11, Linux",
             **({"softwareVersion": context["version"]} if context.get("version") else {}),
             "downloadUrl": settings.PUBLIC_SITE_URL + reverse("desktop_download_select"), "description": description,
             "featureList": ["Local document version history", "Compare supported Word, Excel and PowerPoint documents", "Branches and merges", "Offline workflows"]},
            {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in FAQ]},
        ])
    schema = json.dumps({"@context": "https://schema.org", "@graph": graph}).replace("<", "\\u003c")
    return render(request, f"website/{name}.html", {"title": title, "description": description,
                  "canonical": canonical, "schema": schema, "active": name, **context}, status=status)


@require_safe
def home(request):
    latest = ApplicationRelease.objects.filter(channel="stable", status="published", is_latest=True).first()
    return page(request, "home", faq=FAQ, version=latest.version if latest else None,
                version_display=latest.version if latest else "Coming soon")


@require_safe
def landing(request, name):
    details = LANDING_PAGES[name]
    canonical = settings.PUBLIC_SITE_URL + reverse(name)
    origin = settings.PUBLIC_SITE_URL + "/"
    schema = json.dumps({"@context": "https://schema.org", "@graph": [
        {"@type": "SoftwareApplication", "name": "Doc-Ver", "url": origin,
         "applicationCategory": "BusinessApplication", "operatingSystem": "Windows 10, Windows 11, Linux",
         "description": details["description"]},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": origin},
            {"@type": "ListItem", "position": 2, "name": details["heading"], "item": canonical},
        ]},
    ]}).replace("<", "\\u003c")
    return render(request, "website/landing.html", {**details, "canonical": canonical, "schema": schema,
        "active": "features", "related": LANDING_PAGES})


def document_version_control(request):
    return landing(request, "document_version_control")


def document_comparison(request):
    return landing(request, "document_comparison")


def git_for_documents(request):
    return landing(request, "git_for_documents")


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
    return render(request, "website/robots.txt", {"sitemap": settings.PUBLIC_SITE_URL + reverse("sitemap")},
                  content_type="text/plain")
