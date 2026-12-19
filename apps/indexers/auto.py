"""Automatic release selection and grabbing."""

from __future__ import annotations

from dataclasses import dataclass

from apps.dats.mame_source import is_mame_platform
from apps.games.titles import normalize_loose_title
from apps.indexers.models import Indexer
from apps.indexers.platforms import platform_match
from apps.indexers.services import (
    Release,
    expected_size,
    size_is_plausible,
)
from apps.library.arcade import (
    arcade_missing_member_names,
    arcade_release_match,
    arcade_set_incomplete,
    release_supplies_missing_arcade,
)
from apps.library.parts import (
    missing_part_markers,
    release_part_value,
    release_supplies_missing_part,
)


def _target_name(value: str) -> str:
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def _torrent_hash(url: str) -> str:
    import re

    match = re.search(r"btih:([a-zA-Z0-9]+)", url or "")
    return match.group(1).lower() if match else ""


def score_release(
    game, release: Release, expected: int | None = None
) -> int:
    score = 0
    title = release.title.casefold()
    normalized = normalize_loose_title(release.title)
    game_normalized = normalize_loose_title(game.title)

    if normalized == game_normalized:
        score += 50
    elif game_normalized and game_normalized in normalized:
        score += 20

    region = game.get_region_display().casefold()
    if region and f"({region}" in title:
        score += 15

    path = normalize_loose_title(release.source_path)
    match = platform_match(game, release)
    if match > 0:
        score += 40
    elif match < 0:
        # Another console has a game with the same title. Never let it win
        # against a release that names the right platform.
        score -= 80
    if path:
        if "no intro" in path or "redump" in path:
            score += 15
        if "tosec" in path:
            score -= 5

    arcade = is_mame_platform(game.platform)
    if arcade:
        kind, member_name = arcade_release_match(game, release)
        if kind == "full":
            score += 50
        elif kind == "member":
            missing = set(arcade_missing_member_names(game))
            if member_name in missing:
                score += 60
            else:
                score += 10
    if expected is None:
        expected = expected_size(game)
    if not arcade and release.size and expected:
        ratio = release.size / expected
        if 0.4 <= ratio <= 1.5:
            score += 20
        elif ratio <= 2.5:
            score += 5
        else:
            score -= 60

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
    has_files = game.files.exists()
    arcade = is_mame_platform(game.platform)
    if arcade:
        files = list(game.files.all()) if has_files else []
        if files and not arcade_set_incomplete(game, files=files):
            return None
        missing_parts = (
            set(arcade_missing_member_names(game, files=files))
            if files
            else set()
        )
    else:
        files = []
        missing_parts = missing_part_markers(game) if has_files else set()
        if has_files and not missing_parts:
            return None
    # A confidently detected different platform, or an impossible size, is
    # never a valid automatic match. If every result is wrong, return nothing
    # instead of downloading the wrong console's game.
    expected = expected_size(game)
    candidates = [
        release
        for release in releases
        if platform_match(game, release) >= 0
        and size_is_plausible(game, release, expected)
    ]
    if arcade and files:
        candidates = [
            release
            for release in candidates
            if release_supplies_missing_arcade(
                game, release, missing_parts
            )
        ]
    elif missing_parts and candidates:
        allowed = [
            release
            for release in candidates
            if release_supplies_missing_part(release, missing_parts)
        ]
        marked = [
            release for release in allowed if release_part_value(release)
        ]
        candidates = marked or allowed
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda release: (
            -score_release(game, release, expected),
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

    has_files = game.files.exists()
    if is_mame_platform(game.platform):
        files = list(game.files.all()) if has_files else []
        incomplete = (
            arcade_set_incomplete(game, files=files) if files else False
        )
        supplies = (
            release_supplies_missing_arcade(game, release) if files else True
        )
        if has_files and (not incomplete or not supplies):
            return ReleaseDecision("already")
    else:
        missing_parts = (
            missing_part_markers(game) if has_files else set()
        )
        if has_files and (
            not missing_parts
            or not release_supplies_missing_part(release, missing_parts)
        ):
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
                protocol=DownloadClient.Protocol.TORRENT,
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
