from django.urls import path

from apps.core import views

app_name = "core"

urlpatterns = [
    path("", views.DashboardView.as_view(), name="home"),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path("health/", views.HealthView.as_view(), name="health"),
]
