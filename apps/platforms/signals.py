from django.db.models.signals import post_migrate
from django.dispatch import receiver


@receiver(post_migrate)
def sync_platform_catalog(sender, app_config, **kwargs):
    """Keep the predefined RomM platform catalogue available after migrations."""
    if app_config.name != "apps.platforms":
        return

    from apps.platforms.catalog import sync_catalog

    sync_catalog()
