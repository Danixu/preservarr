from django.core.validators import MaxValueValidator
from django.db import models


class DownloadClient(models.Model):
    """A torrent or Usenet client used to fetch ROM releases."""

    class Protocol(models.TextChoices):
        TORRENT = "torrent", "Torrent"
        USENET = "usenet", "Usenet"

    class Implementation(models.TextChoices):
        QBITTORRENT = "qbittorrent", "qBittorrent"
        TRANSMISSION = "transmission", "Transmission"
        DELUGE = "deluge", "Deluge"
        NZBGET = "nzbget", "NZBGet"
        SABNZBD = "sabnzbd", "SABnzbd"
        OTHER = "other", "Other"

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


class DownloadItem(models.Model):
    """An item currently tracked in a download client queue."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        DOWNLOADING = "downloading", "Downloading"
        COMPLETED = "completed", "Completed"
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
    external_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    progress = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(100)]
    )
    size_bytes = models.BigIntegerField(default=0)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-added_at"]
        verbose_name = "download queue item"
        verbose_name_plural = "download queue items"

    def __str__(self) -> str:
        return self.title
