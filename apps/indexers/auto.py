"""Automatic release selection and grabbing."""

from __future__ import annotations

from dataclasses import dataclass

from apps.dats.models import DatGame
from apps.indexers.models import Indexer
from apps.indexers.services import Release
from apps.library.services import normalize_title


def _target_name(value: str) -> str:
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def _torrent_hash(url: str) -> str:
    import re

    match = re.search(r"btih:([a-zA-Z0-9]+)", url or "")
    return match.group(1).lower() if match else ""


def _expected_size(game) -> int | None:
    dat_file = getattr(game.platform, "dat_file", None)
    if dat_file is None:
        return None
    target = normalize_title(game.title)
    sizes = [
        size
        for name, size in DatGame.objects.filter(
            dat=dat_file, name__istartswith=game.title
        ).values_list("name", "size")[:500]
        if size and normalize_title(name) == target
    ]
    return sum(sizes) if sizes else None


def score_release(game, release: Release) -> int:
    score = 0
    title = release.title.casefold()
    normalized = normalize_title(release.title)
    game_normalized = normalize_title(game.title)

    if normalized == game_normalized:
        score += 50
    elif game_normalized and game_normalized in normalized:
        score += 20

    region = game.get_region_display().casefold()
    if region and f"({region}" in title:
        score += 15

    path = normalize_title(release.source_path)
    if path:
        platform_name = normalize_title(game.platform.name)
        dat_name = normalize_title(
            getattr(getattr(game.platform, "dat_file", None), "name", "")
        )
        if (platform_name and platform_name in path) or (
            dat_name and dat_name in path
        ):
            score += 40
        if "no intro" in path or "redump" in path:
            score += 15
        if "tosec" in path:
            score -= 5

    expected = _expected_size(game)
    if release.size and expected:
        ratio = release.size / expected
        if 0.4 <= ratio <= 1.2:
            score += 15
        elif ratio <= 2:
            score += 5
        else:
            score -= 25

    game_title = game.title.casefold()
    for tag in (
        "hack",
        "proto",
        "beta",
        "demo",
        "unl",
        "pirate",
        "translation",
        "aftermarket",
    ):
        if tag in title and tag not in game_title:
            score -= 30
    return score


def choose_best_release(game, releases: list[Release]) -> Release | None:
    if not releases:
        return None
    return min(
        releases,
        key=lambda release: (
            -score_release(game, release),
            release.size or 10**18,
        ),
    )


@dataclass(frozen=True)
class ReleaseDecision:
    status: str
    client: object | None = None
    reuse: bool = False
    active_job: object | None = None


def verify_release(game, release: Release) -> ReleaseDecision:
    """Common torrent/release verifier for every selection path."""
    from apps.core.models import BackgroundJob
    from apps.downloadclients.models import DownloadClient, DownloadItem

    if game.files.exists():
        return ReleaseDecision("already")

    torrent_hash = _torrent_hash(release.url)
    target = _target_name(release.filename or release.title)
    existing = DownloadItem.objects.filter(game=game).exclude(
        status=DownloadItem.Status.FAILED
    )
    for item in existing:
        if _target_name(item.target_file or item.title) == target:
            return ReleaseDecision("queued")

    if release.protocol == Indexer.Protocol.TORRENT:
        client = (
            DownloadClient.objects.filter(
                enabled=True,
                implementation=DownloadClient.Implementation.QBITTORRENT,
            )
            .order_by("priority", "name")
            .first()
        )
        if client is None:
            return ReleaseDecision("no_client")
        # The same torrent may already be used by another game. Reuse it
        # instead of asking qBittorrent to add a duplicate.
        reuse = bool(
            torrent_hash
            and DownloadItem.objects.filter(
                external_id__iexact=torrent_hash
            )
            .exclude(status=DownloadItem.Status.FAILED)
            .exists()
        )
        return ReleaseDecision("torrent", client=client, reuse=reuse)

    active = BackgroundJob.objects.filter(
        kind=BackgroundJob.Kind.DOWNLOAD,
        platform=game.platform,
        status__in=[
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        ],
        data__game_id=game.pk,
    ).first()
    if active is not None:
        return ReleaseDecision("direct_running", active_job=active)
    return ReleaseDecision("direct")


def queue_release_download(
    game,
    release: Release,
    user,
    *,
    defer_torrents: bool = False,
    defer_directs: bool = False,
):
    """Queue a release after the common verification step.

    When ``defer_torrents`` is true a torrent only creates its queue item and
    the returned object is that item. The caller can batch multiple items into
    a single preparation job instead of creating one job per game. Likewise,
    ``defer_directs`` leaves direct releases for a shared batch job.
    """
    from apps.core.tasks import start_game_download, start_torrent_download

    decision = verify_release(game, release)
    if decision.status == "already":
        return None, "already"
    if decision.status == "queued":
        return None, "queued"
    if decision.status == "no_client":
        return None, "no_client"
    if decision.status == "direct_running":
        return decision.active_job, "direct_running"
    if decision.status == "direct":
        if defer_directs:
            return None, "direct"
        job, _started = start_game_download(game, release, user)
        return job, "direct"

    job, item = start_torrent_download(
        game,
        release,
        decision.client,
        user,
        reuse=decision.reuse,
        defer=defer_torrents,
    )
    return (
        item if defer_torrents else job,
        "torrent_reuse" if decision.reuse else "torrent_new",
    )


def grab_release(game, release: Release, user):
    """Backward-compatible alias for the shared queue entry point."""
    return queue_release_download(game, release, user)


__all__ = [
    "ReleaseDecision",
    "choose_best_release",
    "grab_release",
    "queue_release_download",
    "score_release",
    "verify_release",
]
