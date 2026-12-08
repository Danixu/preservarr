from django.conf import settings


def preservarr(request):
    """Expose instance settings and version to every template."""
    from apps.core.models import AppSetting

    try:
        app_settings = AppSetting.get_solo()
    except Exception:  # database not migrated yet
        app_settings = None

    return {
        "app_settings": app_settings,
        "preservarr_version": settings.PRESERVARR_VERSION,
    }
