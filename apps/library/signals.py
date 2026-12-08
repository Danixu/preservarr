from django.db.models.signals import post_migrate
from django.dispatch import receiver


@receiver(post_migrate)
def sync_library_roots(sender, app_config, **kwargs):
    """Keep root folders aligned with the configured destination folder."""
    if app_config.name != "apps.library":
        return

    from apps.library.services import sync_platform_roots

    sync_platform_roots()
