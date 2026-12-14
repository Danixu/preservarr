"""Aggregated metrics for the administrator dashboard."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db.models import Count, Sum

from apps.core.models import (
    BackgroundJob,
    Notification,
    Webhook,
    WebhookDelivery,
)
from apps.dats.coverage import coverage_summary, platform_coverage
from apps.dats.models import DatFile
from apps.downloadclients.models import DownloadItem
from apps.games.models import Game
from apps.library.models import GameFile, RootFolder
from apps.platforms.models import Platform


def metrics_context() -> dict:
    User = get_user_model()
    status_counts = {
        row["status"]: row["total"]
        for row in Game.objects.values("status").annotate(total=Count("id"))
    }
    game_total = sum(status_counts.values())
    file_stats = GameFile.objects.aggregate(
        files=Count("id"), size=Sum("size_bytes")
    )
    job_counts = {
        row["status"]: row["total"]
        for row in BackgroundJob.objects.values("status").annotate(
            total=Count("id")
        )
    }
    download_counts = {
        row["status"]: row["total"]
        for row in DownloadItem.objects.values("status").annotate(
            total=Count("id")
        )
    }
    dat_stats = DatFile.objects.aggregate(
        count=Count("id"), entries=Sum("entry_count")
    )
    coverage_rows = platform_coverage(
        list(Platform.objects.managed().ordered())
    )
    webhook_counts = {
        row["status"]: row["total"]
        for row in WebhookDelivery.objects.values("status").annotate(
            total=Count("id")
        )
    }
    latest_errors = (
        BackgroundJob.objects.filter(status=BackgroundJob.Status.ERROR)
        .select_related("platform")
        .order_by("-created_at")[:10]
    )
    recent_jobs = (
        BackgroundJob.objects.exclude(finished_at__isnull=True)
        .select_related("platform")
        .order_by("-finished_at")[:10]
    )
    failed_webhooks = (
        WebhookDelivery.objects.filter(status=WebhookDelivery.Status.FAILED)
        .select_related("webhook", "notification")
        .order_by("-created_at")[:10]
    )
    platform_sizes = (
        GameFile.objects.exclude(game__isnull=True)
        .values("game__platform__name")
        .annotate(files=Count("id"), size=Sum("size_bytes"))
        .order_by("-size")[:10]
    )
    return {
        "game_total": game_total,
        "status_counts": status_counts,
        "file_stats": file_stats,
        "job_counts": job_counts,
        "download_counts": download_counts,
        "download_active": download_counts.get("queued", 0)
        + download_counts.get("downloading", 0),
        "jobs_active": job_counts.get("queued", 0)
        + job_counts.get("running", 0),
        "dat_stats": dat_stats,
        "coverage_summary": coverage_summary(coverage_rows),
        "coverage_rows": coverage_rows,
        "webhook_counts": webhook_counts,
        "webhook_enabled": Webhook.objects.filter(enabled=True).count(),
        "root_folders": RootFolder.objects.select_related("platform").order_by(
            "path"
        ),
        "latest_errors": latest_errors,
        "recent_jobs": recent_jobs,
        "failed_webhooks": failed_webhooks,
        "platform_sizes": platform_sizes,
        "user_total": User.objects.count(),
        "user_active": User.objects.filter(is_active=True).count(),
        "user_staff": User.objects.filter(is_staff=True).count(),
        "unread_notifications": Notification.objects.filter(
            read_at__isnull=True
        ).count(),
    }
