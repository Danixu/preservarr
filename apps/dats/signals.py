from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.dats.index import invalidate_dat_index
from apps.dats.models import DatFile, DatGame, DatMachine


@receiver(post_save, sender=DatGame)
@receiver(post_delete, sender=DatGame)
def _invalidate_dat_game_index(sender, instance, **kwargs):
    dat = getattr(instance, "dat", None)
    if dat is not None:
        invalidate_dat_index(dat.platform_id)


@receiver(post_save, sender=DatFile)
@receiver(post_delete, sender=DatFile)
def _invalidate_dat_file_index(sender, instance, **kwargs):
    invalidate_dat_index(instance.platform_id)


@receiver(post_save, sender=DatMachine)
@receiver(post_delete, sender=DatMachine)
def _invalidate_dat_machine_index(sender, instance, **kwargs):
    dat = getattr(instance, "dat", None)
    if dat is not None:
        invalidate_dat_index(dat.platform_id)
