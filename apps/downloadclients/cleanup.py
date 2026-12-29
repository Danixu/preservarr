"""Retention cleanup for terminal download queue history."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.downloadclients.models import DownloadItem


def download_history_cutoff(*, days=None, now=None):
    """Return the oldest terminal download timestamp to keep."""
    if days is None:
        days = getattr(settings, "PRESERVARR_DOWNLOAD_HISTORY_DAYS", 90)
    days = int(days)
    if days <= 0:
        return None
    return (now or timezone.now()) - timedelta(days=days)


def prune_download_history(*, days=None, now=None) -> int:
    """Delete old completed/skipped queue rows, keeping active and failed."""
    cutoff = download_history_cutoff(days=days, now=now)
    if cutoff is None:
        return 0
    queryset = DownloadItem.objects.filter(
        status__in=[
            DownloadItem.Status.COMPLETED,
            DownloadItem.Status.SKIPPED,
        ]
    ).filter(
        Q(imported_at__lt=cutoff)
        | Q(imported_at__isnull=True, updated_at__lt=cutoff)
    )
    deleted, _details = queryset.delete()
    return deleted
