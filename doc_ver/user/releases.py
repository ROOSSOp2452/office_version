from pathlib import Path
from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render

VERSION = "1.1.0"


def landing(request):
    return render(request, "dashboard/landing.html", {"title": "Folio History", "version": VERSION})


def download(request):
    path = Path(
        getattr(settings, "DESKTOP_INSTALLER", settings.BASE_DIR / "dist" / "FolioHistorySetup.exe")
    )
    try:
        installer = path.open("rb")
    except FileNotFoundError:
        raise Http404("The Windows installer has not been built.")
    return FileResponse(
        installer,
        as_attachment=True,
        filename="FolioHistorySetup.exe",
        content_type="application/octet-stream",
    )
