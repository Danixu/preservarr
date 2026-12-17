"""Preview and remove duplicate owned releases for a platform.

The catalogue filters keep only the preferred regional variant and game
version visible, but games that already have files on disk are never deleted
automatically. This module finds owned games that share a release family and
proposes deleting the lower-priority duplicates, keeping the same release the
active 1G1R and version filters prefer.
"""

from __future__ import annotations

from pathlib import Path

from django.db.models import Count
from django.utils.translation import ngettext

from apps.games.models import Game
from apps.games.regions import (
    effective_region_priority,
    one_game_one_rom_enabled,
)
from apps.games.titles import (
    release_group_key,
    variant_group_key,
    version_group_key,
    version_rank,
)
from apps.history.models import HistoryEvent
from apps.library.models import GameFile


def _group_key(platform, game, *, regions: bool, versions: bool) -> str | None:
    if regions and versions:
        return release_group_key(game.variant_group, game.title)
    if regions:
        return variant_group_key(game.variant_group, game.title)
    if versions:
        return version_group_key(game.title)
    return None


def _remove_file(game_file: GameFile) -> None:
    """Delete one indexed file, refusing paths outside its root folder."""
    root = Path(game_file.root.path).resolve()
    target = game_file.full_path.resolve()
    if target != root and root not in target.parents:
        raise ValueError("The file is outside its root folder.")
    target.unlink(missing_ok=True)


def build_duplicate_plan(platform) -> dict:
    """Return the owned duplicate games and files that would be removed."""
    priority = effective_region_priority(platform)
    regions = (
        bool(getattr(platform, "group_variants", True))
        and one_game_one_rom_enabled()
        and bool(priority)
    )
    versions = bool(getattr(platform, "group_game_versions", False))
    empty = {
        "platform": platform.name,
        "counts": {"games": 0, "files": 0, "bytes": 0},
        "items": [],
    }
    if not regions and not versions:
        return empty

    games = list(
        Game.objects.filter(platform=platform)
        .annotate(file_count=Count("files"))
        .filter(file_count__gt=0)
        .order_by("sort_title", "title", "pk")
    )
    if not games:
        return empty

    def region_rank(game) -> int:
        region = (game.region or "").lower()
        if region in priority:
            return priority.index(region)
        return len(priority)

    def keeper_key(game):
        parts = []
        if versions:
            # Version grouping prefers a final release, then the highest
            # revision/prototype and the cleanest dump; region priority breaks
            # ties between equivalent builds.
            parts.extend(version_rank(game.title)[:3])
        if regions:
            parts.append(region_rank(game))
        parts.extend((game.sort_title or game.title.casefold(), game.pk))
        return tuple(parts)

    grouped: dict[str, list[Game]] = {}
    for game in games:
        key = _group_key(
            platform, game, regions=regions, versions=versions
        )
        if key is not None:
            grouped.setdefault(key, []).append(game)

    files_by_game: dict[int, list[GameFile]] = {}
    game_ids = [game.pk for group in grouped.values() if len(group) > 1 for game in group]
    if not game_ids:
        return empty
    for game_file in (
        GameFile.objects.filter(game_id__in=game_ids)
        .select_related("root")
        .order_by("relative_path", "pk")
    ):
        files_by_game.setdefault(game_file.game_id, []).append(game_file)

    items = []
    for group in grouped.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=keeper_key)
        keeper = ordered[0]
        for duplicate in ordered[1:]:
            files = []
            total = 0
            for game_file in files_by_game.get(duplicate.pk, []):
                size = int(game_file.size_bytes or 0)
                total += size
                files.append(
                    {
                        "id": game_file.pk,
                        "name": game_file.file_name,
                        "relative_path": game_file.relative_path,
                        "path": str(
                            Path(game_file.root.path) / game_file.relative_path
                        ),
                        "size_bytes": size,
                    }
                )
            items.append(
                {
                    "id": duplicate.pk,
                    "title": duplicate.title,
                    "region": duplicate.get_region_display(),
                    "keeper": {
                        "id": keeper.pk,
                        "title": keeper.title,
                        "region": keeper.get_region_display(),
                    },
                    "files": files,
                    "file_count": len(files),
                    "size_bytes": total,
                }
            )

    items.sort(
        key=lambda item: (
            item["keeper"]["title"].casefold(),
            item["title"].casefold(),
            item["id"],
        )
    )
    counts = {
        "games": len(items),
        "files": sum(item["file_count"] for item in items),
        "bytes": sum(item["size_bytes"] for item in items),
    }
    return {"platform": platform.name, "counts": counts, "items": items}


def apply_duplicate_plan(platform) -> dict:
    """Delete the files and catalogue entries of duplicate owned games."""
    from apps.games.cache import invalidate_catalogue_cache

    plan = build_duplicate_plan(platform)
    deleted_games = 0
    deleted_files = 0
    bytes_freed = 0
    failed = 0
    errors = []
    for item in plan["items"]:
        game = Game.objects.filter(
            pk=item["id"], platform=platform
        ).first()
        if game is None:
            continue
        files = list(
            GameFile.objects.filter(game=game)
            .select_related("root")
            .order_by("relative_path", "pk")
        )
        if not files:
            continue
        game_failed = False
        for game_file in files:
            try:
                _remove_file(game_file)
            except (OSError, ValueError) as exc:
                game_failed = True
                failed += 1
                errors.append(f"{game_file.file_name}: {exc}")
                continue
            size = int(game_file.size_bytes or 0)
            game_file.delete()
            deleted_files += 1
            bytes_freed += size
        if not game_failed:
            game.delete()
            deleted_games += 1

    if deleted_games or deleted_files:
        invalidate_catalogue_cache()
        HistoryEvent.objects.create(
            event_type=HistoryEvent.EventType.DELETED,
            source="duplicate_cleanup",
            message=ngettext(
                "Removed %(games)s duplicate game and %(files)s file on "
                "%(platform)s.",
                "Removed %(games)s duplicate games and %(files)s files on "
                "%(platform)s.",
                deleted_games or deleted_files,
            )
            % {
                "games": deleted_games,
                "files": deleted_files,
                "platform": platform.name,
            },
            data={
                "platform_id": platform.pk,
                "games": deleted_games,
                "files": deleted_files,
                "bytes": bytes_freed,
                "failed": failed,
            },
        )
    return {
        "deleted_games": deleted_games,
        "deleted_files": deleted_files,
        "bytes_freed": bytes_freed,
        "failed": failed,
        "errors": errors,
    }


__all__ = ["apply_duplicate_plan", "build_duplicate_plan"]
