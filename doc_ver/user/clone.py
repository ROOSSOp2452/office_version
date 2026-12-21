"""Resolve clone addresses through the existing repository permission boundary."""
import secrets
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from folio.repository_urls import parse_path, repository_path
from . import repositories
from .accounts import token_digest
from .desktop_auth import bearer
from .models import Account, DesktopToken, ManagedRepository, OwnerNamespace


def authenticated_account(request, pk):
    account = bearer(request)
    if account:
        return account
    scheme, _, token = request.headers.get('Authorization', '').partition(' ')
    key = DesktopToken.objects.select_related('account').filter(
        digest=token_digest(token), repository_id=pk, expires__gt=timezone.now(),
        account__is_active=True, account__status=Account.State.ACTIVE,
    ).first() if scheme == 'Bearer' and token and pk else None
    return key.account if key and secrets.compare_digest(key.session_hash, key.account.get_session_auth_hash()) else None


def address(request, repo):
    return request.build_absolute_uri(repository_path(repo.namespace, repo.name))


def context(request, repo):
    try:
        url = address(request, repo)
    except ValueError:
        return {'clone_url_unavailable': True}
    return {'clone_url': url, 'desktop_clone_url': 'docver://clone?' + urlencode({'url': url})}


@never_cache
@require_GET
def resolve(request, pk=None):
    try:
        if pk is None:
            pk, namespace, name = parse_path(request.GET.get('path', ''))
            if pk is None:
                owner = OwnerNamespace.objects.filter(key=namespace.casefold()).first()
                query = ManagedRepository.objects.filter(name_key=name.casefold())
                repo = query.filter(organization_id=owner.organization_id).first() if owner and owner.organization_id else query.filter(owner_id=owner.account_id).first() if owner else None
                pk = repo.pk if repo else None
        account = authenticated_account(request, pk)
        if not account:
            return JsonResponse({'error': 'Sign in to Doc-Ver.'}, status=401)
        repo = repositories.access(account, pk)
        try:
            canonical_url, legacy_only = address(request, repo), False
        except ValueError:
            canonical_url, legacy_only = request.build_absolute_uri(reverse('sync', args=[repo.pk])), True
        return JsonResponse({
            'version': 1, 'repository': repo.pk, 'identity': str(repo.clone_identity),
            'canonical_url': canonical_url, 'legacy_only': legacy_only, 'default_branch': repo.default_branch,
            'api_path': reverse('sync', args=[repo.pk]), 'graph_path': reverse('graph', args=[repo.pk]),
        })
    except (Http404, PermissionDenied):
        return JsonResponse({'error': 'Repository unavailable.'}, status=404)
    except (ValueError, UnicodeError):
        return JsonResponse({'error': 'Invalid repository address.'}, status=400)


@require_GET
def landing(request, namespace, name):
    # Browsers use the existing authenticated clone page; no credential redirects.
    from django.shortcuts import get_object_or_404
    from django.contrib.auth.views import redirect_to_login
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    from .repo_views import clone
    owner = get_object_or_404(OwnerNamespace, key=namespace.casefold())
    scope = {'organization_id': owner.organization_id} if owner.organization_id else {'owner_id': owner.account_id}
    repo = get_object_or_404(ManagedRepository, name_key=name.casefold(), **scope)
    return clone(request, repo.pk)
