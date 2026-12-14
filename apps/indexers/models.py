from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class Indexer(models.Model):
    """A source Preservarr can search for ROM releases."""

    class Protocol(models.TextChoices):
        TORRENT = "torrent", _("Torrent")
        DIRECT = "direct", _("Direct download")

    class Implementation(models.TextChoices):
        ARCHIVE_ORG = "archive_org", _("Internet Archive")
        MINERVA = "minerva", _("MiNERVA (torrents)")
        PROWLARR = "prowlarr", _("Prowlarr indexer")
        TORZNAB = "torznab", _("Torznab")
        RSS = "rss", _("RSS feed")
        HTML = "html", _("Generic HTML scraper")

    name = models.CharField(max_length=120, unique=True)
    protocol = models.CharField(
        max_length=20, choices=Protocol.choices, default=Protocol.TORRENT
    )
    implementation = models.CharField(
        max_length=20, choices=Implementation.choices, default=Implementation.TORZNAB
    )
    base_url = models.CharField(max_length=500, blank=True)
    api_key = models.CharField(max_length=255, blank=True)
    prowlarr_indexer_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Remote indexer ID when imported from Prowlarr.",
    )
    categories = models.JSONField(
        default=list,
        blank=True,
        help_text='JSON list of category IDs, e.g. [1000, 4050].',
    )
    html_search_url = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name="HTML search URL",
        help_text=(
            "Search URL template with a {query} placeholder, for example "
            "https://example.com/search?q={query}."
        ),
    )
    html_result_selector = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="HTML result selector",
        help_text="CSS selector for each result row.",
    )
    html_title_selector = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="HTML title selector",
        help_text="Selector for the release title inside a result row.",
    )
    html_link_selector = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="HTML link selector",
        help_text="Selector for the download link or magnet inside a result row.",
    )
    html_size_selector = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="HTML size selector",
        help_text="Optional selector for a human-readable file size.",
    )
    html_filename_selector = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="HTML filename selector",
        help_text="Optional selector for the file name; defaults to the link.",
    )
    enabled = models.BooleanField(default=True)
    priority = models.PositiveSmallIntegerField(
        default=25, help_text="Lower values are searched first."
    )
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "name"]
        verbose_name = "indexer"
        verbose_name_plural = "indexers"
        indexes = [models.Index(fields=["enabled", "priority", "name"])]

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self):
        return reverse("indexers:list")
