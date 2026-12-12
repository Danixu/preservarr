from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.urls import path
from django.views.i18n import JavaScriptCatalog

from apps.core import views

app_name = "core"

urlpatterns = [
    path(
        "jsi18n/",
        login_not_required(JavaScriptCatalog.as_view()),
        name="javascript-catalog",
    ),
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
    path(
        "jobs/cancel/",
        views.JobCancelView.as_view(),
        name="job_cancel",
    ),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path(
        "settings/schedule/",
        views.ScheduledTasksView.as_view(),
        name="scheduled_tasks",
    ),
    path("profile/", views.ProfileView.as_view(), name="profile"),
    path(
        "language/",
        views.SetLanguageView.as_view(),
        name="set_language",
    ),
    path(
        "notifications/",
        views.NotificationsListView.as_view(),
        name="notifications",
    ),
    path(
        "notifications/<int:pk>/open/",
        views.NotificationOpenView.as_view(),
        name="notification_open",
    ),
    path(
        "notifications/read-all/",
        views.NotificationMarkAllReadView.as_view(),
        name="notifications_read_all",
    ),
    path(
        "notifications/poll/",
        views.NotificationPollView.as_view(),
        name="notifications_poll",
    ),
    path(
        "notifications/events/",
        views.notification_events,
        name="notifications_events",
    ),
    path(
        "health/",
        login_not_required(views.HealthView.as_view()),
        name="health",
    ),
    path("live/stats/", views.live_stats, name="live_stats"),
]
