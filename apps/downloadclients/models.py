from datetime import timedelta

from django.core.validators import MaxValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class DownloadClient(models.Model):
    """A qBittorrent instance used to fetch torrent releases."""

    class Protocol(models.TextChoices):
        TORRENT = "torrent", _("Torrent")

    class Implementation(models.TextChoices):
        QBITTORRENT = "qbittorrent", _("qBittorrent")
        TRANSMISSION = "transmission", _("Transmission")
        DELUGE = "deluge", _("Deluge")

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
    api_key = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "Optional qBittorrent API key (v5.2+). When set, it is used "
            "instead of the username and password."
        ),
    )
    category = models.CharField(max_length=100, blank=True)
    remote_path = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name="qBittorrent path",
        help_text=(
            "Download path as qBittorrent sees it, e.g. /downloads. "
            "Leave both path fields empty when both apps use the same path."
        ),
    )
    local_path = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name="Preservarr path",
        help_text=(
            "The same download path as Preservarr sees it, e.g. /data/downloads."
        ),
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
        QUEUED = "queued", _("Queued")
        DOWNLOADING = "downloading", _("Downloading")
        WAITING_IMPORT = "waiting_import", _("Waiting to import")
        IMPORTING = "importing", _("Importing")
        COMPLETED = "completed", _("Completed")
        SKIPPED = "skipped", _("Skipped")
        FAILED = "failed", _("Failed")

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
    release_url = models.CharField(
        max_length=2048,
        blank=True,
        help_text="Original torrent/magnet URL, used to retry additions.",
    )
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
    selective = models.BooleanField(
        default=False,
        help_text=(
            "Preservarr added the torrent and should disable every file "
            "except the target after metadata is available."
        ),
    )
    imported_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    RETRY_DELAYS = (60, 300, 900, 3600, 21600)
    MAX_RETRIES = len(RETRY_DELAYS)

    class Meta:
        ordering = ["-added_at"]
        verbose_name = "download queue item"
        verbose_name_plural = "download queue items"
        indexes = [
            models.Index(fields=["status", "-added_at"]),
            models.Index(fields=["game", "status"]),
            models.Index(fields=["-added_at"]),
        ]

    def __str__(self) -> str:
        return self.title

    def schedule_retry(self, now=None):
        """Schedule the next automatic retry with progressive backoff.

        Returns ``None`` once the automatic retry limit has been reached.
        """
        if self.retry_count >= self.MAX_RETRIES:
            self.next_retry_at = None
            return None
        now = now or timezone.now()
        self.retry_count += 1
        delay = self.RETRY_DELAYS[
            min(self.retry_count - 1, len(self.RETRY_DELAYS) - 1)
        ]
        self.next_retry_at = now + timedelta(seconds=delay)
        return self.next_retry_at

    def record_failure(self, error, *, retryable=True, now=None):
        """Mark the item failed and schedule a retry only when appropriate.

        Permanent failures and exhausted retries keep ``next_retry_at`` empty
        so the sync loop leaves them failed until the user retries manually.
        """
        self.status = self.Status.FAILED
        self.error = str(error)[:255]
        if retryable:
            self.schedule_retry(now)
        else:
            self.next_retry_at = None
        return self.next_retry_at

    def reset_retry(self) -> None:
        self.retry_count = 0
        self.next_retry_at = None
