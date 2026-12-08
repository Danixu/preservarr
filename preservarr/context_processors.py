from django.conf import settings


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
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        try:
            notifications = user.notifications.all()
            unread = notifications.filter(read_at__isnull=True)
            unread_count = unread.count()
            recent_notifications = list(notifications[:6])
            latest = recent_notifications[0] if recent_notifications else None
            latest_notification_id = latest.pk if latest else 0
        except Exception:  # database not migrated yet
            pass

    return {
        "app_settings": app_settings,
        "preservarr_version": settings.PRESERVARR_VERSION,
        "notifications_unread_count": unread_count,
        "recent_notifications": recent_notifications,
        "latest_notification_id": latest_notification_id,
    }
