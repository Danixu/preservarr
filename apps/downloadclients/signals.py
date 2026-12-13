from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.downloadclients.models import DownloadItem


@receiver(post_save, sender=DownloadItem)
def wake_download_sync_on_new_item(sender, instance, created, **kwargs):
    if not created:
        return
    from apps.downloadclients.wakeup import wake_download_sync

    wake_download_sync()
