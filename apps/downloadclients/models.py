from django.core.validators import MaxValueValidator
from django.db import models
from django.urls import reverse


class DownloadClient(models.Model):
    """A qBittorrent instance used to fetch torrent releases."""

    class Protocol(models.TextChoices):
        TORRENT = "torrent", "Torrent"

    class Implementation(models.TextChoices):
        QBITTORRENT = "qbittorrent", "qBittorrent"

    name = models.CharField(max_length=120, unique=True)
    protocol = models.CharField(
        max_length=20, choices=Protocol.choices, default=Protocol.TORRENT
    )
    implementation = models.CharField(
        max_length=30,
        choices=Implementation.choices,
        default=Implementation.QBITTORRENT,
    )
    host = models.CharField(max_length=255, default="localhost")
    port = models.PositiveIntegerField(default=8080)
    use_ssl = models.BooleanField(default=False)
    username = models.CharField(max_length=150, blank=True)
    password = models.CharField(max_length=255, blank=True)
    category = models.CharField(max_length=100, blank=True)
    remote_path = models.CharField(
        max_length=1024,
        blank=True,
        help_text="Path inside qBittorrent, e.g. /downloads.",
    )
    local_path = models.CharField(
        max_length=1024,
        blank=True,
        help_text="Path visible to Preservarr, e.g. /data/downloads.",
    )
    enabled = models.BooleanField(default=True)
    priority = models.PositiveSmallIntegerField(
        default=1, help_text="Lower values are used first."
    )
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "name"]
        verbose_name = "download client"
        verbose_name_plural = "download clients"

    def __str__(self) -> str:
        return self.name

    @property
    def base_url(self) -> str:
        scheme = "https" if self.use_ssl else "http"
        return f"{scheme}://{self.host}:{self.port}"

    def get_absolute_url(self):
        return reverse("downloads:clients")


class DownloadItem(models.Model):
    """An item currently tracked in a download client queue."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        DOWNLOADING = "downloading", "Downloading"
        COMPLETED = "completed", "Completed"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"

    client = models.ForeignKey(
        DownloadClient, on_delete=models.CASCADE, related_name="items"
    )
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="downloads",
    )
    title = models.CharField(max_length=255)
    target_file = models.CharField(
        max_length=1024,
        blank=True,
        help_text="ROM file selected inside the torrent or package.",
    )
    external_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    progress = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(100)]
    )
    size_bytes = models.BigIntegerField(default=0)
    content_path = models.CharField(max_length=1024, blank=True)
    error = models.CharField(max_length=255, blank=True)
    prepared = models.BooleanField(
        default=True,
        help_text="Torrent file has been selected in qBittorrent.",
    )
    imported_at = models.DateTimeField(null=True, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-added_at"]
        verbose_name = "download queue item"
        verbose_name_plural = "download queue items"

    def __str__(self) -> str:
        return self.title
