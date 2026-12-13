"""Daily metric snapshots and the optional Prometheus exporter."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.core.models import BackgroundJob, HealthStatus, MetricSnapshot
from apps.dats.models import DatFile
from apps.downloadclients.models import DownloadItem
from apps.games.models import Game
from apps.library.models import GameFile
from apps.platforms.models import Platform


def _counts(queryset, field: str = "status") -> dict:
    return {
        row[field]: row["total"]
        for row in queryset.values(field).annotate(total=Count("id"))
    }


def _period_start(previous_date, now) -> datetime:
    if previous_date is not None:
        return timezone.make_aware(
            datetime.combine(previous_date + timedelta(days=1), time.min)
        )
    return now - timedelta(hours=24)


def _platform_stats() -> dict:
    file_rows = {
        row["game__platform_id"]: row
        for row in GameFile.objects.exclude(game__platform__isnull=True)
        .values("game__platform_id")
        .annotate(files=Count("id"), bytes=Sum("size_bytes"))
    }
    game_rows = {}
    for row in Game.objects.values("platform_id", "status").annotate(
        total=Count("id")
    ):
        entry = game_rows.setdefault(
            row["platform_id"], {"games": 0, "owned": 0, "missing": 0}
        )
        entry["games"] += row["total"]
        if row["status"] == Game.Status.OWNED:
            entry["owned"] += row["total"]
        elif row["status"] == Game.Status.MISSING:
            entry["missing"] += row["total"]
    platform_ids = set(file_rows) | set(game_rows)
    platforms = Platform.objects.filter(
        Q(managed=True) | Q(pk__in=platform_ids)
    ).order_by("sort_order", "name")
    result = {}
    for platform in platforms:
        files = file_rows.get(platform.pk, {})
        games = game_rows.get(platform.pk, {})
        result[str(platform.pk)] = {
            "name": platform.name,
            "slug": platform.slug,
            "files": files.get("files", 0) or 0,
            "bytes": files.get("bytes", 0) or 0,
            "games": games.get("games", 0),
            "owned": games.get("owned", 0),
            "missing": games.get("missing", 0),
        }
    return result


def record_snapshot(now=None, *, date=None) -> MetricSnapshot:
    """Compute and store the aggregate for one calendar day."""
    now = now or timezone.now()
    date = date or timezone.localdate(now)
    previous = (
        MetricSnapshot.objects.filter(date__lt=date)
        .order_by("-date")
        .first()
    )
    start = _period_start(previous.date if previous else None, now)

    game_counts = _counts(Game.objects.all())
    file_stats = GameFile.objects.aggregate(
        files=Count("id"), size=Sum("size_bytes")
    )
    platform_stats = _platform_stats()

    download_counts = _counts(DownloadItem.objects.all())
    download_counts["completed_period"] = DownloadItem.objects.filter(
        status=DownloadItem.Status.COMPLETED,
        updated_at__gte=start,
        updated_at__lte=now,
    ).count()
    download_counts["failed_period"] = DownloadItem.objects.filter(
        status=DownloadItem.Status.FAILED,
        updated_at__gte=start,
        updated_at__lte=now,
    ).count()

    job_counts = _counts(BackgroundJob.objects.all())
    finished = BackgroundJob.objects.filter(
        started_at__isnull=False,
        finished_at__gte=start,
        finished_at__lte=now,
    )
    job_counts["failed_period"] = finished.filter(
        status=BackgroundJob.Status.ERROR
    ).count()
    durations = [
        max(0, int((finished_at - started_at).total_seconds() * 1000))
        for started_at, finished_at in finished.values_list(
            "started_at", "finished_at"
        )
    ]

    snapshot, _created = MetricSnapshot.objects.update_or_create(
        date=date,
        defaults={
            "game_counts": game_counts,
            "file_count": file_stats["files"] or 0,
            "library_bytes": file_stats["size"] or 0,
            "platform_stats": platform_stats,
            "download_counts": download_counts,
            "job_counts": job_counts,
            "job_duration_avg_ms": (
                round(sum(durations) / len(durations)) if durations else 0
            ),
            "job_duration_max_ms": max(durations) if durations else 0,
        },
    )
    prune_snapshots(now=now)
    return snapshot


def prune_snapshots(*, now=None) -> int:
    retention = int(getattr(settings, "PRESERVARR_METRICS_RETENTION_DAYS", 730))
    cutoff = (now or timezone.now()).date() - timedelta(days=retention)
    deleted, _detail = MetricSnapshot.objects.filter(date__lt=cutoff).delete()
    return deleted


def metric_history(limit: int = 30) -> list[dict]:
    snapshots = list(MetricSnapshot.objects.order_by("-date")[:limit])
    if not snapshots:
        return []
    max_files = max(snapshot.file_count for snapshot in snapshots) or 1
    max_bytes = max(snapshot.library_bytes for snapshot in snapshots) or 1
    max_games = max(snapshot.game_total for snapshot in snapshots) or 1
    rows = []
    for snapshot in snapshots:
        rows.append(
            {
                "date": snapshot.date,
                "file_count": snapshot.file_count,
                "file_percent": round(snapshot.file_count / max_files * 100, 1),
                "library_bytes": snapshot.library_bytes,
                "size_percent": round(
                    snapshot.library_bytes / max_bytes * 100, 1
                ),
                "game_total": snapshot.game_total,
                "games_percent": round(
                    snapshot.game_total / max_games * 100, 1
                ),
                "owned": snapshot.game_counts.get(Game.Status.OWNED, 0),
                "missing": snapshot.game_counts.get(Game.Status.MISSING, 0),
                "downloads_completed": snapshot.download_counts.get(
                    "completed_period", 0
                ),
                "downloads_failed": snapshot.download_counts.get(
                    "failed_period", 0
                ),
                "jobs_failed": snapshot.job_counts.get("failed_period", 0),
                "job_avg_ms": snapshot.job_duration_avg_ms,
                "job_max_ms": snapshot.job_duration_max_ms,
            }
        )
    return rows


def _escape_label(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
    )


def _line(lines: list[str], name: str, value, labels: dict | None = None):
    if labels:
        rendered = ",".join(
            f'{key}="{_escape_label(val)}"' for key, val in labels.items()
        )
        lines.append(f"{name}{{{rendered}}} {value}")
    else:
        lines.append(f"{name} {value}")


def prometheus_payload(now=None) -> str:
    """Render current metrics in the Prometheus text exposition format."""
    now = now or timezone.now()
    lines: list[str] = []
    game_counts = _counts(Game.objects.all())
    file_stats = GameFile.objects.aggregate(
        files=Count("id"), size=Sum("size_bytes")
    )
    download_counts = _counts(DownloadItem.objects.all())
    job_counts = _counts(BackgroundJob.objects.all())
    dat_stats = DatFile.objects.aggregate(
        count=Count("id"), entries=Sum("entry_count")
    )

    lines.append("# HELP preservarr_build_info Preservarr build information.")
    lines.append("# TYPE preservarr_build_info gauge")
    _line(
        lines,
        "preservarr_build_info",
        1,
        {"version": settings.PRESERVARR_VERSION},
    )
    lines.append("# HELP preservarr_games_total Games by status.")
    lines.append("# TYPE preservarr_games_total gauge")
    for status, value in sorted(game_counts.items()):
        _line(lines, "preservarr_games_total", value, {"status": status})
    lines.append("# HELP preservarr_files Indexed library files.")
    lines.append("# TYPE preservarr_files gauge")
    _line(lines, "preservarr_files", file_stats["files"] or 0)
    lines.append("# HELP preservarr_library_bytes Total size of indexed files.")
    lines.append("# TYPE preservarr_library_bytes gauge")
    _line(lines, "preservarr_library_bytes", file_stats["size"] or 0)

    platform_stats = _platform_stats()
    lines.append("# HELP preservarr_platform_files Indexed files per platform.")
    lines.append("# TYPE preservarr_platform_files gauge")
    for stats in platform_stats.values():
        _line(
            lines,
            "preservarr_platform_files",
            stats["files"],
            {"platform": stats["name"]},
        )
    lines.append(
        "# HELP preservarr_platform_bytes Indexed bytes per platform."
    )
    lines.append("# TYPE preservarr_platform_bytes gauge")
    for stats in platform_stats.values():
        _line(
            lines,
            "preservarr_platform_bytes",
            stats["bytes"],
            {"platform": stats["name"]},
        )
    lines.append("# HELP preservarr_platform_games Games per platform.")
    lines.append("# TYPE preservarr_platform_games gauge")
    for stats in platform_stats.values():
        _line(
            lines,
            "preservarr_platform_games",
            stats["games"],
            {"platform": stats["name"]},
        )

    lines.append("# HELP preservarr_downloads Download items by status.")
    lines.append("# TYPE preservarr_downloads gauge")
    for status, value in sorted(download_counts.items()):
        _line(lines, "preservarr_downloads", value, {"status": status})
    lines.append("# HELP preservarr_jobs Background jobs by status.")
    lines.append("# TYPE preservarr_jobs gauge")
    for status, value in sorted(job_counts.items()):
        _line(lines, "preservarr_jobs", value, {"status": status})

    lines.append("# HELP preservarr_dat_files Managed DAT files.")
    lines.append("# TYPE preservarr_dat_files gauge")
    _line(lines, "preservarr_dat_files", dat_stats["count"] or 0)
    lines.append("# HELP preservarr_dat_entries DAT catalogue entries.")
    lines.append("# TYPE preservarr_dat_entries gauge")
    _line(lines, "preservarr_dat_entries", dat_stats["entries"] or 0)

    rank = {
        HealthStatus.Status.OK: 0,
        HealthStatus.Status.WARNING: 1,
        HealthStatus.Status.ERROR: 2,
    }
    lines.append("# HELP preservarr_health_status Health check status (0 ok, 1 warning, 2 error).")
    lines.append("# TYPE preservarr_health_status gauge")
    for entry in HealthStatus.objects.all():
        _line(
            lines,
            "preservarr_health_status",
            rank.get(entry.status, 0),
            {"check": entry.key},
        )

    latest = MetricSnapshot.objects.order_by("-date").first()
    if latest is not None:
        lines.append(
            "# HELP preservarr_last_snapshot_timestamp_seconds Unix time of "
            "the latest metric snapshot."
        )
        lines.append(
            "# TYPE preservarr_last_snapshot_timestamp_seconds gauge"
        )
        stamp = timezone.make_aware(
            datetime.combine(latest.date, time.min)
        )
        _line(
            lines,
            "preservarr_last_snapshot_timestamp_seconds",
            int(stamp.timestamp()),
        )
    return "\n".join(lines) + "\n"
