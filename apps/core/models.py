import secrets
from pathlib import Path

from django.conf import settings
from django.db import models

from apps.games.regions import default_region_priority


def default_library_path() -> str:
    """Default destination for ROMs, inside the configured data directory."""
    return str(Path(settings.DATA_DIR) / "library")


class AppSetting(models.Model):
    """Singleton row holding instance-wide preferences."""

    class Theme(models.TextChoices):
        DARK = "dark", "Dark"
        LIGHT = "light", "Light"

    class LogLevel(models.TextChoices):
        DEBUG = "debug", "Debug"
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        ERROR = "error", "Error"

    instance_name = models.CharField(max_length=100, default="Preservarr")
    url_base = models.CharField(
        max_length=255,
        blank=True,
        help_text="External URL, used for links in notifications.",
    )
    library_path = models.CharField(
        max_length=1024,
        default=default_library_path,
        verbose_name="Destination folder",
        help_text=(
            "Destination folder for ROMs. Each managed platform gets a "
            "subfolder named after its RomM folder."
        ),
    )
    language = models.CharField(
        max_length=10,
        default="en",
        choices=[("en", "English"), ("es", "Español")],
    )
    theme = models.CharField(
        max_length=10, choices=Theme.choices, default=Theme.DARK
    )
    log_level = models.CharField(
        max_length=10, choices=LogLevel.choices, default=LogLevel.INFO
    )
    rename_files = models.BooleanField(
        default=True,
        help_text="Rename ROMs on import using the configured naming scheme.",
    )
    unmonitor_deleted = models.BooleanField(
        default=True,
        help_text="Unmonitor games whose files are deleted from the library.",
    )
    delete_empty_folders = models.BooleanField(
        default=True,
        help_text="Remove empty platform folders after a library scan.",
    )
    one_game_one_rom_regions = models.JSONField(
        default=default_region_priority,
        blank=True,
        verbose_name="1G1R region priority",
        help_text=(
            "Ordered regions used to keep one release per game. "
            "The first region wins."
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "application setting"
        verbose_name_plural = "application settings"

    def __str__(self) -> str:
        return self.instance_name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls) -> "AppSetting":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ApiKey(models.Model):
    """API key used by external tools to talk to the Preservarr API."""

    name = models.CharField(max_length=100, unique=True)
    key = models.CharField(max_length=64, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preservarr_api_keys",
        help_text="Optional User used to audit API requests.",
    )
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "API key"
        verbose_name_plural = "API keys"

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = secrets.token_hex(24)
        super().save(*args, **kwargs)

    @property
    def masked_key(self) -> str:
        if not self.key:
            return ""
        return f"{self.key[:6]}…{self.key[-4:]}"
