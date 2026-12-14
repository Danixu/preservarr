from django.conf import settings
from django.utils.translation import get_language

from apps.core.i18n import available_languages


def preservarr(request):
    """Expose instance settings and version to every template."""
    from apps.core.models import AppSetting

    try:
        app_settings = AppSetting.get_solo()
    except Exception:  # database not migrated yet
        app_settings = None

    unread_count = 0
    recent_notifications = []
    latest_notification_id = 0
    active_jobs = []
    unmatched_files_count = 0
    queue_active_count = 0
    user = getattr(request, "user", None)
    user_role = "viewer"
    user_role_label = "Viewer"
    is_admin_role = False
    can_edit = False
    totp_enabled = False
    if user is not None and user.is_authenticated:
        from apps.core.roles import effective_role

        try:
            user_role = effective_role(user)
            is_admin_role = user_role == "admin"
            can_edit = user_role in {"admin", "editor"}
        except Exception:  # database not migrated yet
            pass
        try:
            profile = user.preservarr_profile
            user_role_label = profile.get_role_display()
            totp_enabled = bool(profile.totp_enabled)
        except Exception:  # profile not created yet
            user_role_label = user_role.replace("_", " ").title()
        try:
            notifications = user.notifications.all()
            unread = notifications.filter(read_at__isnull=True)
            unread_count = unread.count()
            recent_notifications = list(notifications[:6])
            latest = recent_notifications[0] if recent_notifications else None
            latest_notification_id = latest.pk if latest else 0
        except Exception:  # database not migrated yet
            pass
        try:
            from apps.core.tasks import active_job_groups, ensure_cover_worker

            active_jobs = list(active_job_groups())
            if active_jobs:
                # Resume queued or interrupted work after a server restart.
                ensure_cover_worker()
        except Exception:  # database not migrated yet
            pass
        try:
            from apps.library.models import GameFile

            unmatched_files_count = GameFile.objects.filter(
                game__isnull=True, ignored=False
            ).count()
        except Exception:  # database not migrated yet
            pass
        try:
            from apps.downloadclients.models import DownloadItem

            queue_active_count = DownloadItem.objects.exclude(
                status__in=[
                    DownloadItem.Status.COMPLETED,
                    DownloadItem.Status.SKIPPED,
                    DownloadItem.Status.FAILED,
                ]
            ).count()
        except Exception:  # database not migrated yet
            pass

    read_only_mode = bool(
        app_settings and getattr(app_settings, "read_only_mode", False)
    )
    if read_only_mode and not is_admin_role:
        can_edit = False

    return {
        "app_settings": app_settings,
        "unmatched_files_count": unmatched_files_count,
        "queue_active_count": queue_active_count,
        "preservarr_version": settings.PRESERVARR_VERSION,
        "static_version": getattr(settings, "STATIC_ASSET_VERSION", ""),
        "notifications_unread_count": unread_count,
        "recent_notifications": recent_notifications,
        "latest_notification_id": latest_notification_id,
        "active_jobs": active_jobs,
        "language_choices": available_languages(),
        "current_language": get_language() or "en",
        "user_role": user_role,
        "user_role_label": user_role_label,
        "is_admin_role": is_admin_role,
        "can_edit": can_edit,
        "totp_enabled": totp_enabled,
        "read_only_mode": read_only_mode,
    }
