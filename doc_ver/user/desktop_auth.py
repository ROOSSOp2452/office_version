import base64
from datetime import timedelta
from hashlib import sha256
import re
import secrets
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from rest_framework.decorators import api_view, authentication_classes, permission_classes

from .accounts import token_digest
from .models import Account, DesktopSession


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def authorize(request):
    params = request.GET
    challenge, state, port = (params.get(k, "") for k in ("challenge", "state", "port"))
    if not (
        re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)
        and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", state)
        and re.fullmatch(r"[0-9]{1,5}", port)
        and 1024 <= int(port) <= 65535
    ):
        return render(request, "dashboard/desktop_failure.html", {"title": "Unable to connect Doc-Ver"}, status=400)
    if request.method == "GET":
        return render(request, "dashboard/desktop_consent.html", {"title": "Sign in to Doc-Ver"})
    DesktopSession.objects.filter(expires__lte=timezone.now()).delete()
    code = secrets.token_urlsafe(32)
    DesktopSession.objects.create(
        account=request.user,
        code=token_digest(code),
        challenge=challenge,
        epoch=request.user.get_session_auth_hash(),
        expires=timezone.now() + timedelta(minutes=2),
    )
    return redirect(f"http://127.0.0.1:{port}/callback?" + urlencode({"code": code, "state": state}))


def valid(session):
    return (
        session
        and session.expires > timezone.now()
        and session.account.is_active
        and (
            session.account.status == Account.State.ACTIVE
            and secrets.compare_digest(session.epoch, session.account.get_session_auth_hash())
        )
    )


def bearer(request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme != "Bearer" or not token:
        return None
    session = (
        DesktopSession.objects.select_related("account")
        .filter(access=token_digest(token), access_expires__gt=timezone.now())
        .first()
    )
    return session.account if valid(session) else None


@never_cache
@api_view(["POST"])
@authentication_classes([])
@permission_classes([])
@transaction.atomic
def token(request):
    action = request.data.get("grant_type")
    if action == "authorization_code":
        session = (
            DesktopSession.objects.select_related("account")
            .select_for_update()
            .filter(code=token_digest(str(request.data.get("code", ""))))
            .first()
        )
        verifier = str(request.data.get("verifier", ""))
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        if not valid(session) or not secrets.compare_digest(challenge, session.challenge):
            return JsonResponse({"error": "Expired or invalid authorization code."}, status=401)
    elif action in ("refresh_token", "revoke"):
        session = (
            DesktopSession.objects.select_related("account")
            .select_for_update()
            .filter(refresh=token_digest(str(request.data.get("refresh_token", ""))))
            .first()
        )
        if not valid(session):
            return JsonResponse({"error": "Sign in again."}, status=401)
        if action == "revoke":
            session.delete()
            return JsonResponse({"revoked": True})
    else:
        return JsonResponse({"error": "Unknown grant type."}, status=400)
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    session.code = None
    session.access, session.refresh = token_digest(access), token_digest(refresh)
    session.access_expires = timezone.now() + timedelta(minutes=15)
    session.expires = timezone.now() + timedelta(days=30)
    session.save()
    return JsonResponse(
        {
            "access_token": access,
            "refresh_token": refresh,
            "expires_in": 900,
            "username": session.account.username,
            "email": session.account.email,
        }
    )
