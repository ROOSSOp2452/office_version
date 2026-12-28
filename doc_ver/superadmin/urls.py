from django.urls import path
from . import views

app_name = "superadmin"

urlpatterns = [
    path("login", views.login_view, name="login"),
    path("login/", views.login_view, name="login_slash"),
    path("", views.overview, name="overview"),
    path("users/<int:pk>/", views.user_detail, name="user_detail"),
    path("users/<int:pk>/action/", views.user_action, name="user_action"),
    path("<str:name>/", views.section, name="section"),
]
