from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from apps.core.utils import unique_slugify


class Game(models.Model):
    """A game tracked by Preservarr, independent from its ROM files."""

    class Status(models.TextChoices):
        DOWNLOADING = "downloading", _("Downloading")
        OWNED = "owned", _("Owned")
        MISSING = "missing", _("Missing")
        IGNORED = "ignored", _("Ignored")

    class Region(models.TextChoices):
        WORLD = "world", _("World")
        USA = "usa", _("USA")
        EUROPE = "europe", _("Europe")
        JAPAN = "japan", _("Japan")
        GERMANY = "germany", _("Germany")
        FRANCE = "france", _("France")
        SPAIN = "spain", _("Spain")
        ITALY = "italy", _("Italy")
        BRAZIL = "brazil", _("Brazil")
        KOREA = "korea", _("Korea")
        AUSTRALIA = "australia", _("Australia")
        OTHER = "other", _("Other")

    title = models.CharField(max_length=255)
    short_name = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        help_text=(
            "MAME machine/set short name for Arcade games. The expected "
            "archive is <short_name>.zip."
        ),
    )
    sort_title = models.CharField(max_length=255, blank=True, editable=False)
    match_variant_title = models.CharField(
        max_length=512, blank=True, editable=False
    )
    match_release_title = models.CharField(
        max_length=512, blank=True, editable=False
    )
    match_loose_title = models.CharField(
        max_length=512, blank=True, editable=False
    )
    slug = models.SlugField(max_length=255, blank=True)
    romm_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="RomM ROM id, used by the RomM synchronisation.",
    )
    igdb_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    screenscraper_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    mobygames_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    thegamesdb_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    launchbox_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    retroachievements_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    hasheous_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    steam_id = models.PositiveBigIntegerField(
        null=True, blank=True, db_index=True
    )
    flashpoint_id = models.CharField(
        max_length=100, blank=True, db_index=True
    )
    platform = models.ForeignKey(
        "platforms.Platform", on_delete=models.CASCADE, related_name="games"
    )
    region = models.CharField(
        max_length=20, choices=Region.choices, default=Region.WORLD
    )
    release_year = models.PositiveSmallIntegerField(null=True, blank=True)
    developer = models.CharField(max_length=150, blank=True)
    publisher = models.CharField(max_length=150, blank=True)
    genre = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    cover_path = models.CharField(
        max_length=500,
        blank=True,
        help_text="Local cover file, relative to the media directory.",
    )
    cover_remote_url = models.URLField(
        blank=True,
        help_text="External cover waiting to be downloaded into the library.",
    )
    variant_group = models.CharField(
        max_length=255,
        blank=True,
        db_index=True,
        help_text="DAT parent/clone group used for 1G1R selection.",
    )
    monitored = models.BooleanField(default=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.MISSING
    )
    set_incomplete = models.BooleanField(default=False, db_index=True)
    missing_parts = models.JSONField(default=list, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def cover_url(self) -> str:
        """Public URL of the locally stored cover, if there is one."""
        if not self.cover_path:
            return ""
        return f"{settings.MEDIA_URL.rstrip('/')}/{self.cover_path}"

    class Meta:
        ordering = ["sort_title", "title"]
        verbose_name = "game"
        verbose_name_plural = "games"
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["monitored"]),
            models.Index(fields=["status", "monitored"]),
            models.Index(fields=["platform", "sort_title", "title"]),
            models.Index(fields=["platform", "status", "monitored"]),
            models.Index(fields=["platform", "set_incomplete"]),
            models.Index(
                fields=["platform", "match_variant_title"],
                name="games_game_plat_variant_idx",
            ),
            models.Index(
                fields=["platform", "match_release_title"],
                name="games_game_plat_release_idx",
            ),
            models.Index(
                fields=["platform", "match_loose_title"],
                name="games_game_plat_loose_idx",
            ),
            models.Index(
                fields=["platform", "short_name"],
                name="games_game_plat_short_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["platform", "short_name"],
                condition=~models.Q(short_name=""),
                name="unique_game_short_name_per_platform",
            )
        ]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        # Keep a sortable title that ignores leading articles.
        from apps.games.titles import game_sort_title

        self.sort_title = game_sort_title(self.title)
        update_fields = kwargs.get("update_fields")
        recompute_match = not update_fields or bool(
            {
                "title",
                "variant_group",
                "platform",
                "platform_id",
            }
            & set(update_fields)
        )
        if recompute_match:
            from apps.games.catalogue import CatalogueRules, family_key
            from apps.games.titles import (
                normalize_loose_title,
                normalize_release_title,
            )

            rules = (
                CatalogueRules.for_platform(self.platform)
                if self.platform_id
                else CatalogueRules()
            )
            self.match_variant_title = family_key(
                self.title, self.variant_group or "", rules
            )
            self.match_release_title = normalize_release_title(self.title)
            self.match_loose_title = normalize_loose_title(self.title)
            if update_fields:
                kwargs["update_fields"] = set(update_fields) | {
                    "match_variant_title",
                    "match_release_title",
                    "match_loose_title",
                }
        if not self.slug:
            self.slug = unique_slugify(self, self.title, max_length=255)
        super().save(*args, **kwargs)
        update_fields = kwargs.get("update_fields")
        catalogue_fields = {
            "title",
            "short_name",
            "sort_title",
            "slug",
            "platform",
            "platform_id",
            "region",
            "variant_group",
            "monitored",
            "status",
        }
        if not update_fields or catalogue_fields.intersection(update_fields):
            from apps.games.cache import invalidate_catalogue_cache

            invalidate_catalogue_cache()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()
        return result

    def get_absolute_url(self):
        return reverse("games:detail", args=[self.pk])

    @property
    def display_status(self) -> str:
        """Status shown in the UI: monitored missing games are Monitored."""
        if self.status == self.Status.MISSING and self.monitored:
            return "monitored"
        return self.status

    @property
    def display_status_label(self) -> str:
        if self.display_status == "monitored":
            return _("Monitored")
        return self.get_status_display()

    @property
    def display_status_badge(self) -> str:
        return {
            "monitored": "info",
            "missing": "warning",
            "downloading": "info",
            "owned": "success",
            "imported": "success",
            "ignored": "muted",
        }.get(self.display_status, "muted")

    def _file_validation_counts(self) -> dict[str, int]:
        """Validation totals for the game's files.

        The platform table annotates these counts in the queryset.  Other
        callers fall back to a small query so the property always works.
        """
        keys = ("valid", "invalid", "unverified", "unsupported")
        counts = {
            key: getattr(self, f"{key}_file_count", None) for key in keys
        }
        if all(value is not None for value in counts.values()):
            return counts  # type: ignore[return-value]
        counts = dict.fromkeys(keys, 0)
        for validation in self.files.values_list("validation", flat=True):
            if validation in counts:
                counts[validation] += 1
        return counts  # type: ignore[return-value]

    @property
    def verification_status(self) -> str:
        """Aggregate validation state for the table badge."""
        counts = self._file_validation_counts()
        total = sum(counts.values())
        if not total:
            return ""
        if counts["invalid"]:
            return "invalid"
        if counts["valid"] == total:
            return "valid"
        if counts["valid"]:
            return "partial"
        if counts["unsupported"] == total:
            return "unsupported"
        return "unverified"

    @property
    def verification_label(self) -> str:
        return {
            "valid": _("Verified"),
            "invalid": _("Invalid"),
            "partial": _("Partial"),
            "unverified": _("Unverified"),
            "unsupported": _("Can't verify"),
        }.get(self.verification_status, "—")

    @property
    def verification_badge(self) -> str:
        return {
            "valid": "success",
            "invalid": "danger",
            "partial": "warning",
            "unverified": "muted",
            "unsupported": "warning",
        }.get(self.verification_status, "muted")

    @property
    def verification_detail(self) -> str:
        counts = self._file_validation_counts()
        total = sum(counts.values())
        if not total:
            return "No files in the library."
        parts = [f"{counts['valid']} valid"]
        for key, label in (
            ("invalid", "invalid"),
            ("unverified", "unverified"),
            ("unsupported", "can't verify"),
        ):
            if counts[key]:
                parts.append(f"{counts[key]} {label}")
        return ", ".join(parts)

    @property
    def primary_file(self):
        files = list(self.files.all())
        if not files:
            return None
        return next((f for f in files if f.is_primary), files[0])


class ExcludedGame(models.Model):
    """A game the user deleted so source syncs do not recreate it.

    The row stores the catalogue identity needed to recognise the same game
    on later DAT/RomM updates. Removing the row lets the next sync add the
    game back to the catalogue.
    """

    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.CASCADE,
        related_name="excluded_games",
    )
    title = models.CharField(max_length=255)
    variant_group = models.CharField(max_length=255, blank=True)
    short_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title"]
        verbose_name = "excluded game"
        verbose_name_plural = "excluded games"
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "platform",
                    "title",
                    "variant_group",
                    "short_name",
                ],
                name="unique_excluded_game_per_platform",
            )
        ]

    def __str__(self) -> str:
        return self.title


class GameRommLink(models.Model):
    """One RomM ROM version linked to a Preservarr catalogue game."""

    game = models.ForeignKey(
        Game, on_delete=models.CASCADE, related_name="romm_links"
    )
    romm_id = models.PositiveBigIntegerField(unique=True, db_index=True)
    title = models.CharField(max_length=255, blank=True)
    region = models.CharField(max_length=50, blank=True)
    provider_ids = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["romm_id"]
        verbose_name = "RomM link"
        verbose_name_plural = "RomM links"

    def __str__(self) -> str:
        return f"{self.title or self.game.title} (RomM {self.romm_id})"
