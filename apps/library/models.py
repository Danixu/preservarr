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
    def member_counts(self) -> dict:
        """Aggregate inspected ZIP member states for this file."""
        members = list(self.members.all())
        counts = {
            "total": len(members),
            "valid": 0,
            "missing": 0,
            "extra": 0,
            "hash_mismatch": 0,
            "size_mismatch": 0,
            "nodump": 0,
            "optional_missing": 0,
            "unknown": 0,
        }
        for member in members:
            counts[member.status] = counts.get(member.status, 0) + 1
        counts["mismatch"] = (
            counts["hash_mismatch"] + counts["size_mismatch"]
        )
        counts["issues"] = (
            counts["missing"]
            + counts["extra"]
            + counts["mismatch"]
            + counts["unknown"]
        )
        return counts

    @property
    def validation_reason(self) -> str:
        """Validation note translated at render time.

        Notes are stored in English when a file is verified. Known messages
        are translated here so the stored data stays language-independent,
        while dynamic messages fall back to their original text.
        """
        message = _VALIDATION_NOTE_MESSAGES.get(self.validation_note)
        return str(message) if message is not None else self.validation_note


class GameFileMember(models.Model):
    """One inspected archive member of an Arcade/MAME ZIP set.

    Rows store the expected member from the pinned MAME DAT and the actual
    archive entry, so the game detail and integrity screens can distinguish
    missing, extra, size-mismatched and hash-mismatched ROMs without
    re-reading the archive on every page load.
    """

    class Status(models.TextChoices):
        VALID = "valid", _("Valid")
        MISSING = "missing", _("Missing")
        EXTRA = "extra", _("Extra")
        HASH_MISMATCH = "hash_mismatch", _("Hash mismatch")
        SIZE_MISMATCH = "size_mismatch", _("Size mismatch")
        NODUMP = "nodump", _("Known nodump")
        OPTIONAL_MISSING = "optional_missing", _("Optional missing")
        UNKNOWN = "unknown", _("Unknown machine")

    game_file = models.ForeignKey(
        GameFile, on_delete=models.CASCADE, related_name="members"
    )
    name = models.CharField(max_length=1024)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.VALID
    )
    optional = models.BooleanField(default=False)
    expected_state = models.CharField(max_length=20, blank=True)
    expected_size = models.BigIntegerField(null=True, blank=True)
    expected_crc32 = models.CharField(max_length=8, blank=True)
    expected_md5 = models.CharField(max_length=32, blank=True)
    expected_sha1 = models.CharField(max_length=40, blank=True)
    actual_size = models.BigIntegerField(null=True, blank=True)
    actual_crc32 = models.CharField(max_length=8, blank=True)
    actual_md5 = models.CharField(max_length=32, blank=True)
    actual_sha1 = models.CharField(max_length=40, blank=True)
    detail = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "game file member"
        verbose_name_plural = "game file members"
        constraints = [
            models.UniqueConstraint(
                fields=["game_file", "name"],
                name="unique_member_per_game_file",
            )
        ]
        indexes = [
            models.Index(fields=["game_file", "status"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_status_display()})"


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

