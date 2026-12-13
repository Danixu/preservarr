from django.apps import AppConfig


class DownloadClientsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.downloadclients"
    label = "downloadclients"
    verbose_name = "Download clients"

    def ready(self):
        from apps.downloadclients import signals  # noqa: F401
