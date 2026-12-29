import secrets
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.games.regions import default_region_priority


def default_library_path() -> str:
    """Default destination for ROMs, inside the configured data directory."""
    return str(Path(settings.DATA_DIR) / "library")


def default_api_key_scopes() -> list[str]:
    """Least-privilege default for newly created API keys."""
    return ["read"]


class AppSetting(models.Model):
    """Singleton row holding instance-wide preferences."""

    class Theme(models.TextChoices):
        DARK = "dark", _("Dark")
        LIGHT = "light", _("Light")

    class LogLevel(models.TextChoices):
        DEBUG = "debug", _("Debug")
        INFO = "info", _("Info")
        WARNING = "warning", _("Warning")
        ERROR = "error", _("Error")

    instance_name = models.CharField(
        max_length=100,
        default="Preservarr",
        verbose_name=_("Instance name"),
    )
    url_base = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Base URL"),
        help_text=_("External URL, used for links in notifications."),
    )
    library_path = models.CharField(
        max_length=1024,
        default=default_library_path,
        verbose_name=_("Destination folder"),
        help_text=_(
            "Destination folder for ROMs. Each managed platform gets a "
            "subfolder named after its RomM folder."
        ),
    )
    language = models.CharField(
        max_length=10,
        default="en",
        verbose_name=_("Language"),
        choices=[("en", _("English")), ("es", _("Español"))],
    )
    theme = models.CharField(
        max_length=10,
        choices=Theme.choices,
        default=Theme.DARK,
        verbose_name=_("Theme"),
    )
    log_level = models.CharField(
        max_length=10,
        choices=LogLevel.choices,
        default=LogLevel.INFO,
        verbose_name=_("Log level"),
    )
    class ImportNaming(models.TextChoices):
        DAT = "dat", _("DAT file name")
        TITLE = "title", _("Game title")
        ORIGINAL = "original", _("Original file name")

    class WatchMode(models.TextChoices):
        COPY = "copy", _("Copy")
        MOVE = "move", _("Move")

    rename_files = models.BooleanField(
        default=True,
        verbose_name=_("Rename files"),
        help_text=_("Rename ROMs on import using the configured naming scheme."),
    )
    import_naming = models.CharField(
        max_length=20,
        choices=ImportNaming.choices,
        default=ImportNaming.DAT,
        verbose_name=_("Renaming rule"),
        help_text=(
            "How imported files are named. A custom pattern overrides this."
        ),
    )
    import_name_pattern = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Custom name pattern"),
        help_text=(
            "Optional pattern with {title}, {platform}, {region}, {dat} and "
            "{original} placeholders. The extension is added automatically."
        ),
    )
    recompress_zip_on_add = models.BooleanField(
        default=False,
        verbose_name=_("Recompress ZIP archives on add"),
        help_text=_(
            "When adding a file to an existing ZIP, rebuild and recompress "
            "every member instead of appending the new member to a copy of "
            "the archive."
        ),
    )
    watch_folder_enabled = models.BooleanField(
        default=False,
        verbose_name=_("Watch folder"),
        help_text=(
            "Import new files from the watch folder automatically."
        ),
    )
    watch_folder_path = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name=_("Watch folder path"),
    )
    watch_folder_mode = models.CharField(
        max_length=10,
        choices=WatchMode.choices,
        default=WatchMode.COPY,
        verbose_name=_("Watch folder mode"),
    )
    watch_folder_processed = models.CharField(
        max_length=120,
        default="_processed",
        verbose_name=_("Processed subfolder"),
        help_text=(
            "Imported source files are moved here when copying from the "
            "watch folder."
        ),
    )
    password_min_length = models.PositiveSmallIntegerField(
        default=8,
        verbose_name=_("Minimum password length"),
    )
    password_require_upper = models.BooleanField(
        default=False,
        verbose_name=_("Require uppercase letter"),
    )
    password_require_lower = models.BooleanField(
        default=False,
        verbose_name=_("Require lowercase letter"),
    )
    password_require_digit = models.BooleanField(
        default=False,
        verbose_name=_("Require digit"),
    )
    password_require_symbol = models.BooleanField(
        default=False,
        verbose_name=_("Require symbol"),
    )
    require_2fa_admins = models.BooleanField(
        default=False,
        verbose_name=_("Require 2FA or a passkey for administrators"),
        help_text=_(
            "When enabled, administrators must configure TOTP or a passkey "
            "before using the rest of the application."
        ),
    )
    unmonitor_deleted = models.BooleanField(
        default=True,
        verbose_name=_("Unmonitor deleted games"),
        help_text=_("Unmonitor games whose files are deleted from the library."),
    )
    delete_empty_folders = models.BooleanField(
        default=True,
        verbose_name=_("Delete empty folders"),
        help_text=_("Remove empty platform folders after a library scan."),
    )
    metadata_provider = models.CharField(
        max_length=20,
        default="screenscraper",
        choices=[
            ("screenscraper", _("ScreenScraper")),
            ("igdb", _("IGDB")),
            ("thegamesdb", _("TheGamesDB")),
            ("mobygames", _("MobyGames")),
            ("romm", _("RomM")),
            ("demo", _("Demo metadata (development)")),
        ],
        verbose_name=_("Metadata provider"),
    )
    metadata_language = models.CharField(
        max_length=8,
        default="en",
        choices=[
            ("en", _("English")),
            ("es", _("Spanish")),
            ("fr", _("French")),
            ("de", _("German")),
            ("it", _("Italian")),
            ("pt", _("Portuguese")),
            ("ja", _("Japanese")),
            ("ru", _("Russian")),
            ("nl", _("Dutch")),
            ("pl", _("Polish")),
            ("zh", _("Chinese")),
            ("ko", _("Korean")),
            ("tr", _("Turkish")),
            ("sv", _("Swedish")),
            ("da", _("Danish")),
            ("fi", _("Finnish")),
            ("no", _("Norwegian")),
        ],
        verbose_name=_("Metadata language"),
    )
    screenscraper_devid = models.CharField(
        max_length=120, blank=True, verbose_name=_("ScreenScraper dev ID")
    )
    screenscraper_devpassword = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("ScreenScraper dev password"),
    )
    screenscraper_softname = models.CharField(
        max_length=120,
        blank=True,
        default="preservarr",
        verbose_name=_("ScreenScraper software name"),
    )
    screenscraper_username = models.CharField(
        max_length=120, blank=True, verbose_name=_("ScreenScraper username")
    )
    screenscraper_password = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("ScreenScraper password"),
    )
    igdb_client_id = models.CharField(
        max_length=120,
        blank=True,
        verbose_name=_("IGDB client ID"),
        help_text=_("Client ID of a Twitch application with IGDB access."),
    )
    igdb_client_secret = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("IGDB client secret"),
        help_text=_("Client secret of the same Twitch application."),
    )
    thegamesdb_api_key = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("TheGamesDB API key"),
        help_text=_("API key from your TheGamesDB account."),
    )
    mobygames_api_key = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("MobyGames API key"),
        help_text=_("API key from your MobyGames account."),
    )
    romm_url = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("RomM URL"),
        help_text=_("Base URL of your RomM instance, e.g. http://romm:8080."),
    )
    romm_api_key = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("RomM API key"),
        help_text=_("API token with read access to platforms and ROMs."),
    )
    romm_ignore_ssl = models.BooleanField(
        default=False,
        verbose_name=_("Ignore RomM SSL certificate"),
        help_text=_(
            "Allow self-signed or otherwise untrusted HTTPS certificates. "
            "Only use this for a RomM server you control."
        ),
    )
    romm_library_path = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name=_("RomM library path"),
        help_text=_(
            "Path to RomM's library as seen by Preservarr. Used to resolve "
            "ROM files during the RomM sync; leave empty when the relative "
            "paths already match Preservarr's library."
        ),
    )
    one_game_one_rom_enabled = models.BooleanField(
        default=True,
        verbose_name=_("Enforce 1G1R (hard filter)"),
        help_text=_(
            "Store only one release per game variant group. Disable it to "
            "keep every regional variant in the database."
        ),
    )
    one_game_one_rom_regions = models.JSONField(
        default=default_region_priority,
        blank=True,
        verbose_name=_("1G1R region priority"),
        help_text=_(
            "Ordered regions used to keep one release per game. "
            "The first region wins."
        ),
    )
    read_only_mode = models.BooleanField(
        default=False,
        verbose_name=_("Read-only mode"),
        help_text=_(
            "Block changes from editors and viewers. Administrators can "
            "still modify the instance. Useful during maintenance."
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "application setting"
        verbose_name_plural = "application settings"

    def __str__(self) -> str:
        return self.instance_name

    @classmethod
    def get_solo(cls) -> "AppSetting":
        from apps.core.app_setting_cache import (
            get_cached_app_setting,
            set_cached_app_setting,
        )

        cached = get_cached_app_setting()
        if cached is not None:
            return cached
        obj, _created = cls.objects.get_or_create(pk=1)
        set_cached_app_setting(obj)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        from apps.core.app_setting_cache import invalidate_app_setting_cache
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_app_setting_cache()
        invalidate_catalogue_cache()

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        from apps.core.app_setting_cache import invalidate_app_setting_cache
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_app_setting_cache()
        invalidate_catalogue_cache()
        return result


class ApiKey(models.Model):
    """API key used by external tools to talk to the Preservarr API."""

    class Scope(models.TextChoices):
        READ = "read", _("Read only")
        WRITE = "write", _("Read and write")
        ADMIN = "admin", _("Full administration")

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
    scopes = models.JSONField(
        default=default_api_key_scopes,
        blank=True,
        help_text=(
            "Scopes granted to this key: read, write or admin. "
            "Admin includes write, and write includes read."
        ),
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional expiry date. Leave empty for a key that never expires.",
    )
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.CharField(max_length=64, blank=True)
    last_used_origin = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "API key"
        verbose_name_plural = "API keys"

    def __str__(self) -> str:
        return self.name

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and self.expires_at <= timezone.now())

    @property
    def scope_values(self) -> list[str]:
        if not isinstance(self.scopes, list):
            return []
        return [str(value) for value in self.scopes]

    @property
    def scope_labels(self) -> list[str]:
        labels = dict(self.Scope.choices)
        return [str(labels.get(value, value)) for value in self.scope_values]

    def has_scope(self, required: str) -> bool:
        """Return whether the key grants ``required`` (admin > write > read)."""
        granted = set(self.scope_values)
        if self.Scope.ADMIN in granted:
            return True
        if required == self.Scope.READ:
            return bool(granted & {self.Scope.READ, self.Scope.WRITE})
        if required == self.Scope.WRITE:
            return self.Scope.WRITE in granted
        if required == self.Scope.ADMIN:
            return self.Scope.ADMIN in granted
        return False

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = secrets.token_hex(24)
        super().save(*args, **kwargs)

    def rotate(self) -> None:
        """Replace the secret while keeping scopes, expiry and ownership."""
        self.key = secrets.token_hex(24)
        self.last_used_at = None
        self.last_used_ip = ""
        self.last_used_origin = ""
        self.save(
            update_fields=[
                "key",
                "last_used_at",
                "last_used_ip",
                "last_used_origin",
            ]
        )

    @property
    def masked_key(self) -> str:
        if not self.key:
            return ""
        return f"{self.key[:6]}…{self.key[-4:]}"


class BackgroundJob(models.Model):
    """Track a long-running task started from the web UI."""

    class Kind(models.TextChoices):
        COVERS = "covers", _("Cover update")
        METADATA = "metadata", _("Metadata update")
        SCAN = "scan", _("Library scan")
        DOWNLOAD = "download", _("Game download")
        SEARCH = "indexer_search", _("Indexer search")
        AUTO_SEARCH = "auto_search", _("Automatic search")
        IMPORT = "import", _("Folder import")
        DAT_SYNC = "dat_sync", _("DAT update")
        CATALOGUE_RESET = "catalogue_reset", _("Catalogue reset")
        CATALOGUE_FILTER = "catalogue_filter", _("Catalogue filters")
        ROMM_SYNC = "romm_sync", _("RomM synchronisation")
        BACKUP = "backup", _("Instance backup")
        HEALTH = "health", _("Health checks")
        INTEGRITY = "integrity", _("Library integrity")
        MAME_UPDATE = "mame_update", _("MAME update")

    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        RUNNING = "running", _("Running")
        WAITING = "waiting", _("Waiting")
        SUCCESS = "success", _("Success")
        CANCELLED = "cancelled", _("Cancelled")
        ERROR = "error", _("Error")

    kind = models.CharField(max_length=30, choices=Kind.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="background_jobs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="preservarr_jobs",
    )
    message = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True)
    progress_current = models.PositiveIntegerField(default=0)
    progress_total = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_ms = models.PositiveBigIntegerField(default=0)
    processed_files = models.PositiveIntegerField(default=0)
    processed_bytes = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "background job"
        verbose_name_plural = "background jobs"
        indexes = [
            models.Index(fields=["kind", "status", "created_at"]),
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.status})"

    @property
    def is_active(self) -> bool:
        return self.status in {
            self.Status.QUEUED,
            self.Status.RUNNING,
            self.Status.WAITING,
        }

    @property
    def is_running(self) -> bool:
        return self.status == self.Status.RUNNING

    @property
    def label(self) -> str:
        if self.platform_id:
            return f"{self.get_kind_display()}: {self.platform.name}"
        return self.get_kind_display()

    @property
    def percent(self) -> int:
        if not self.progress_total:
            return 0
        return min(
            100,
            round(self.progress_current / self.progress_total * 100),
        )


class ImportItem(models.Model):
    """One file processed by a folder import job.

    Keeping file-level results in rows instead of ``BackgroundJob.data`` keeps
    progress updates small, supports SQL filtering/pagination and doubles as
    the resumable checkpoint for the import job.
    """

    class Status(models.TextChoices):
        READY = "ready", _("Ready")
        DUPLICATE = "duplicate", _("Duplicate")
        IMPORTED = "imported", _("Imported")
        SKIPPED = "skipped", _("Skipped")
        UNMATCHED = "unmatched", _("Unmatched")
        FAILED = "failed", _("Failed")
        MOVED = "moved", _("Moved")
        RENAMED = "renamed", _("Renamed")

    job = models.ForeignKey(
        BackgroundJob,
        on_delete=models.CASCADE,
        related_name="import_items",
        null=True,
        blank=True,
    )
    path = models.TextField()
    destination = models.TextField(blank=True)
    file_name = models.CharField(max_length=512)
    game = models.CharField(max_length=512, blank=True)
    platform = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.READY
    )
    message = models.TextField(blank=True)
    processed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "import item"
        verbose_name_plural = "import items"
        indexes = [
            models.Index(fields=["job", "processed"]),
            models.Index(fields=["job", "status"]),
            models.Index(fields=["job", "platform"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.file_name} ({self.status})"


class ImportCheckpoint(models.Model):
    """Completed source path for resuming a folder import job.

    History rows are kept per action (one shared source can feed several
    games) and may be replaced when a failed path is retried.  A path is only
    recorded here after all of its actions have finished, so an interrupted
    shared file is processed again instead of being skipped as a whole.
    """

    job = models.ForeignKey(
        BackgroundJob,
        on_delete=models.CASCADE,
        related_name="import_checkpoints",
    )
    path = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["job", "path"],
                name="unique_import_checkpoint_job_path",
            )
        ]
        verbose_name = "import checkpoint"
        verbose_name_plural = "import checkpoints"

    def __str__(self) -> str:
        return self.path


class ScheduledTask(models.Model):
    """Periodic maintenance task handled by the in-process scheduler."""

    class Kind(models.TextChoices):
        DAT_SYNC = "dat_sync", _("DAT update")
        LIBRARY_SCAN = "library_scan", _("Library scan")
        BACKUP = "backup", _("Instance backup")
        HEALTH = "health", _("Health checks")
        METRICS = "metrics", _("Metrics snapshot")
        SQLITE_ANALYZE = "sqlite_analyze", _("SQLite ANALYZE")
        IMPORT_HISTORY_CLEANUP = (
            "import_history_cleanup",
            _("Import history cleanup"),
        )
        TEMP_CLEANUP = "temp_cleanup", _("Temporary files cleanup")
        DOWNLOAD_HISTORY_CLEANUP = (
            "download_history_cleanup",
            _("Download history cleanup"),
        )
        INTEGRITY = "integrity", _("Library integrity")

    class Status(models.TextChoices):
        SUCCESS = "success", _("Success")
        ERROR = "error", _("Error")

    kind = models.CharField(max_length=30, unique=True, choices=Kind.choices)
    enabled = models.BooleanField(default=True)
    interval_hours = models.PositiveIntegerField(default=24)
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(
        max_length=20, choices=Status.choices, blank=True
    )
    last_message = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind"]
        verbose_name = "scheduled task"
        verbose_name_plural = "scheduled tasks"

    def __str__(self) -> str:
        return self.get_kind_display()

    def schedule_next(self, now=None) -> None:
        """Move ``next_run_at`` one interval ahead of the current moment."""
        now = now or timezone.now()
        self.next_run_at = now + timedelta(hours=self.interval_hours)


class HealthStatus(models.Model):
    """Last result of one system health check."""

    class Status(models.TextChoices):
        OK = "ok", _("OK")
        WARNING = "warning", _("Warning")
        ERROR = "error", _("Error")

    key = models.CharField(max_length=40, unique=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.OK
    )
    message = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    changed_at = models.DateTimeField(null=True, blank=True)
    alerted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["key"]
        verbose_name = "health status"
        verbose_name_plural = "health statuses"

    def __str__(self) -> str:
        return f"{self.key}: {self.status}"


class MetricSnapshot(models.Model):
    """Daily aggregate of library, download and job activity."""

    date = models.DateField(unique=True, db_index=True)
    game_counts = models.JSONField(default=dict, blank=True)
    file_count = models.PositiveIntegerField(default=0)
    library_bytes = models.BigIntegerField(default=0)
    platform_stats = models.JSONField(default=dict, blank=True)
    download_counts = models.JSONField(default=dict, blank=True)
    job_counts = models.JSONField(default=dict, blank=True)
    job_duration_avg_ms = models.PositiveIntegerField(default=0)
    job_duration_max_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        verbose_name = "metric snapshot"
        verbose_name_plural = "metric snapshots"

    def __str__(self) -> str:
        return f"Metrics for {self.date}"

    @property
    def game_total(self) -> int:
        return sum(int(value or 0) for value in self.game_counts.values())


class IntegrityScan(models.Model):
    """One full library integrity pass, resumable from its checkpoint."""

    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        RUNNING = "running", _("Running")
        COMPLETED = "completed", _("Completed")
        CANCELLED = "cancelled", _("Cancelled")
        FAILED = "failed", _("Failed")

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    message = models.TextField(blank=True)
    progress_current = models.PositiveIntegerField(default=0)
    progress_total = models.PositiveIntegerField(default=0)
    last_file_id = models.PositiveBigIntegerField(default=0)
    counts = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "integrity scan"
        verbose_name_plural = "integrity scans"

    def __str__(self) -> str:
        return f"Integrity scan {self.pk} ({self.status})"

    @property
    def percent(self) -> int:
        if not self.progress_total:
            return 0
        return min(
            100,
            round(self.progress_current / self.progress_total * 100),
        )


class IntegrityIssue(models.Model):
    """One problem found in the library by an integrity scan."""

    class Kind(models.TextChoices):
        CORRUPT = "corrupt", _("Corrupt or unreadable")
        DUPLICATE = "duplicate", _("Duplicate file")
        MISNAMED = "misnamed", _("Wrong game or name")
        UNEXPECTED = "unexpected", _("Unexpected file")
        MISSING = "missing", _("Missing expected file")

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        QUARANTINED = "quarantined", _("Quarantined")
        IGNORED = "ignored", _("Ignored")
        RESOLVED = "resolved", _("Resolved")

    scan = models.ForeignKey(
        IntegrityScan,
        on_delete=models.CASCADE,
        related_name="issues",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.OPEN
    )
    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="integrity_issues",
    )
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="integrity_issues",
    )
    game_file = models.ForeignKey(
        "library.GameFile",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="integrity_issues",
    )
    path = models.CharField(max_length=1024, blank=True)
    detail = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["kind", "path"]
        verbose_name = "integrity issue"
        verbose_name_plural = "integrity issues"
        indexes = [
            models.Index(fields=["scan", "status", "kind"]),
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.path or self.detail[:60]}"


class SavedView(models.Model):
    """Per-user saved search or filter for a list page."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_views",
    )
    name = models.CharField(max_length=100)
    path = models.CharField(max_length=512)
    query = models.CharField(max_length=2048, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "saved view"
        verbose_name_plural = "saved views"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "path", "name"],
                name="unique_saved_view_per_user_path",
            )
        ]

    def __str__(self) -> str:
        return self.name


class Passkey(models.Model):
    """WebAuthn credential registered by a user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="passkeys",
    )
    name = models.CharField(max_length=120, default="Passkey")
    credential_id = models.TextField(unique=True)
    public_key = models.TextField()
    sign_count = models.PositiveBigIntegerField(default=0)
    transports = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "passkey"
        verbose_name_plural = "passkeys"

    def __str__(self) -> str:
        return f"{self.name} ({self.user})"


class UserProfile(models.Model):
    """Per-user preferences, role and two-factor authentication."""

    class Role(models.TextChoices):
        ADMIN = "admin", _("Administrator")
        EDITOR = "editor", _("Editor")
        VIEWER = "viewer", _("Viewer")

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="preservarr_profile",
    )
    language = models.CharField(
        max_length=10,
        blank=True,
        default="",
        choices=[
            ("", "Server default"),
            ("en", _("English")),
            ("es", _("Español")),
        ],
    )
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.EDITOR,
        help_text=(
            "Administrators manage settings and users, editors manage the "
            "library and downloads, and viewers have read-only access."
        ),
    )
    totp_secret = models.CharField(max_length=64, blank=True)
    totp_enabled = models.BooleanField(default=False)
    totp_recovery_codes = models.JSONField(default=list, blank=True)
    notify_health = models.BooleanField(
        default=True, verbose_name=_("Receive health alerts")
    )
    notify_api = models.BooleanField(
        default=True, verbose_name=_("Receive API action notifications")
    )

    class Meta:
        verbose_name = "user profile"
        verbose_name_plural = "user profiles"

    def __str__(self) -> str:
        return f"Profile for {self.user}"

    @property
    def role_label(self) -> str:
        return self.get_role_display()

    @property
    def effective_role(self) -> str:
        """Staff and superusers always act as administrators."""
        if self.user.is_superuser or self.user.is_staff:
            return self.Role.ADMIN
        return self.role

    @property
    def is_admin(self) -> bool:
        return self.effective_role == self.Role.ADMIN

    @property
    def can_edit(self) -> bool:
        return self.effective_role in {self.Role.ADMIN, self.Role.EDITOR}


class SearchDocument(models.Model):
    """Backend-neutral text document used by full-text search."""

    KIND_GAME = "game"
    KIND_FILE = "file"
    KIND_CHOICES = [
        (KIND_GAME, "Game"),
        (KIND_FILE, "File"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    object_id = models.PositiveBigIntegerField()
    text = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "object_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "object_id"],
                name="unique_search_document",
            ),
        ]
        indexes = [models.Index(fields=["kind", "object_id"])]

    def __str__(self) -> str:
        return f"{self.kind}:{self.object_id}"


class Notification(models.Model):
    """In-app notification shown in the topbar bell."""

    class Level(models.TextChoices):
        INFO = "info", _("Info")
        SUCCESS = "success", _("Success")
        WARNING = "warning", _("Warning")
        ERROR = "error", _("Error")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    level = models.CharField(
        max_length=20, choices=Level.choices, default=Level.INFO
    )
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    url = models.CharField(max_length=1024, blank=True)
    category = models.CharField(
        max_length=40,
        blank=True,
        help_text="Optional alert type, used to filter webhook deliveries.",
    )
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "notification"
        verbose_name_plural = "notifications"
        indexes = [
            models.Index(fields=["user", "read_at", "created_at"]),
            models.Index(fields=["user", "-created_at"]),
        ]

    def __str__(self) -> str:
        return self.title

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def mark_read(self, *, commit: bool = True) -> None:
        if self.read_at is None:
            self.read_at = timezone.now()
            if commit:
                self.save(update_fields=["read_at"])


class Webhook(models.Model):
    """External notification endpoint (generic, Discord or Telegram)."""

    class Kind(models.TextChoices):
        GENERIC = "generic", _("Generic JSON")
        DISCORD = "discord", _("Discord")
        TELEGRAM = "telegram", _("Telegram")
        EMAIL = "email", _("Email")

    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(
        max_length=20, choices=Kind.choices, default=Kind.GENERIC
    )
    url = models.CharField(max_length=1024, blank=True)
    email = models.EmailField(
        blank=True,
        help_text="Destination address for Email webhooks.",
    )
    secret = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional value sent as the X-Preservarr-Secret header.",
    )
    chat_id = models.CharField(
        max_length=100,
        blank=True,
        help_text="Telegram chat ID. Not used by other webhook types.",
    )
    min_level = models.CharField(
        max_length=20,
        choices=Notification.Level.choices,
        default=Notification.Level.INFO,
        help_text="Only send notifications at or above this level.",
    )
    alert_types = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Health alert types to receive. Leave empty to receive every "
            "alert type."
        ),
    )
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "webhook"
        verbose_name_plural = "webhooks"

    def __str__(self) -> str:
        return self.name


class WebhookDelivery(models.Model):
    """Queued delivery of an in-app notification to an external webhook."""

    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        SENDING = "sending", _("Sending")
        SUCCESS = "success", _("Success")
        FAILED = "failed", _("Failed")

    webhook = models.ForeignKey(
        Webhook, on_delete=models.CASCADE, related_name="deliveries"
    )
    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name="webhook_deliveries"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = "webhook delivery"
        verbose_name_plural = "webhook deliveries"
        constraints = [
            models.UniqueConstraint(
                fields=["webhook", "notification"],
                name="unique_webhook_notification",
            ),
        ]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]
