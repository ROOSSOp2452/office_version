from pathlib import Path
import json
import shutil

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_safe

from .forms import ReleaseForm
from .models import ApplicationRelease, BuildJob, DownloadLog, ReleaseArtifact
from . import services

manager_required = user_passes_test(lambda u: u.is_active and u.is_staff and u.has_perm("releases.change_applicationrelease"))


def available(platform, version=None, channel="stable"):
    if platform not in ("windows", "linux") or channel not in ("stable", "beta", "alpha"):
        raise Http404
    query = ReleaseArtifact.objects.select_related("release").filter(platform=platform, architecture="x64", release__status="published")
    query = query.filter(release__version=version) if version else query.filter(release__is_latest=True, release__channel=channel)
    return get_object_or_404(query)


@require_safe
def downloads(request):
    # Retain the existing homepage OS selector while making /download/ a landing page.
    route = {"windows": "desktop_download", "linux": "desktop_download_linux"}.get(request.GET.get("os"))
    if route:
        return redirect(route)
    is_history = request.resolver_match.url_name == "release_history"
    releases = ApplicationRelease.objects.filter(status="published").prefetch_related("artifacts").order_by("-published_at")
    latest = (releases.filter(is_latest=True, channel="stable").first()
              or releases.filter(is_latest=True, channel="beta").first()
              or releases.filter(is_latest=True, channel="alpha").first())
    page_description = "Browse published Doc-Ver versions, release notes, supported platforms and SHA-256 checksums." if is_history else "Download Doc-Ver for Windows and Linux. Find published desktop releases, installation instructions, release notes and SHA-256 checksums."
    schema_graph = [{"@type": "WebSite", "name": "Doc-Ver", "url": settings.PUBLIC_SITE_URL + "/"}]
    if latest:
        schema_graph.append({"@type": "SoftwareApplication", "name": "Doc-Ver", "applicationCategory": "BusinessApplication",
            "operatingSystem": "Windows 10, Windows 11, Linux", "softwareVersion": latest.version,
            "downloadUrl": settings.PUBLIC_SITE_URL + "/download/", "description": page_description})
    schema = json.dumps({"@context": "https://schema.org", "@graph": schema_graph}).replace("<", "\\u003c")
    return render(request, "website/downloads.html", {"releases": releases,
        "latest": latest, "is_history": is_history,
        "title": "Doc-Ver Release History and Version Notes" if is_history else "Download Doc-Ver for Windows and Linux",
        "description": page_description,
        "canonical": settings.PUBLIC_SITE_URL + ("/releases/" if is_history else "/download/"), "schema": schema})


@require_safe
def download(request, platform="windows", version=None):
    artifact = available(platform, version)
    path = services.release_path(artifact.relative_path)
    if not path.is_file() or path.stat().st_size != artifact.file_size:
        raise Http404("Artifact is unavailable.")
    if request.method == "GET":
        with transaction.atomic():
            ReleaseArtifact.objects.filter(pk=artifact.pk).update(download_count=F("download_count") + 1)
            DownloadLog.objects.create(artifact=artifact, user=request.user if request.user.is_authenticated else None)
    response = HttpResponse(content_type="application/octet-stream")
    response["X-Accel-Redirect"] = "/_releases/" + artifact.relative_path
    response["Content-Disposition"] = f'attachment; filename="{artifact.filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@manager_required
@require_safe
def draft_download(request, artifact_id):
    artifact = get_object_or_404(ReleaseArtifact.objects.select_related("release"), pk=artifact_id,
                                 release__status="draft")
    try:
        services.verify(artifact)
    except (ValidationError, OSError):
        raise Http404("Draft artifact is unavailable or failed checksum verification.")
    if request.method == "GET":
        with transaction.atomic():
            ReleaseArtifact.objects.filter(pk=artifact.pk).update(download_count=F("download_count") + 1)
            DownloadLog.objects.create(artifact=artifact, user=request.user)
    response = HttpResponse(content_type="application/octet-stream")
    response["X-Accel-Redirect"] = "/_releases/" + artifact.relative_path
    response["Content-Disposition"] = f'attachment; filename="{artifact.filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_safe
def latest(request):
    if request.GET.get("architecture", "x64") != "x64":
        raise Http404
    artifact = available(request.GET.get("platform"), channel=request.GET.get("channel", "stable"))
    response = JsonResponse(artifact.release.manifest["artifacts"][artifact.platform])
    response["Cache-Control"] = "no-store"
    return response


@manager_required
@require_http_methods(["GET", "POST"])
def dashboard(request):
    form = ReleaseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        release = form.save(commit=False)
        release.created_by = request.user
        release.save()
        services.audit(release, request.user, "created")
        return redirect("release_detail", pk=release.pk)
    root = Path(settings.RELEASE_ROOT)
    free = shutil.disk_usage(root).free if root.exists() else None
    return render(request, "releases/dashboard.html", {"form": form, "releases": ApplicationRelease.objects.all(),
        "title": "Desktop releases", "used": ReleaseArtifact.objects.aggregate(n=Sum("file_size"))["n"] or 0, "free": free})


@manager_required
@require_http_methods(["GET", "POST"])
def detail(request, pk):
    release = get_object_or_404(ApplicationRelease, pk=pk)
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action in ("build", "retry"):
                platforms = ["windows", "linux"] if request.POST.get("platform") == "both" else [request.POST.get("platform")]
                services.enqueue(release, platforms, request.user, action == "retry", request.POST.get("packaging", "onefile"))
            elif action == "cancel":
                services.cancel(get_object_or_404(BuildJob, pk=request.POST.get("job"), release=release), request.user)
            elif action == "validate":
                notes = request.POST.get("validation_notes", "").strip()
                if not notes:
                    raise ValidationError("Enter the native OS test results.")
                artifact = get_object_or_404(ReleaseArtifact, pk=request.POST.get("artifact"), release=release)
                services.verify(artifact)
                artifact.validation_notes, artifact.validated_at, artifact.validated_by = notes, timezone.now(), request.user
                artifact.save()
                services.audit(release, request.user, "native_validation", f"{artifact.platform}: {notes}")
            elif action in ("publish", "rollback"):
                services.publish(release, request.user, request.POST.get("channel") or None)
            elif action == "unpublish":
                services.unpublish(release, request.user)
            elif action == "delete":
                services.delete_release(release, request.user)
                return redirect("release_dashboard")
            else:
                raise ValidationError("Unknown action.")
            messages.success(request, "Release action recorded.")
        except (ValidationError, OSError) as error:
            messages.error(request, "; ".join(error.messages) if isinstance(error, ValidationError) else str(error))
        return redirect("release_detail", pk=pk)
    return render(request, "releases/detail.html", {"release": release, "title": "Release " + release.version,
        "activities": release.releaseactivity_set.order_by("-created_at")[:50]})


@manager_required
@require_safe
def logs(request, pk):
    job = get_object_or_404(BuildJob, pk=pk)
    # Derive from the integer ID, never trust stored or client-supplied paths.
    path = Path(settings.BUILD_LOG_ROOT) / f"{job.pk}.log"
    content = "Build has not started."
    if path.is_file():
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 128 * 1024))
            content = stream.read().decode("utf-8", errors="replace")
    response = HttpResponse(content, content_type="text/plain; charset=utf-8")
    response["X-Build-Status"] = job.status
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
