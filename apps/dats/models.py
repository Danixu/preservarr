from django.db import models
from django.utils.translation import gettext_lazy as _


class DatFile(models.Model):
    """One locally cached ROM catalogue for a managed platform."""

    class Source(models.TextChoices):
        NO_INTRO = "no-intro", _("No-Intro")
        REDUMP = "redump", _("Redump")
        LIBRETRO = "libretro", _("Libretro")
        MAME = "mame", _("MAME")
        TOSEC = "tosec", _("TOSEC")
        PUREDOS = "puredos", _("PureDOS")
        TDC = "tdc", _("Total DOS Collection (TDC)")
        MANUAL = "manual", _("Manual")

    class Role(models.TextChoices):
        PRIMARY = "primary", _("Primary")
        DIGITAL = "digital", _("Digital")
        UPDATES = "updates", _("Title updates")
        DLC = "dlc", _("DLC")
        MUSIC = "music", _("Music")
        VIDEO = "video", _("Video")
        EXTRAS = "extras", _("Extras")

    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.CASCADE,
        related_name="dat_files",
    )
    role = models.CharField(
        max_length=20, choices=Role.choices, default=Role.PRIMARY
    )
    label = models.CharField(max_length=120, blank=True)
    is_primary = models.BooleanField(default=False)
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
    filter_signature = models.CharField(max_length=120, blank=True)
    entry_count = models.PositiveIntegerField(default=0)
    clone_list_url = models.URLField(max_length=1024, blank=True)
    clone_list_etag = models.CharField(max_length=255, blank=True)
    clone_list_checksum = models.CharField(max_length=64, blank=True)
    clone_list_updated_at = models.DateTimeField(null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["platform__sort_order", "platform__name", "role"]
        verbose_name = "DAT file"
        verbose_name_plural = "DAT files"
        constraints = [
            models.UniqueConstraint(
                fields=["platform"],
                condition=models.Q(is_primary=True),
                name="unique_primary_dat_per_platform",
            )
        ]

    def __str__(self) -> str:
        return (
            f"{self.platform.name} · "
            f"{self.name or self.get_source_display()}"
        )

    @property
    def display_label(self) -> str:
        return self.label or self.get_role_display()

    def save(self, *args, **kwargs):
        if self.is_primary and self.platform_id:
            DatFile.objects.filter(
                platform_id=self.platform_id, is_primary=True
            ).exclude(pk=self.pk).update(is_primary=False)
        super().save(*args, **kwargs)


class DatMachine(models.Model):
    """Machine-level metadata from a MAME ListXML/DAT."""

    dat = models.ForeignKey(
        DatFile, on_delete=models.CASCADE, related_name="machines"
    )
    name = models.CharField(max_length=255)
    description = models.CharField(max_length=255, blank=True)
    year = models.CharField(max_length=32, blank=True)
    manufacturer = models.CharField(max_length=255, blank=True)
    cloneof = models.CharField(max_length=255, blank=True)
    romof = models.CharField(max_length=255, blank=True)
    sampleof = models.CharField(max_length=255, blank=True)
    is_bios = models.BooleanField(default=False)
    is_device = models.BooleanField(default=False)
    runnable = models.BooleanField(default=True)
    device_refs = models.JSONField(default=list, blank=True)
    samples = models.JSONField(default=list, blank=True)
    sourcefile = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["dat", "name"],
                name="unique_dat_machine_per_dat",
            )
        ]
        indexes = [
            models.Index(fields=["dat", "is_bios", "is_device"]),
            models.Index(fields=["dat", "cloneof"]),
        ]
        verbose_name = "DAT machine"
        verbose_name_plural = "DAT machines"

    def __str__(self) -> str:
        return self.name


class DatGame(models.Model):
    """A game entry from a DAT file, including its verified ROM hashes."""

    dat = models.ForeignKey(
        DatFile, on_delete=models.CASCADE, related_name="entries"
    )
    machine = models.ForeignKey(
        DatMachine,
        on_delete=models.CASCADE,
        related_name="files",
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=255)
    rom_name = models.CharField(max_length=255, blank=True)
    description = models.CharField(max_length=255, blank=True)
    size = models.BigIntegerField(null=True, blank=True)
    crc = models.CharField(max_length=8, blank=True, db_index=True)
    md5 = models.CharField(max_length=32, blank=True)
    sha1 = models.CharField(max_length=40, blank=True)
    region = models.CharField(max_length=100, blank=True)
    rom_region = models.CharField(max_length=100, blank=True)
    serial = models.CharField(max_length=100, blank=True)
    cloneof = models.CharField(max_length=255, blank=True)
    romof = models.CharField(max_length=255, blank=True)
    variant_group = models.CharField(max_length=255, blank=True, db_index=True)
    merge = models.CharField(max_length=255, blank=True)
    optional = models.BooleanField(default=False)
    status = models.CharField(max_length=20, blank=True)
    is_disk = models.BooleanField(default=False)
    selected = models.BooleanField(
        default=True,
        db_index=True,
        help_text=(
            "Whether the entry survived the platform catalogue filters "
            "(1G1R and version grouping)."
        ),
    )

    class Meta:
        ordering = ["name", "rom_name"]
        indexes = [
            models.Index(fields=["dat", "crc"]),
            models.Index(fields=["dat", "name"]),
            models.Index(fields=["dat", "rom_name"]),
            models.Index(fields=["dat", "is_disk"]),
            models.Index(fields=["dat", "variant_group"]),
            models.Index(fields=["dat", "cloneof"]),
        ]
        verbose_name = "DAT game"
        verbose_name_plural = "DAT games"

    def __str__(self) -> str:
        return self.name
