"""Small in-process background jobs for long-running web actions.

Preservarr is a single-instance self-hosted app, so a daemon thread is enough
for cover updates: the request returns immediately and the user gets an
in-app notification when the work finishes.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.db import close_old_connections
from django.urls import reverse
from django.utils import timezone

from apps.core.models import BackgroundJob, Notification

logger = logging.getLogger(__name__)

STALE_JOB_HOURS = 6


def notify(
    user,
    title: str,
    message: str = "",
    *,
    level: str = Notification.Level.INFO,
    url: str = "",
) -> Notification | None:
    """Create a notification for ``user`` if there is a recipient."""
    if user is None:
        return None
    return Notification.objects.create(
        user=user,
        level=level,
        title=title,
        message=message,
        url=url,
    )


def _cover_result_message(result: dict) -> str:
    parts = []
    if result.get("updated"):
        parts.append(
            f"{result['updated']} cover"
            f"{'' if result['updated'] == 1 else 's'} added or repaired"
        )
    if result.get("broken"):
        parts.append(
            f"{result['broken']} broken cover"
            f"{'' if result['broken'] == 1 else 's'} removed"
        )
    if not parts:
        return "No missing or broken covers were found."
    return ", ".join(parts) + "."


def _run_cover_update(job_id: int) -> None:
    """Worker executed in a background thread."""
    close_old_connections()
    try:
        job = BackgroundJob.objects.select_related("platform", "user").get(
            pk=job_id
        )
        platform = job.platform
        if platform is None:
            job.status = BackgroundJob.Status.ERROR
            job.message = "The platform no longer exists."
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            return

        from apps.games.covers import update_platform_covers

        result = update_platform_covers(
            platform, only_missing=False, verify_existing=True
        )
        if result.get("error") == "unsupported":
            job.status = BackgroundJob.Status.ERROR
            job.message = f"No cover source is available for {platform.name}."
            level = Notification.Level.WARNING
        elif result.get("error") == "disabled":
            job.status = BackgroundJob.Status.ERROR
            job.message = "Cover downloads are disabled in Settings."
            level = Notification.Level.WARNING
        elif result.get("error"):
            job.status = BackgroundJob.Status.ERROR
            job.message = (
                f"Could not download covers for {platform.name}: "
                f"{result['error']}"
            )
            level = Notification.Level.ERROR
        else:
            job.status = BackgroundJob.Status.SUCCESS
            job.message = _cover_result_message(result)
            level = Notification.Level.SUCCESS

        job.data = result
        job.finished_at = timezone.now()
        job.save(
            update_fields=["status", "message", "data", "finished_at"]
        )
        notify(
            job.user,
            f"Cover update finished: {platform.name}",
            job.message,
            level=level,
            url=reverse("games:platform", args=[platform.pk]),
        )
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Cover update job %s failed", job_id)
        try:
            job = BackgroundJob.objects.get(pk=job_id)
            job.status = BackgroundJob.Status.ERROR
            job.message = f"Unexpected error: {exc}"
            job.finished_at = timezone.now()
            job.save(update_fields=["status", "message", "finished_at"])
            notify(
                job.user,
                "Cover update failed",
                job.message,
                level=Notification.Level.ERROR,
            )
        except Exception:
            logger.exception("Could not record failed job %s", job_id)
    finally:
        close_old_connections()


def running_cover_job(platform) -> BackgroundJob | None:
    """Return the active cover job for a platform, ignoring stale ones."""
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    return BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.COVERS,
        platform=platform,
        status=BackgroundJob.Status.RUNNING,
        created_at__gte=cutoff,
    ).first()


def _expire_stale_cover_jobs(platform) -> None:
    cutoff = timezone.now() - timedelta(hours=STALE_JOB_HOURS)
    stale = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.COVERS,
        platform=platform,
        status=BackgroundJob.Status.RUNNING,
        created_at__lt=cutoff,
    )
    for job in stale:
        job.status = BackgroundJob.Status.ERROR
        job.message = "The job was interrupted or timed out."
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "message", "finished_at"])
        notify(
            job.user,
            f"Cover update stopped: {platform.name}",
            job.message,
            level=Notification.Level.WARNING,
        )


def start_cover_update(platform, user) -> tuple[BackgroundJob, bool]:
    """Queue a cover update for the whole platform.

    Returns the job and whether it was newly started.  A second click while
    the same platform is running reuses the existing job.
    """
    _expire_stale_cover_jobs(platform)
    running = running_cover_job(platform)
    if running is not None:
        return running, False

    job = BackgroundJob.objects.create(
        kind=BackgroundJob.Kind.COVERS,
        platform=platform,
        user=user,
        message=f"Updating covers for {platform.name}…",
    )
    thread = threading.Thread(
        target=_run_cover_update,
        args=(job.pk,),
        name=f"preservarr-covers-{platform.pk}",
        daemon=True,
    )
    thread.start()
    return job, True
