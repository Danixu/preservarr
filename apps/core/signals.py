from django.contrib.auth import get_user_model
from django.db.models.signals import post_migrate, post_save
from django.dispatch import receiver


@receiver(post_save, sender="core.Notification")
def queue_external_notification(sender, instance, created, **kwargs):
    if not created:
        return
    from apps.core.webhooks import queue_notification_deliveries

    queue_notification_deliveries(instance)


@receiver(post_migrate)
def ensure_default_admin(sender, app_config, **kwargs):
    """Create the bootstrap administrator after migrations.

    The account is configurable through ``PRESERVARR_ADMIN_*`` environment
    variables.  It is intentionally recreated on every fresh database so a
    container always has a way to sign in.
    """
    if app_config.name != "apps.core":
        return

    from django.conf import settings

    username = settings.PRESERVARR_ADMIN_USERNAME
    if not username:
        return

    User = get_user_model()
    if User.objects.filter(username=username).exists():
        return

    User.objects.create_superuser(
        username=username,
        email=settings.PRESERVARR_ADMIN_EMAIL,
        password=settings.PRESERVARR_ADMIN_PASSWORD,
    )
