from django.db import models
from django.urls import reverse


class Indexer(models.Model):
    """A source Preservarr can search for ROM releases."""

    class Protocol(models.TextChoices):
        TORRENT = "torrent", "Torrent"
        USENET = "usenet", "Usenet"
        DIRECT = "direct", "Direct download"

    class Implementation(models.TextChoices):
        MYRIENT = "myrient", "Myrient"
        ARCHIVE_ORG = "archive_org", "Internet Archive"
        MINERVA = "minerva", "MiNERVA (torrents)"
        PROWLARR = "prowlarr", "Prowlarr indexer"
        TORZNAB = "torznab", "Torznab"
        NEWZNAB = "newznab", "Newznab"
        RSS = "rss", "RSS feed"
        HTML = "html", "HTML scraper"

    name = models.CharField(max_length=120, unique=True)
    protocol = models.CharField(
        max_length=20, choices=Protocol.choices, default=Protocol.TORRENT
    )
    implementation = models.CharField(
        max_length=20, choices=Implementation.choices, default=Implementation.TORZNAB
    )
    base_url = models.URLField(max_length=500, blank=True)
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

    def __str__(self) -> str:
        return self.name

    def get_absolute_url(self):
        return reverse("indexers:list")
