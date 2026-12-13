from django.db import models
from django.utils.translation import gettext_lazy as _


class HistoryEvent(models.Model):
    """Audit trail of everything Preservarr does."""

    class EventType(models.TextChoices):
        GRABBED = "grabbed", _("Grabbed")
        IMPORTED = "imported", _("Imported")
        FAILED = "failed", _("Failed")
        DELETED = "deleted", _("Deleted")
        SCANNED = "scanned", _("Scanned")
        SETTINGS = "settings", _("Settings changed")
        LOGIN = "login", _("Sign in")
        OTHER = "other", _("Other")

    event_type = models.CharField(
        max_length=20, choices=EventType.choices, default=EventType.OTHER
    )
    user = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preservarr_history",
        help_text="User who triggered the event, when known.",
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
        indexes = [
            models.Index(fields=["event_type", "created_at"]),
            models.Index(fields=["user", "created_at"]),
            models.Index(fields=["-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_event_type_display()}: {self.message[:60]}"
