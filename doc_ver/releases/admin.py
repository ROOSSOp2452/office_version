from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from .models import ApplicationRelease, ReleaseArtifact, BuildJob, DownloadLog, ReleaseActivity, ReleaseOperation


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ApplicationRelease)
class ReleaseAdmin(ReadOnlyAdmin):
    list_display = ("version", "channel", "status", "is_latest", "manage_release")
    list_filter = ("status", "channel")

    @admin.display(description="Release controls")
    def manage_release(self, obj):
        return format_html('<a href="{}">Build, validate and publish</a>', reverse("release_detail", args=[obj.pk]))


@admin.register(BuildJob)
class BuildAdmin(ReadOnlyAdmin):
    list_display = ("id", "release", "platform", "status", "source_commit", "started_at")
    list_filter = ("status", "platform")


for model in (ReleaseArtifact, DownloadLog, ReleaseActivity, ReleaseOperation):
    admin.site.register(model, ReadOnlyAdmin)
