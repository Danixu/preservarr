from django.apps import AppConfig


class PlatformsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.platforms"
    verbose_name = "Platforms"

    def ready(self):
        from apps.platforms import signals  # noqa: F401
