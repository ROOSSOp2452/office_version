from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView, PasswordResetConfirmView
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.cache import never_cache

from . import accounts, forms, repositories
from .activity import summary
from .models import Account, DeletionRequest, Version


class ChangePassword(PasswordChangeView):
    def form_valid(self, form):
        result = super().form_valid(form)
        accounts.audit.info("Account %s changed password", self.request.user.pk)
        return result


class ResetPassword(PasswordResetConfirmView):
    def form_valid(self, form):
        result = super().form_valid(form)
        accounts.audit.info("Account %s completed password recovery", self.user.pk)
        return result


def page(request, title, form=None, **context):
    return render(request, "dashboard/form.html", {"title": title, "form": form, **context})


@require_http_methods(["GET", "POST"])
def register(request):
    form = forms.Register(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            form.add_error(None, "An account already uses one of these identifiers.")
        else:
            messages.success(request, "Account created. Sign in to continue.")
            target = request.GET.get("next", "")
            from django.utils.http import url_has_allowed_host_and_scheme
            if target.startswith("/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
                from urllib.parse import urlencode
                from django.urls import reverse
                return redirect(reverse("login") + "?" + urlencode({"next": target}))
            return redirect("login")
    return render(request, "dashboard/account_form.html", {"form": form, "title": "Create account", "registering": True})


@require_http_methods(["GET", "POST"])
def sign_in(request):
    form = forms.Login(request.POST or None)
    if request.method == "POST" and form.is_valid():
        account = authenticate(request, username=form.cleaned_data["identifier"], password=form.cleaned_data["password"])
        if account:
            with transaction.atomic():
                locked = Account.objects.select_for_update().filter(pk=account.pk, password=account.password,
                                                                     is_active=True).first()
                if locked and (locked.status != Account.State.PENDING or
                               DeletionRequest.objects.filter(account=locked, expires__gt=timezone.now()).exists()):
                    if locked.status == Account.State.DEACTIVATED:
                        locked.status = Account.State.ACTIVE
                        locked.save(update_fields=["status"])
                        accounts.audit.info("Account %s reactivated", locked.pk)
                    login(request, locked, backend=account.backend)
                    request.session.set_expiry(settings.SESSION_COOKIE_AGE if request.POST.get("remember") else 0)
                    if locked.is_superuser:
                        return redirect("superadmin:overview")
                    target = request.GET.get("next", "")
                    from django.utils.http import url_has_allowed_host_and_scheme
                    if locked.status == Account.State.ACTIVE and target.startswith("/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
                        return redirect(target)
                    return redirect("recovery" if locked.status == Account.State.PENDING else "dashboard")
        form.add_error(None, "Unable to sign in. Check your credentials or try again later.")
    return render(request, "dashboard/account_form.html", {"form": form, "title": "Sign in"})


@login_required
def overview(request, section="Dashboard"):
    if request.user.is_superuser:
        return redirect("superadmin:overview")
    count = request.user.repositories.count()
    repo_storage = repositories.storage_by_repository(request.user)
    storage = repositories.usage(sum(repo.used for repo in repo_storage), settings.ACCOUNT_BYTES)
    counts = {"documents": sum(repo.documents for repo in repo_storage),
              "versions": sum(repo.versions for repo in repo_storage)}
    visible_repositories = repositories.visible(request.user).select_related("owner", "organization")
    visits = visible_repositories.filter(repositoryvisit__account=request.user).order_by("-repositoryvisit__accessed")[:6]
    shared = visible_repositories.exclude(owner=request.user).order_by("-updated")[:6]
    recent_documents = (Version.objects.filter(file__repository__in=visible_repositories)
                        .select_related("file", "file__repository", "author").defer("data")
                        .order_by("-created_at")[:8])
    return render(request, "dashboard/dashboard.html", {**counts, "visits": visits, "updated": request.user.repositories.order_by("-updated")[:6],
                  "shared_repositories": shared,
                  "recent_documents": recent_documents,
                  "organizations": request.user.organization_memberships.select_related("organization").order_by("organization__name")[:6],
                  "repo_storage": repo_storage,
                  "commits": sum(repo.commits for repo in repo_storage), "title": section, "activity": summary(request.user),
                  "count": count, "remaining": max(0, settings.REPOSITORY_LIMIT-count), "storage": storage})


@login_required
@require_http_methods(["GET", "POST"])
def settings_page(request):
    form = forms.ContactForm()
    profile = forms.Profile(instance=request.user)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "profile":
                profile = forms.Profile(request.POST, instance=request.user)
                if profile.is_valid():
                    profile.save(commit=False).save(update_fields=["username", "bio", "timezone"])
                    messages.success(request, "Profile updated.")
                    return redirect("settings")
            elif action == "revoke_desktop":
                from .models import DesktopSession, DesktopToken
                with transaction.atomic():
                    DesktopSession.objects.filter(account=request.user).delete()
                    DesktopToken.objects.filter(account=request.user).delete()
                messages.success(request, "Desktop sessions revoked.")
            elif action == "contact":
                form = forms.ContactForm(request.POST)
                if form.is_valid():
                    if not request.user.check_password(form.cleaned_data["password"]):
                        raise ValidationError("Incorrect current password.")
                    accounts.challenge(request.user, form.cleaned_data["field"], form.cleaned_data["target"])
                    messages.success(request, "A verification code was sent to the new contact.")
            elif action == "verify":
                accounts.confirm_contact(request.user, request.POST.get("field"), request.POST.get("code", ""))
                messages.success(request, "Contact verified and updated.")
            elif action == "picture":
                from .pictures import thumbnail
                from .object_store import save_image
                save_image(request.user, "picture", thumbnail(request.FILES.get("picture")))
                messages.success(request, "Profile picture updated.")
            if (not form.is_bound or not form.errors) and (not profile.is_bound or not profile.errors):
                return redirect("settings")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        except IntegrityError:
            messages.error(request, "This contact is already registered.")
    return render(request, "dashboard/settings.html", {"title": "Account settings", "form": form, "profile": profile})


@login_required
@never_cache
def picture(request):
    from .object_store import read_image
    if not request.user.picture and not request.user.picture_storage:
        return redirect(static("user/default-profile.svg"))
    return HttpResponse(read_image(request.user, "picture"), content_type="image/png")


@login_required
@require_http_methods(["GET", "POST"])
def suspend(request, permanent=False):
    form = forms.ConfirmPassword(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if request.user.check_password(form.cleaned_data["password"]):
            try:
                accounts.suspend(request.user, permanent)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                logout(request)
                return redirect("login")
        else:
            form.add_error("password", "Incorrect password.")
    title = "Request permanent deletion" if permanent else "Deactivate account"
    note = ("You have 30 days to sign in and cancel. After that, your account, repositories and files will be permanently deleted."
            if permanent else "All sessions will end. Your data will be available when you next sign in.")
    return page(request, title, form, note=note)


@login_required
@require_http_methods(["GET", "POST"])
def recovery(request):
    with transaction.atomic():
        pending = DeletionRequest.objects.select_for_update().filter(account=request.user).first()
        if not pending:
            return redirect("dashboard")
        if pending.expires <= timezone.now():
            logout(request)
            return redirect("login")
        if request.method == "POST":
            account = pending.account
            account.status = Account.State.ACTIVE
            account.save(update_fields=["status"])
            pending.delete()
            accounts.revoke(account)
            login(request, account, backend="user.accounts.IdentifierBackend")
            accounts.audit.info("Account %s cancelled deletion", account.pk)
            return redirect("dashboard")
    return page(request, "Cancel account deletion", note=f"Your account is scheduled for deletion on {pending.expires:%Y-%m-%d %H:%M %Z}.")
