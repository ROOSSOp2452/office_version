from django.urls import path
from . import views

urlpatterns = [
    path("download/", views.downloads, name="desktop_download_select"),
    path("download/windows/", views.download, name="desktop_download"),
    path("download/linux/", views.download, {"platform": "linux"}, name="desktop_download_linux"),
    path("download/<str:platform>/<str:version>/", views.download, name="release_download"),
    path("releases/", views.downloads, name="release_history"),
    path("api/releases/latest/", views.latest, name="release_latest"),
    path("dashboard/releases/", views.dashboard, name="release_dashboard"),
    path("dashboard/releases/<int:pk>/", views.detail, name="release_detail"),
    path("dashboard/releases/jobs/<int:pk>/logs/", views.logs, name="release_logs"),
    path("dashboard/releases/artifacts/<int:artifact_id>/download/", views.draft_download, name="release_draft_download"),
]
