from pathlib import Path
from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_safe

VERSION = "1.1.0"


@require_safe
def select_download(request):
    routes = {"windows": "desktop_download", "linux": "desktop_download_linux"}
    route = routes.get(request.GET.get("os"))
    return redirect(route if route else reverse("home") + "#download")


@require_safe
def download(request, platform="windows"):
    linux = platform == "linux"
    filename = "FolioHistory" if linux else "FolioHistorySetup.exe"
    setting = "DESKTOP_LINUX_EXECUTABLE" if linux else "DESKTOP_INSTALLER"
    default = settings.BASE_DIR / "dist"
    if linux:
        default /= "linux"
    path = Path(
        getattr(settings, setting, default / filename)
    )
    try:
        installer = path.open("rb")
    except FileNotFoundError:
        raise Http404("The requested desktop download is not available.")
    return FileResponse(
        installer,
        as_attachment=True,
        filename=filename,
        content_type="application/octet-stream",
    )
