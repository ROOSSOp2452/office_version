import secrets
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .accounts import token_digest
from .models import Account, DesktopToken
from .repo_views import download_response
from . import repositories as service


@csrf_exempt
@never_cache
@require_http_methods(["GET", "POST"])
def sync(request, pk, version_id=None):
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    key = DesktopToken.objects.select_related("account").filter(digest=token_digest(value), repository_id=pk,
        account__status=Account.State.ACTIVE, account__is_active=True, expires__gt=timezone.now()).first() if scheme == "Bearer" else None
    from .desktop_auth import bearer
    account = key.account if key and secrets.compare_digest(key.session_hash, key.account.get_session_auth_hash()) else bearer(request)
    if not account:
        return JsonResponse({"error": "A valid repository access token is required."}, status=401)
    try:
        repo = service.access(account, pk, "write" if request.method == "POST" else "read")
        if request.method == "POST":
            if version_id:
                return JsonResponse({"error": "Use the repository URL to push."}, status=405)
            file = request.FILES.get("document")
            if getattr(request, "upload_too_large", False):
                raise ValidationError("Document storage limit exceeded.")
            base = request.POST.get("base", "")
            if not base.isascii() or not base.isdigit() or len(base) > 19:
                raise ValidationError("Supply a valid base version.")
            if request.POST.get("action") == "remove":
                service.remove_working_file(account, pk, request.POST.get("name", ""), int(base))
                return JsonResponse({"removed": True})
            if not file:
                raise ValidationError("Supply document and base version (0 for a new file).")
            folder = request.POST.get("folder", "")
            name = f"{folder}/{file.name}" if folder else file.name
            version = service.commit(account, pk, name, file.read(settings.DOCUMENT_BYTES+1),
                request.POST.get("message", "Desktop push"), int(request.POST["base"]), "Pushed document changes")
            return JsonResponse({"version": version.pk, "hash": version.content_hash})
        versions = service.repo_versions(repo)
        if version_id:
            version = versions.filter(pk=version_id).first()
            if version is None:
                raise Http404
            return download_response(version)
        rows = versions.order_by("pk").values("pk", "file__file_name", "file__status", "content_hash", "size", "created_at", "message", "approved")
        return JsonResponse({"repository": pk, "name": repo.name, "versions": list(rows)})
    except (PermissionDenied, Http404):
        return JsonResponse({"error": "Repository or version unavailable."}, status=403)
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=409 if isinstance(error, service.Conflict) else 400)
