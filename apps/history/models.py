from django.db import models


class HistoryEvent(models.Model):
    """Audit trail of everything Preservarr does."""

    class EventType(models.TextChoices):
        GRABBED = "grabbed", "Grabbed"
        IMPORTED = "imported", "Imported"
        FAILED = "failed", "Failed"
        DELETED = "deleted", "Deleted"
        SCANNED = "scanned", "Scanned"
        SETTINGS = "settings", "Settings changed"
        OTHER = "other", "Other"

    event_type = models.CharField(
        max_length=20, choices=EventType.choices, default=EventType.OTHER
    )
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="history",
    )
    source = models.CharField(max_length=100, blank=True)
    message = models.TextField()
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "history event"
        verbose_name_plural = "history"
        indexes = [models.Index(fields=["event_type", "created_at"])]

    def __str__(self) -> str:
        return f"{self.get_event_type_display()}: {self.message[:60]}"
