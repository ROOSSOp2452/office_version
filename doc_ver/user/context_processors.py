from django.db.models import Q
from django.utils import timezone
from .models import OrganizationMembership, OrganizationInvitation, RepositoryInvitation, RepositoryTransfer, Notification


def collaboration_navigation(request):
    if not request.user.is_authenticated:
        return {}
    pending = sum(model.objects.filter(email__iexact=request.user.email, status="pending", expires__gt=timezone.now()).count()
                  for model in (OrganizationInvitation, RepositoryInvitation, RepositoryTransfer))
    return {"nav_organizations": OrganizationMembership.objects.filter(account=request.user).select_related("organization"),
            "pending_invitation_count": pending,
            "unread_notification_count": Notification.objects.filter(account=request.user, read=False).count()}
