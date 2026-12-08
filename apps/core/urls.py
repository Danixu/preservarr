from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.urls import path

from apps.core import views

app_name = "core"

urlpatterns = [
    path("", views.DashboardView.as_view(), name="home"),
    path(
        "login/",
        login_not_required(views.PreservarrLoginView.as_view()),
        name="login",
    ),
    path(
        "logout/",
        login_not_required(auth_views.LogoutView.as_view()),
        name="logout",
    ),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path(
        "health/",
        login_not_required(views.HealthView.as_view()),
        name="health",
    ),
]
