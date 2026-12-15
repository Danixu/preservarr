"""Bounded, time-limited audit history for imports and file actions."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.core.models import ImportItem

# Ignored folder-import results only update aggregate counters. They are not
# stored as per-file history rows.
PERSISTED_IMPORT_STATUSES = frozenset(
    {
        ImportItem.Status.IMPORTED,
        ImportItem.Status.SKIPPED,
        ImportItem.Status.FAILED,
        ImportItem.Status.MOVED,
        ImportItem.Status.RENAMED,
    }
)


def is_persisted_import_status(status) -> bool:
    return str(status or "") in PERSISTED_IMPORT_STATUSES


def import_history_cutoff(*, days=None, now=None):
    """Return the oldest timestamp kept by the configured retention policy."""
    if days is None:
        days = getattr(settings, "PRESERVARR_IMPORT_HISTORY_DAYS", 90)
    days = int(days)
    if days <= 0:
        return None
    return (now or timezone.now()) - timedelta(days=days)


def prune_import_history(*, days=None, now=None) -> int:
    """Delete import history entries older than the configured retention."""
    cutoff = import_history_cutoff(days=days, now=now)
    if cutoff is None:
        return 0
    deleted, _details = ImportItem.objects.filter(
        created_at__lt=cutoff
    ).delete()
    return deleted


def record_import_result(
    *,
    source,
    game,
    result,
    job=None,
    platform=None,
    message: str = "",
) -> list[ImportItem]:
    """Store the real actions produced by one ``import_source`` call."""
    source_path = str(source)
    platform = platform or getattr(game, "platform", None)
    platform_name = getattr(platform, "name", "") or ""
    game_title = getattr(game, "title", "") or ""
    warnings = "; ".join(getattr(result, "warnings", None) or [])
    written = getattr(result, "written", None) or []
    skipped = getattr(result, "skipped", None) or []
    errors = getattr(result, "errors", None) or []
    entries: list[ImportItem] = []

    def entry(status, destination="", detail="", *, processed=True):
        return ImportItem(
            job=job,
            path=source_path,
            file_name=Path(source_path).name[:512],
            destination=destination,
            game=game_title[:512],
            platform=platform_name[:255],
            status=status,
            message=(message or detail or "")[:4000],
            processed=processed,
        )

    if written:
        entries.append(
            entry(
                ImportItem.Status.IMPORTED,
                "; ".join(str(path) for path in written),
                warnings,
            )
        )
    if skipped:
        details = [warnings] if warnings else []
        for path in skipped:
            reason = (
                result.skip_reason(path)
                if hasattr(result, "skip_reason")
                else ""
            )
            if reason and reason not in details:
                details.append(reason)
        entries.append(
            entry(
                ImportItem.Status.SKIPPED,
                "; ".join(str(path) for path in skipped),
                "; ".join(details),
            )
        )
    if errors:
        entries.append(
            entry(
                ImportItem.Status.FAILED,
                "",
                "; ".join(errors),
                processed=False,
            )
        )
    if entries:
        ImportItem.objects.bulk_create(entries, batch_size=500)
    return entries
