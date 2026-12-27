import hashlib
import ipaddress
import logging
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.backends import ModelBackend
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.module_loading import import_string

from .models import Account, DeletionRequest, DesktopSession, DesktopToken, LoginWindow, Verification
from .validation import mobile_number

audit = logging.getLogger("django.security.folio")


def client_ip(request):
    """Resolve a client IP from the direct peer or the loopback Nginx proxy."""
    if request is None:
        return "unknown"
    remote = request.META.get("REMOTE_ADDR", "")
    try:
        peer = ipaddress.ip_address(remote)
    except ValueError:
        return "unknown"
    if peer.is_loopback:
        forwarded = request.META.get("HTTP_X_REAL_IP", "")
        try:
            return ipaddress.ip_address(forwarded).compressed
        except ValueError:
            pass
    return peer.compressed


def limited(keys, limit, minutes):
    now = timezone.now()
    with transaction.atomic():
        LoginWindow.objects.filter(expires__lte=now).delete()
        blocked = False
        for key in keys:
            digest = salted_hmac("folio.rate", key, algorithm="sha256").hexdigest()
            window, _ = LoginWindow.objects.select_for_update().get_or_create(
                key=digest, defaults={"expires": now + timedelta(minutes=minutes)})
            if window.attempts >= limit:
                blocked = True
            else:
                window.attempts += 1
                window.save(update_fields=["attempts"])
    return blocked


class IdentifierBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or password is None:
            return None
        identifier = username.strip().lower()
        if "@" in identifier:
            lookup = {"email__iexact": identifier}
        else:
            try:
                identifier = mobile_number(identifier)
                lookup = {"mobile": identifier}
            except ValidationError:
                lookup = {"username__iexact": identifier}
        ip = client_ip(request)
        keys = ["identifier/" + identifier, "ip/" + ip]
        if limited(keys[:1], 10, 10) or limited(keys[1:], 100, 10):
            audit.warning("Login throttled")
            return None
        account = Account.objects.filter(**lookup).first()
        if account is None:
            Account().set_password(password)
        elif account.check_password(password) and account.is_active:
            from django.db.models import F
            digests = [salted_hmac("folio.rate", k, algorithm="sha256").hexdigest() for k in keys]
            LoginWindow.objects.filter(key__in=digests, attempts__gt=0).update(attempts=F("attempts")-1)
            audit.info("Authenticated account %s", account.pk)
            return account
        audit.warning("Invalid login")


class AccountAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.user.status != Account.State.ACTIVE:
            if request.user.status == Account.State.PENDING and request.path in ("/recovery/", "/logout/"):
                return self.get_response(request)
            if request.user.status == Account.State.PENDING:
                return redirect("recovery")
            logout(request)
            return redirect("login")
        if request.user.is_authenticated:
            from zoneinfo import ZoneInfo
            with timezone.override(ZoneInfo(request.user.timezone)):
                return self.get_response(request)
        return self.get_response(request)


def revoke(account):
    account.session_epoch = uuid.uuid4()
    account.save(update_fields=["session_epoch"])
    DesktopToken.objects.filter(account=account).delete()
    DesktopSession.objects.filter(account=account).delete()
    Verification.objects.filter(account=account).delete()
    for session in Session.objects.iterator():
        if session.get_decoded().get("_auth_user_id") == str(account.pk):
            session.delete()


@transaction.atomic
def suspend(actor, permanent):
    account = Account.objects.select_for_update().get(pk=actor.pk, status=Account.State.ACTIVE)
    from .models import Organization
    for org in Organization.objects.select_for_update().filter(memberships__account=account, memberships__role="owner"):
        if not org.memberships.filter(role="owner").exclude(account=account).exists():
            raise ValidationError("Transfer organization ownership before deactivating or deleting your account.")
    account.status = Account.State.PENDING if permanent else Account.State.DEACTIVATED
    account.save(update_fields=["status"])
    if permanent:
        now = timezone.now()
        DeletionRequest.objects.create(account=account, requested=now, expires=now + timedelta(days=30))
    revoke(account)
    audit.warning("Account %s entered %s", account.pk, account.status)


def challenge(account, field, target):
    if limited([f"contact/{account.pk}"], 6, 30):
        raise ValidationError("Too many verification requests. Try again later.")
    code = f"{secrets.randbelow(1000000):06d}"
    if field == "mobile" and not settings.SMS_SENDER:
        raise ValidationError("SMS verification is unavailable. Contact the administrator.")
    with transaction.atomic():
        Verification.objects.update_or_create(account=account, field=field, defaults={
            "target": target, "digest": salted_hmac("folio.contact", code).hexdigest(),
            "expires": timezone.now() + timedelta(minutes=10), "attempts": 0})
        try:
            if field == "email":
                send_mail("Verify your Doc-Ver email", f"Your verification code is {code}.",
                          settings.DEFAULT_FROM_EMAIL, [target])
            else:
                import_string(settings.SMS_SENDER)(target, code)
        except Exception:
            raise ValidationError("Verification delivery failed. Try again later.") from None


def confirm_contact(account, field, code):
    with transaction.atomic():
        pending = Verification.objects.select_for_update().filter(account=account, field=field,
                    expires__gt=timezone.now(), attempts__lt=5).first()
        if pending and constant_time_compare(pending.digest, salted_hmac("folio.contact", code).hexdigest()):
            setattr(account, field, pending.target)
            account.save(update_fields=[field])
            pending.delete()
            audit.info("Account %s verified %s", account.pk, field)
            return
        if pending:
            pending.attempts += 1
            pending.save(update_fields=["attempts"])
    raise ValidationError("The verification code is invalid or expired.")


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()
