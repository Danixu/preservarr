from django.apps import AppConfig


class DatsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.dats"
    label = "dats"
    verbose_name = "DAT catalogues"

    def ready(self):
        from apps.dats import signals  # noqa: F401
