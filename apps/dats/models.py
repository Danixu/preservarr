from django.db import models
from django.utils.translation import gettext_lazy as _


class DatFile(models.Model):
    """Locally cached ROM catalogue for one managed platform."""

    class Source(models.TextChoices):
        NO_INTRO = "no-intro", _("No-Intro")
        REDUMP = "redump", _("Redump")
        LIBRETRO = "libretro", _("Libretro")
        MAME = "mame", _("MAME")
        TOSEC = "tosec", _("TOSEC")
        MANUAL = "manual", _("Manual")

    platform = models.OneToOneField(
        "platforms.Platform",
        on_delete=models.CASCADE,
        related_name="dat_file",
    )
    name = models.CharField(max_length=255, blank=True)
    version = models.CharField(max_length=64, blank=True)
    source = models.CharField(
        max_length=20, choices=Source.choices, default=Source.LIBRETRO
    )
    source_url = models.URLField(max_length=1024, blank=True)
    local_path = models.CharField(max_length=1024, blank=True)
    etag = models.CharField(max_length=255, blank=True)
    last_modified = models.CharField(max_length=100, blank=True)
    checksum = models.CharField(max_length=64, blank=True)
    entry_count = models.PositiveIntegerField(default=0)
    clone_list_url = models.URLField(max_length=1024, blank=True)
    clone_list_etag = models.CharField(max_length=255, blank=True)
    clone_list_checksum = models.CharField(max_length=64, blank=True)
    clone_list_updated_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["platform__sort_order", "platform__name"]
        verbose_name = "DAT file"
        verbose_name_plural = "DAT files"

    def __str__(self) -> str:
        return f"{self.platform.name} · {self.name or self.get_source_display()}"


class DatGame(models.Model):
    """A game entry from a DAT file, including its verified ROM hashes."""

    dat = models.ForeignKey(
        DatFile, on_delete=models.CASCADE, related_name="entries"
    )
    name = models.CharField(max_length=255)
    rom_name = models.CharField(max_length=255, blank=True)
    size = models.BigIntegerField(null=True, blank=True)
    crc = models.CharField(max_length=8, blank=True, db_index=True)
    md5 = models.CharField(max_length=32, blank=True)
    sha1 = models.CharField(max_length=40, blank=True)
    region = models.CharField(max_length=100, blank=True)
    serial = models.CharField(max_length=100, blank=True)
    cloneof = models.CharField(max_length=255, blank=True)
    romof = models.CharField(max_length=255, blank=True)
    variant_group = models.CharField(max_length=255, blank=True, db_index=True)

    class Meta:
        ordering = ["name", "rom_name"]
        indexes = [
            models.Index(fields=["dat", "crc"]),
            models.Index(fields=["dat", "name"]),
        ]
        verbose_name = "DAT game"
        verbose_name_plural = "DAT games"

    def __str__(self) -> str:
        return self.name
