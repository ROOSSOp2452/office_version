from django.conf import settings
from django.db import models


class AdminAuditEvent(models.Model):
    """Append-only record of actions performed through the platform console."""
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=80)
    resource = models.CharField(max_length=200)
    reason = models.CharField(max_length=500, blank=True)
    previous = models.JSONField(default=dict)
    updated = models.JSONField(default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    result = models.CharField(max_length=20, default="success")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Administrative audit events are append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Administrative audit events cannot be deleted.")
