"""Periodic health checks and administrator alerts."""

from __future__ import annotations

import logging
import re
import shutil
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urljoin
from urllib.request import Request

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.core.models import HealthStatus, Notification
from apps.core.outbound import open_url as urlopen

logger = logging.getLogger(__name__)

ALERT_TYPES = {
    "disk": gettext_lazy("Low disk space"),
    "jobs": gettext_lazy("Repeated job failures"),
    "dat": gettext_lazy("Stale DAT catalogue"),
    "download_client": gettext_lazy("Download client unreachable"),
    "metadata": gettext_lazy("Metadata provider unreachable"),
    "indexer": gettext_lazy("Indexer unreachable"),
    "database": gettext_lazy("Database locks or slow queries"),
}

_TIMESTAMP_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:,\d+)?)\]"
)


def alert_label(check: str) -> str:
    return str(ALERT_TYPES.get(check, check))


def _setting(name: str, default):
    return getattr(settings, name, default)


def _result(check: str, status: str, message: str, details=None) -> dict:
    return {
        "check": check,
        "status": status,
        "message": message,
        "details": details or {},
    }


def check_disk_space(now=None) -> dict:
    from apps.library.models import RootFolder

    percent_threshold = float(_setting("PRESERVARR_HEALTH_DISK_PERCENT", 10))
    gb_threshold = float(_setting("PRESERVARR_HEALTH_DISK_GB", 5))
    byte_threshold = gb_threshold * 1024**3
    targets = [("Data directory", str(settings.DATA_DIR), True)]
    for root in RootFolder.objects.select_related("platform"):
        label = (
            f"{root.platform.name} library"
            if root.platform_id
            else "Library folder"
        )
        targets.append((label, root.path, root.accessible))

    problems = []
    seen = set()
    for label, path, known_accessible in targets:
        if not path or path in seen:
            continue
        seen.add(path)
        if not known_accessible:
            problems.append(
                {"label": label, "path": path, "error": _("Not accessible")}
            )
            continue
        try:
            usage = shutil.disk_usage(path)
        except OSError as exc:
            problems.append(
                {"label": label, "path": path, "error": str(exc)}
            )
            continue
        percent = (usage.free / usage.total * 100) if usage.total else 0
        if percent < percent_threshold or usage.free < byte_threshold:
            problems.append(
                {
                    "label": label,
                    "path": path,
                    "free_bytes": usage.free,
                    "total_bytes": usage.total,
                    "free_percent": round(percent, 1),
                }
            )

    if not problems:
        return _result(
            "disk",
            HealthStatus.Status.OK,
            _("All storage locations have enough free space."),
        )
    status = HealthStatus.Status.ERROR if any(
        problem.get("error") for problem in problems
    ) else HealthStatus.Status.WARNING
    return _result(
        "disk",
        status,
        _(
            "%(count)s storage location(s) are low on free space or "
            "unreachable."
        )
        % {"count": len(problems)},
        {"locations": problems},
    )


def check_job_failures(now=None) -> dict:
    from apps.core.models import BackgroundJob

    now = now or timezone.now()
    threshold = int(_setting("PRESERVARR_HEALTH_JOB_FAILURES", 3))
    window_hours = int(_setting("PRESERVARR_HEALTH_JOB_WINDOW_HOURS", 24))
    cutoff = now - timedelta(hours=window_hours)
    failed = BackgroundJob.objects.filter(
        status=BackgroundJob.Status.ERROR,
        created_at__gte=cutoff,
    ).order_by("-created_at")
    count = failed.count()
    if count < threshold:
        return _result(
            "jobs",
            HealthStatus.Status.OK,
            _("Background jobs are not failing repeatedly."),
            {"failed": count, "threshold": threshold},
        )
    details = [
        {
            "id": row["id"],
            "kind": row["kind"],
            "message": row["message"],
            "created_at": row["created_at"].isoformat()
            if row["created_at"]
            else None,
        }
        for row in failed.values("id", "kind", "message", "created_at")[:10]
    ]
    return _result(
        "jobs",
        HealthStatus.Status.WARNING,
        _(
            "%(count)s background jobs failed in the last %(hours)s hours "
            "(threshold: %(threshold)s)."
        )
        % {"count": count, "hours": window_hours, "threshold": threshold},
        {"failed": count, "jobs": details},
    )


def check_stale_dats(now=None) -> dict:
    from apps.dats.models import DatFile

    now = now or timezone.now()
    stale_days = int(_setting("PRESERVARR_HEALTH_DAT_STALE_DAYS", 14))
    cutoff = now - timedelta(days=stale_days)
    stale = (
        DatFile.objects.filter(platform__managed=True)
        .filter(Q(checked_at__lt=cutoff) | Q(checked_at__isnull=True))
        .select_related("platform")
        .order_by("checked_at")
    )
    rows = list(stale[:20])
    if not rows:
        return _result(
            "dat",
            HealthStatus.Status.OK,
            _("Managed platform DAT files are up to date."),
            {"stale_days": stale_days},
        )
    details = [
        {
            "platform": row.platform.name,
            "checked_at": row.checked_at.isoformat()
            if row.checked_at
            else None,
        }
        for row in rows
    ]
    return _result(
        "dat",
        HealthStatus.Status.WARNING,
        _(
            "%(count)s managed platform DAT(s) have not been checked in "
            "%(days)s days."
        )
        % {"count": stale.count(), "days": stale_days},
        {"stale_days": stale_days, "platforms": details},
    )


def check_download_clients(now=None) -> dict:
    from apps.downloadclients.factory import test_connection
    from apps.downloadclients.models import DownloadClient

    clients = list(DownloadClient.objects.filter(enabled=True))
    if not clients:
        return _result(
            "download_client",
            HealthStatus.Status.OK,
            _("No download clients are configured."),
        )
    failures = []
    for client in clients:
        try:
            test_connection(client)
        except Exception as exc:  # noqa: BLE001 - health checks report errors
            failures.append(
                {"client": client.name, "error": str(exc)[:500]}
            )
    if not failures:
        return _result(
            "download_client",
            HealthStatus.Status.OK,
            _("All enabled download clients respond."),
        )
    status = (
        HealthStatus.Status.ERROR
        if len(failures) == len(clients)
        else HealthStatus.Status.WARNING
    )
    return _result(
        "download_client",
        status,
        _("%(count)s download client(s) could not be reached.")
        % {"count": len(failures)},
        {"failures": failures},
    )


def check_metadata_provider(now=None) -> dict:
    from apps.games.metadata import (
        metadata_provider_configured,
        test_metadata_provider,
    )

    if not metadata_provider_configured():
        return _result(
            "metadata",
            HealthStatus.Status.OK,
            _("The metadata provider is not configured."),
        )
    try:
        detail = test_metadata_provider()
    except Exception as exc:  # noqa: BLE001 - health checks report errors
        return _result(
            "metadata",
            HealthStatus.Status.WARNING,
            _("The metadata provider could not be reached: %(error)s")
            % {"error": str(exc)[:500]},
        )
    return _result(
        "metadata",
        HealthStatus.Status.OK,
        detail or _("The metadata provider responds."),
    )


def _indexer_url(indexer) -> tuple[str, dict] | None:
    from apps.indexers.models import Indexer

    headers = {
        "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        "Accept": "*/*",
    }
    base = (indexer.base_url or "").strip()
    if indexer.implementation == Indexer.Implementation.PROWLARR:
        return None  # handled through the Prowlarr API test
    if indexer.implementation == Indexer.Implementation.TORZNAB:
        if not base:
            return None
        endpoint = (
            base
            if base.endswith(("/api", "/torznab"))
            else f"{base}/api"
        )
        query = "t=search&q=test&limit=1"
        if indexer.api_key:
            query += f"&apikey={quote_plus(indexer.api_key)}"
        return f"{endpoint}?{query}", headers
    if indexer.implementation == Indexer.Implementation.RSS:
        return (base, headers) if base else None
    if indexer.implementation == Indexer.Implementation.HTML:
        template = (indexer.html_search_url or "").strip()
        if template:
            return urljoin(base, template.replace("{query}", "test")), headers
        return (base, headers) if base else None
    # Public services only have a meaningful endpoint when the user supplied
    # a custom base URL.
    return (base, headers) if base else None


def check_indexers(now=None) -> dict:
    from apps.indexers.models import Indexer
    from apps.indexers.prowlarr import test_connection

    indexers = list(Indexer.objects.filter(enabled=True))
    if not indexers:
        return _result(
            "indexer",
            HealthStatus.Status.OK,
            _("No indexers are enabled."),
        )
    timeout = int(_setting("PRESERVARR_HEALTH_TIMEOUT", 10))
    failures = []
    checked = 0
    for indexer in indexers:
        if indexer.implementation == Indexer.Implementation.PROWLARR:
            checked += 1
            try:
                test_connection(indexer.base_url, indexer.api_key)
            except Exception as exc:  # noqa: BLE001
                failures.append(
                    {"indexer": indexer.name, "error": str(exc)[:500]}
                )
            continue
        endpoint = _indexer_url(indexer)
        if endpoint is None:
            continue
        checked += 1
        url, headers = endpoint
        try:
            request = Request(url, headers=headers)
            with urlopen(request, timeout=timeout) as response:
                response.read(1)
        except HTTPError as exc:
            failures.append(
                {
                    "indexer": indexer.name,
                    "error": f"HTTP {exc.code}",
                }
            )
        except (URLError, OSError, ValueError) as exc:
            failures.append(
                {"indexer": indexer.name, "error": str(exc)[:500]}
            )
    if not checked:
        return _result(
            "indexer",
            HealthStatus.Status.OK,
            _("No indexers need an external connectivity check."),
        )
    if not failures:
        return _result(
            "indexer",
            HealthStatus.Status.OK,
            _("All reachable indexers respond."),
            {"checked": checked},
        )
    status = (
        HealthStatus.Status.ERROR
        if len(failures) == checked
        else HealthStatus.Status.WARNING
    )
    return _result(
        "indexer",
        status,
        _("%(count)s indexer(s) could not be reached.")
        % {"count": len(failures)},
        {"failures": failures, "checked": checked},
    )


def _recent_lock_count(now, window_hours: int) -> int:
    from apps.core.logs import log_files

    since = timezone.localtime(now) - timedelta(hours=window_hours)
    since = since.replace(tzinfo=None)
    count = 0
    for path in log_files():
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                lines = deque(handle, maxlen=20000)
        except OSError:
            continue
        for line in lines:
            match = _TIMESTAMP_RE.match(line)
            if not match:
                continue
            raw = match.group(1)
            for fmt in ("%Y-%m-%d %H:%M:%S,%f", "%Y-%m-%d %H:%M:%S"):
                try:
                    stamp = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
            else:
                continue
            if stamp < since:
                continue
            lowered = line.casefold()
            if "database is locked" in lowered or "database table is locked" in lowered:
                count += 1
    return count


def check_database(now=None) -> dict:
    now = now or timezone.now()
    slow_ms = int(_setting("PRESERVARR_HEALTH_DB_SLOW_MS", 2000))
    window_hours = int(
        _setting("PRESERVARR_HEALTH_DB_LOCK_WINDOW_HOURS", 24)
    )
    start = time.monotonic()
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    elapsed_ms = round((time.monotonic() - start) * 1000, 1)
    locks = _recent_lock_count(now, window_hours)

    problems = []
    if elapsed_ms > slow_ms:
        problems.append(
            _("The test query took %(elapsed)s ms (limit %(limit)s ms).")
            % {"elapsed": elapsed_ms, "limit": slow_ms}
        )
    if locks:
        problems.append(
            _("%(count)s database lock message(s) in the last %(hours)s hours.")
            % {"count": locks, "hours": window_hours}
        )
    if not problems:
        return _result(
            "database",
            HealthStatus.Status.OK,
            _("The database responds normally."),
            {"latency_ms": elapsed_ms, "locks": locks},
        )
    status = (
        HealthStatus.Status.ERROR
        if locks >= 5 or elapsed_ms > slow_ms * 2
        else HealthStatus.Status.WARNING
    )
    return _result(
        "database",
        status,
        " ".join(problems),
        {"latency_ms": elapsed_ms, "locks": locks},
    )


CHECKS = [
    ("disk", check_disk_space),
    ("jobs", check_job_failures),
    ("dat", check_stale_dats),
    ("download_client", check_download_clients),
    ("metadata", check_metadata_provider),
    ("indexer", check_indexers),
    ("database", check_database),
]


def _alert_recipient():
    User = get_user_model()
    return (
        User.objects.filter(is_active=True)
        .order_by("-is_superuser", "-is_staff", "pk")
        .first()
    )


def _send_notification(result: dict, recovered: bool = False) -> bool:
    recipient = _alert_recipient()
    if recipient is None:
        return False
    label = alert_label(result["check"])
    if recovered:
        title = _("Health recovered: %(check)s") % {"check": label}
        level = Notification.Level.SUCCESS
    else:
        title = _("Health alert: %(check)s") % {"check": label}
        level = (
            Notification.Level.ERROR
            if result["status"] == HealthStatus.Status.ERROR
            else Notification.Level.WARNING
        )
    from apps.core.tasks import notify

    notify(
        recipient,
        title,
        result.get("message", ""),
        level=level,
        url=reverse("core:health_status"),
        category=result["check"],
    )
    return True


def record_results(results: list[dict], now=None) -> int:
    now = now or timezone.now()
    repeat_hours = int(_setting("PRESERVARR_HEALTH_REPEAT_HOURS", 24))
    notifications = 0
    for result in results:
        check = result["check"]
        status = result["status"]
        entry, _created = HealthStatus.objects.get_or_create(
            key=check,
            defaults={"status": HealthStatus.Status.OK, "changed_at": now},
        )
        previous = entry.status
        if previous != status:
            entry.changed_at = now
        entry.status = status
        entry.message = result.get("message", "")
        entry.details = result.get("details", {})
        entry.checked_at = now
        should_notify = False
        recover = False
        if status != HealthStatus.Status.OK:
            repeat = timedelta(hours=repeat_hours)
            if (
                previous != status
                or entry.alerted_at is None
                or now - entry.alerted_at >= repeat
            ):
                should_notify = True
                entry.alerted_at = now
        elif previous != HealthStatus.Status.OK:
            recover = True
            entry.alerted_at = None
        entry.save()
        if should_notify:
            notifications += int(_send_notification(result))
        elif recover:
            notifications += int(_send_notification(result, recovered=True))
    return notifications


def run_health_checks(now=None) -> dict:
    """Run every check, persist the state and send transition alerts."""
    now = now or timezone.now()
    if not _setting("PRESERVARR_HEALTH_ENABLED", True):
        return {"enabled": False, "results": [], "notifications": 0}
    results = []
    for key, check in CHECKS:
        try:
            result = check(now)
        except Exception as exc:  # noqa: BLE001 - keep other checks running
            logger.exception("Health check %s failed", key)
            result = _result(
                key,
                HealthStatus.Status.ERROR,
                _("The check itself failed: %(error)s")
                % {"error": str(exc)[:500]},
            )
        results.append(result)
    sent = record_results(results, now)
    return {"enabled": True, "results": results, "notifications": sent}


def readiness_status() -> tuple[bool, dict]:
    """Check the dependencies required to serve requests."""
    import os

    checks: dict[str, object] = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = True
    except Exception as exc:  # pragma: no cover - database unavailable
        checks["database"] = False
        checks["database_error"] = str(exc)[:200]
    try:
        from django.core.cache import caches

        cache = caches["default"]
        key = "preservarr:readiness"
        cache.set(key, "ok", timeout=5)
        checks["cache"] = cache.get(key) == "ok"
    except Exception as exc:  # pragma: no cover - cache backend unavailable
        checks["cache"] = False
        checks["cache_error"] = str(exc)[:200]
    try:
        checks["data_dir"] = os.access(settings.DATA_DIR, os.W_OK)
    except OSError:  # pragma: no cover - defensive
        checks["data_dir"] = False
    ready = all(
        checks[name] for name in ("database", "cache", "data_dir")
    )
    return bool(ready), checks


def health_overview() -> dict:
    """Context for the health page."""
    entries = {entry.key: entry for entry in HealthStatus.objects.all()}
    rows = []
    counts = {
        HealthStatus.Status.OK: 0,
        HealthStatus.Status.WARNING: 0,
        HealthStatus.Status.ERROR: 0,
    }
    for key, _check in CHECKS:
        entry = entries.pop(key, None)
        status = entry.status if entry else ""
        if status in counts:
            counts[status] += 1
        rows.append(
            {
                "check": key,
                "label": alert_label(key),
                "status": status,
                "message": entry.message if entry else "",
                "details": entry.details if entry else {},
                "checked_at": entry.checked_at if entry else None,
                "changed_at": entry.changed_at if entry else None,
            }
        )
    for key, entry in entries.items():
        rows.append(
            {
                "check": key,
                "label": alert_label(key),
                "status": entry.status,
                "message": entry.message,
                "details": entry.details,
                "checked_at": entry.checked_at,
                "changed_at": entry.changed_at,
            }
        )
        counts[entry.status] = counts.get(entry.status, 0) + 1
    if counts[HealthStatus.Status.ERROR]:
        overall = HealthStatus.Status.ERROR
    elif counts[HealthStatus.Status.WARNING]:
        overall = HealthStatus.Status.WARNING
    elif counts[HealthStatus.Status.OK]:
        overall = HealthStatus.Status.OK
    else:
        overall = ""
    return {
        "rows": rows,
        "counts": counts,
        "overall": overall,
        "enabled": _setting("PRESERVARR_HEALTH_ENABLED", True),
        "disk_percent": _setting("PRESERVARR_HEALTH_DISK_PERCENT", 10),
        "disk_gb": _setting("PRESERVARR_HEALTH_DISK_GB", 5),
        "job_failures": _setting("PRESERVARR_HEALTH_JOB_FAILURES", 3),
        "job_window": _setting("PRESERVARR_HEALTH_JOB_WINDOW_HOURS", 24),
        "dat_stale_days": _setting("PRESERVARR_HEALTH_DAT_STALE_DAYS", 14),
        "repeat_hours": _setting("PRESERVARR_HEALTH_REPEAT_HOURS", 24),
        "db_slow_ms": _setting("PRESERVARR_HEALTH_DB_SLOW_MS", 2000),
        "db_lock_window": _setting(
            "PRESERVARR_HEALTH_DB_LOCK_WINDOW_HOURS", 24
        ),
        "timeout": _setting("PRESERVARR_HEALTH_TIMEOUT", 10),
        "alert_types": ALERT_TYPES,
    }
