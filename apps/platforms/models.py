from django.db import models
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from apps.core.utils import unique_slugify
from apps.platforms.formats import (
    DEFAULT_DISC_IMPORT_FORMAT,
    DEFAULT_IMPORT_FORMAT,
    DISC_EXTENSIONS,
    DISC_IMPORT_FORMAT_CHOICES,
    IMPORT_FORMAT_CHOICES,
    import_extension,
    normalize_extensions,
    supported_extensions,
)

MAME_SET_LAYOUT_CHOICES = (
    ("non-merged", "Non-merged (self-contained)"),
    ("split", "Split"),
    ("merged", "Merged (parent and clones combined)"),
)

MAME_DAT_SOURCE_CHOICES = (
    ("progetto-snaps", "progetto-SNAPS"),
    ("url", "Custom URL"),
    ("manual", "Manual upload"),
)

DOS_DAT_SOURCE_CHOICES = (
    ("tdc", _("Total DOS Collection (TDC)")),
    ("puredos", _("PureDOS")),
    ("libretro", _("Libretro")),
)
DOS_DAT_SOURCE_DEFAULT = "tdc"


class PlatformQuerySet(models.QuerySet):
    """Common platform filters shared by views and background tasks."""

    def managed(self):
        return self.filter(managed=True)

    def ordered(self):
        """Keep the catalogue order that groups platforms by manufacturer."""
        return self.order_by("sort_order", "name")


class Platform(models.Model):
    """A console, computer or handheld supported by the library."""

    objects = PlatformQuerySet.as_manager()

    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=160, unique=True, blank=True)
    manufacturer = models.CharField(max_length=100, blank=True)
    generation = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Console generation, e.g. 4 for 16-bit."
    )
    release_year = models.PositiveSmallIntegerField(null=True, blank=True)
    extensions = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "Comma separated ROM extensions, e.g. .sfc,.smc. "
            "ZIP and 7z are accepted automatically; CHD and ZSO are added "
            "for disc-based platforms."
        ),
    )
    import_format = models.CharField(
        max_length=10,
        choices=IMPORT_FORMAT_CHOICES,
        default=DEFAULT_IMPORT_FORMAT,
        verbose_name="Import format",
        help_text="Compression format used when importing files into the library.",
    )
    compression_level = models.PositiveSmallIntegerField(
        default=6,
        verbose_name="Compression level",
        help_text="Compression level from 0 (fastest) to 9 (smallest).",
    )
    disc_compression_level = models.PositiveSmallIntegerField(
        default=6,
        verbose_name="Disc compression level",
        help_text=(
            "Compression level for disc images stored as ZIP, 7z, CSO or "
            "ZSO."
        ),
    )
    disc_import_format = models.CharField(
        max_length=10,
        choices=DISC_IMPORT_FORMAT_CHOICES,
        default=DEFAULT_DISC_IMPORT_FORMAT,
        blank=True,
        verbose_name="Disc image format",
        help_text=(
            "Format used for optical disc images. Leave empty to use the "
            "ROM format."
        ),
    )
    chd_codecs = models.JSONField(
        default=list,
        blank=True,
        verbose_name="CHD compression",
        help_text=(
            "Ordered chdman codecs (up to four). Empty uses chdman's "
            "automatic choice."
        ),
    )
    folder_name = models.CharField(
        max_length=120,
        blank=True,
        help_text="Folder name used inside root folders when importing.",
    )
    bios_required = models.BooleanField(default=False)
    monitored = models.BooleanField(default=True)
    search_missing = models.BooleanField(
        default=False,
        help_text=(
            "Treat unowned games as search targets for indexers."
        ),
    )
    managed = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Managed platforms appear in Games and can be used by the library.",
    )
    group_variants = models.BooleanField(
        default=True,
        verbose_name="Group regional variants (1G1R)",
        help_text=(
            "Merge regional releases of the same game using the region "
            "priority. Disable it to keep every regional variant as a "
            "separate game."
        ),
    )
    group_game_versions = models.BooleanField(
        default=True,
        verbose_name="Group game versions",
        help_text=(
            "Keep a single catalogue entry per game, labelled with the clean "
            "title, and pick the best build: a final release over a revision, "
            "the highest revision (Rev 3 over Rev 1), the highest prototype "
            "(Proto 3 over Proto 1) and a clean dump over hacks or "
            "translations. Disable it to keep every DAT release, including "
            "hacks and translations, as its own game."
        ),
    )
    use_global_one_game_one_rom = models.BooleanField(
        default=True,
        verbose_name="Use global 1G1R regions",
        help_text="Use the region priority configured in Settings.",
    )
    one_game_one_rom_regions = models.JSONField(
        default=list,
        blank=True,
        verbose_name="1G1R region priority",
        help_text="Ordered regions used when this platform overrides the global order.",
    )
    icon = models.CharField(
        max_length=255,
        blank=True,
        help_text="Static artwork shipped with the predefined RomM catalogue.",
    )
    sort_order = models.PositiveIntegerField(default=100)
    import_priority = models.PositiveSmallIntegerField(
        default=100,
        help_text=(
            "Lower values win when an imported file matches more than one "
            "platform."
        ),
    )
    description = models.TextField(blank=True)
    mame_version = models.CharField(
        max_length=32,
        blank=True,
        help_text="MAME version pinned for this platform. It is only changed explicitly.",
    )
    set_layout = models.CharField(
        max_length=20,
        choices=MAME_SET_LAYOUT_CHOICES,
        default="non-merged",
        help_text=(
            "Expected MAME ZIP layout: non-merged is self-contained, split "
            "uses dependency archives, merged combines clones in the parent "
            "archive."
        ),
    )
    mame_dat_source = models.CharField(
        max_length=20,
        choices=MAME_DAT_SOURCE_CHOICES,
        default="progetto-snaps",
        help_text="Where the MAME DAT is obtained from.",
    )
    mame_dat_url = models.URLField(
        max_length=1024,
        blank=True,
        help_text="Custom ListXML/DAT URL when using the custom URL source.",
    )
    mame_chd_deep_verify = models.BooleanField(
        default=False,
        help_text=(
            "Run the slower full chdman verify pass on MAME CHD images instead "
            "of only checking their header SHA1/MD5."
        ),
    )
    dos_dat_source = models.CharField(
        max_length=20,
        choices=DOS_DAT_SOURCE_CHOICES,
        default=DOS_DAT_SOURCE_DEFAULT,
        help_text="Where the DOS DAT is obtained from.",
    )
    dos_tdc_filter_noise = models.BooleanField(
        default=True,
        help_text=(
            "Exclude TDC entries tagged as non-games such as cracks, "
            "manuals, documentation, applications, utilities and guides."
        ),
    )
    dat_selection_signature = models.CharField(
        max_length=64, blank=True, default=""
    )
    auto_detect_incomplete_sets = models.BooleanField(
        default=True,
        help_text=(
            "Automatically mark owned games whose Arcade set or multi-part "
            "release is missing files after syncs, imports and scans."
        ),
    )
    auto_complete_missing_zip_files = models.BooleanField(
        default=False,
        help_text=(
            "Automatically complete missing files from another owned game "
            "in the same clone family when possible."
        ),
    )
    show_romset_badge = models.BooleanField(
        default=True,
        help_text=(
            "Show the MAME set layout/version badge on platform listings and "
            "details."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "platform"
        verbose_name_plural = "platforms"
        indexes = [
            models.Index(fields=["managed", "sort_order", "name"]),
            models.Index(fields=["sort_order", "name"]),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slugify(self, self.name)
        if not self.folder_name:
            # Predefined platforms use the RomM folder name, which is the slug.
            self.folder_name = self.slug or slugify(self.name)
        super().save(*args, **kwargs)
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()
        return result

    def get_absolute_url(self):
        return reverse("platforms:detail", args=[self.pk])

    @property
    def dat_file(self):
        """Primary DAT kept for compatibility with single-DAT callers."""
        return (
            self.dat_files.filter(is_primary=True).first()
            or self.dat_files.order_by("pk").first()
        )

    @property
    def native_extension_list(self) -> list[str]:
        """Extensions explicitly configured for this platform."""
        return normalize_extensions(self.extensions)

    @property
    def extension_list(self) -> list[str]:
        """Every extension the scanner accepts, including compressed formats."""
        return supported_extensions(self.extensions)

    @property
    def supports_disc_images(self) -> bool:
        return bool(set(self.native_extension_list) & DISC_EXTENSIONS)

    def import_format_for(self, disc_image: bool = False) -> str:
        """Import format to use for a regular ROM or a disc image."""
        if disc_image and self.disc_import_format:
            return self.disc_import_format
        return self.import_format

    def import_suffix_for(self, disc_image: bool = False) -> str:
        return import_extension(self.import_format_for(disc_image))

    @property
    def import_suffix(self) -> str:
        return import_extension(self.import_format)
