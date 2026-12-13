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
    path("metrics/", views.MetricsView.as_view(), name="metrics"),
    path(
        "metrics/snapshot/",
        views.MetricsSnapshotView.as_view(),
        name="metrics_snapshot",
    ),
    path(
        "metrics/prometheus/",
        login_not_required(views.PrometheusMetricsView.as_view()),
        name="prometheus_metrics",
    ),
    path("logs/", views.LogsView.as_view(), name="logs"),
    path("integrity/", views.IntegrityView.as_view(), name="integrity"),
    path(
        "integrity/run/",
        views.IntegrityRunView.as_view(),
        name="integrity_run",
    ),
    path(
        "integrity/issues/<int:pk>/action/",
        views.IntegrityIssueActionView.as_view(),
        name="integrity_issue_action",
    ),
    path(
        "health/status/",
        views.HealthStatusView.as_view(),
        name="health_status",
    ),
    path("health/run/", views.HealthRunView.as_view(), name="health_run"),
    path("backups/", views.BackupsView.as_view(), name="backups"),
    path(
        "backups/create/",
        views.BackupCreateView.as_view(),
        name="backup_create",
    ),
    path(
        "backups/<str:name>/download/",
        views.BackupDownloadView.as_view(),
        name="backup_download",
    ),
    path(
        "backups/<str:name>/delete/",
        views.BackupDeleteView.as_view(),
        name="backup_delete",
    ),
    path(
        "backups/restore/",
        views.BackupRestoreView.as_view(),
        name="backup_restore",
    ),
    path(
        "login/",
        login_not_required(views.PreservarrLoginView.as_view()),
        name="login",
    ),
    path(
        "login/2fa/",
        login_not_required(views.Login2FAView.as_view()),
        name="login_2fa",
    ),
    path(
        "logout/",
        login_not_required(auth_views.LogoutView.as_view()),
        name="logout",
    ),
    path(
        "password-reset/",
        login_not_required(
            auth_views.PasswordResetView.as_view(
                template_name="registration/password_reset_form.html",
                email_template_name="registration/password_reset_email.txt",
                subject_template_name="registration/password_reset_subject.txt",
                success_url="/password-reset/done/",
            )
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        login_not_required(
            auth_views.PasswordResetDoneView.as_view(
                template_name="registration/password_reset_done.html"
            )
        ),
        name="password_reset_done",
    ),
    path(
        "password-reset/<uidb64>/<token>/",
        login_not_required(
            auth_views.PasswordResetConfirmView.as_view(
                template_name="registration/password_reset_confirm.html",
                success_url="/password-reset/complete/",
            )
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        login_not_required(
            auth_views.PasswordResetCompleteView.as_view(
                template_name="registration/password_reset_complete.html"
            )
        ),
        name="password_reset_complete",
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
    path("users/", views.UserListView.as_view(), name="users"),
    path("users/add/", views.UserCreateView.as_view(), name="user_add"),
    path(
        "users/<int:pk>/edit/",
        views.UserUpdateView.as_view(),
        name="user_edit",
    ),
    path(
        "users/<int:pk>/delete/",
        views.UserDeleteView.as_view(),
        name="user_delete",
    ),
    path(
        "settings/api-keys/add/",
        views.ApiKeyCreateView.as_view(),
        name="api_key_create",
    ),
    path(
        "settings/api-keys/<int:pk>/delete/",
        views.ApiKeyDeleteView.as_view(),
        name="api_key_delete",
    ),
    path(
        "settings/webhooks/add/",
        views.WebhookCreateView.as_view(),
        name="webhook_add",
    ),
    path(
        "settings/webhooks/<int:pk>/edit/",
        views.WebhookUpdateView.as_view(),
        name="webhook_edit",
    ),
    path(
        "settings/webhooks/<int:pk>/delete/",
        views.WebhookDeleteView.as_view(),
        name="webhook_delete",
    ),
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
