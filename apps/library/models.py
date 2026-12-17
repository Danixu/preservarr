from pathlib import Path

from django.db import models
from django.utils.translation import gettext_lazy as _

# Static verification notes stored with each file. Known messages are
# translated at render time; dynamic notes fall back to their stored text.
_VALIDATION_NOTE_MESSAGES = {
    "CRC does not match any DAT entry.": _(
        "CRC does not match any DAT entry."
    ),
    "No DAT hashes are available for this platform.": _(
        "No DAT hashes are available for this platform."
    ),
    "The archive contains no readable ROM files.": _(
        "The archive contains no readable ROM files."
    ),
    "CRC matches the DAT.": _("CRC matches the DAT."),
    "CRC matches the DAT after removing the cartridge header.": _(
        "CRC matches the DAT after removing the cartridge header."
    ),
    "This is a disc descriptor; its tracks are verified separately.": _(
        "This is a disc descriptor; its tracks are verified separately."
    ),
}


class RootFolder(models.Model):
    """A directory that Preservarr scans for ROM files."""

    path = models.CharField(max_length=1024, unique=True)
    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="root_folders",
        help_text="Optional platform hint for files found in this folder.",
    )
    accessible = models.BooleanField(default=True)
    free_space = models.BigIntegerField(null=True, blank=True)
    total_space = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["path"]
        verbose_name = "root folder"
        verbose_name_plural = "root folders"

    def __str__(self) -> str:
        return self.path


class LibraryScan(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        RUNNING = "running", _("Running")
        COMPLETED = "completed", _("Completed")
        CANCELLED = "cancelled", _("Cancelled")
        FAILED = "failed", _("Failed")

    root = models.ForeignKey(
        RootFolder, on_delete=models.CASCADE, related_name="scans"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.QUEUED
    )
    files_found = models.PositiveIntegerField(default=0)
    files_imported = models.PositiveIntegerField(default=0)
    files_removed = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "library scan"
        verbose_name_plural = "library scans"
        indexes = [models.Index(fields=["-started_at"])]

    def __str__(self) -> str:
        return f"Scan of {self.root.path} ({self.get_status_display()})"


class GameFile(models.Model):
    """A ROM file discovered inside a root folder."""

    class Validation(models.TextChoices):
        VALID = "valid", _("Valid")
        INVALID = "invalid", _("Invalid")
        UNVERIFIED = "unverified", _("Unverified")
        UNSUPPORTED = "unsupported", _("Can't verify")

    root = models.ForeignKey(
        RootFolder, on_delete=models.CASCADE, related_name="files"
    )
    game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="files",
    )
    relative_path = models.CharField(max_length=1024)
    file_name = models.CharField(max_length=512)
    extension = models.CharField(max_length=20, blank=True)
    size_bytes = models.BigIntegerField(default=0)
    crc32 = models.CharField(max_length=8, blank=True)
    md5 = models.CharField(max_length=32, blank=True)
    sha1 = models.CharField(max_length=40, blank=True)
    region = models.CharField(max_length=20, blank=True)
    revision = models.CharField(max_length=50, blank=True)
    archive_member = models.CharField(
        max_length=1024,
        blank=True,
        help_text="ROM name inside the ZIP/7z container, when applicable.",
    )
    validation = models.CharField(
        max_length=20,
        choices=Validation.choices,
        default=Validation.UNVERIFIED,
    )
    validation_note = models.CharField(max_length=255, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    is_primary = models.BooleanField(default=False)
    ignored = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "Hidden from the unmatched files list without deleting it."
        ),
    )
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["relative_path"]
        verbose_name = "game file"
        verbose_name_plural = "game files"
        constraints = [
            models.UniqueConstraint(
                fields=["root", "relative_path"], name="unique_file_per_root"
            )
        ]
        indexes = [
            models.Index(fields=["game", "ignored", "relative_path"]),
            models.Index(fields=["game", "validation"]),
            models.Index(fields=["root", "crc32"]),
            models.Index(fields=["relative_path"]),
        ]

    def __str__(self) -> str:
        return self.file_name

    @property
    def full_path(self) -> Path:
        return Path(self.root.path) / self.relative_path

    @property
    def validation_reason(self) -> str:
        """Validation note translated at render time.

        Notes are stored in English when a file is verified. Known messages
        are translated here so the stored data stays language-independent,
        while dynamic messages fall back to their original text.
        """
        message = _VALIDATION_NOTE_MESSAGES.get(self.validation_note)
        return str(message) if message is not None else self.validation_note


class IgnoredDuplicate(models.Model):
    """A duplicate cleanup item the user chose to keep permanently."""

    platform = models.ForeignKey(
        "platforms.Platform",
        on_delete=models.CASCADE,
        related_name="ignored_duplicates",
    )
    key = models.CharField(max_length=64)
    duplicate_game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    keeper_game = models.ForeignKey(
        "games.Game",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    duplicate_title = models.CharField(max_length=255, blank=True)
    keeper_title = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["platform", "key"],
                name="unique_ignored_duplicate_per_platform",
            )
        ]

    def __str__(self):
        return self.duplicate_title or self.keeper_title or self.key

