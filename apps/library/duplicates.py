"""Preview and remove duplicate owned releases for a platform.

The catalogue filters keep only the preferred regional variant and game
version visible, but games that already have files on disk are never deleted
automatically. Over time a single catalogue game can also accumulate several
files (regional variants, revisions, exact duplicates) because every DAT
match resolves to the same family entry.

This module builds a file-level plan grouped by release family, chooses the
release preferred by the active 1G1R region priority and version grouping
rules, and proposes deleting the lower-priority files. A game whose files are
all removed is deleted from the catalogue; a game that keeps a preferred file
stays owned.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.games.models import Game
from apps.games.regions import (
    REGION_LABELS,
    VALID_REGIONS,
    effective_region_priority,
    one_game_one_rom_enabled,
)
from apps.games.titles import (
    TAG_RE,
    normalize_loose_title,
    normalize_release_title,
    release_group_key,
    variant_group_key,
    version_group_key,
    version_rank,
)
from apps.history.models import HistoryEvent
from apps.library.models import GameFile


def _region_code(value: str, fallback: str = Game.Region.OTHER) -> str:
    """Map a DAT region or tag to one of the catalogue region codes."""
    from apps.dats.game_sync import map_region

    raw = (value or "").strip().lower()
    if not raw:
        return fallback if fallback in VALID_REGIONS else Game.Region.OTHER
    if raw in VALID_REGIONS:
        return raw
    aliases = {
        "united states": "usa",
        "united kingdom": "europe",
        "great britain": "europe",
        "england": "europe",
        "pal": "europe",
        "ntsc": "usa",
        "canada": "other",
        "asia": "other",
        "china": "other",
        "taiwan": "other",
        "hong kong": "other",
        "netherlands": "other",
        "sweden": "other",
        "russia": "other",
        "denmark": "other",
        "norway": "other",
        "finland": "other",
        "portugal": "other",
        "poland": "other",
        "mexico": "other",
        "argentina": "other",
    }
    if raw in aliases:
        return aliases[raw]
    mapped = map_region(raw)
    if mapped in VALID_REGIONS:
        return mapped
    return fallback if fallback in VALID_REGIONS else Game.Region.OTHER


def _region_from_title(value: str) -> str:
    """Extract the first known regional tag from a release title."""
    for match in TAG_RE.finditer(value or ""):
        inner = match.group(0)[1:-1]
        for part in inner.split(","):
            token = part.strip().lower()
            if not token:
                continue
            if token in VALID_REGIONS:
                return token
            if token in {"usa", "united states"}:
                return Game.Region.USA
            if token in {"europe", "united kingdom", "great britain", "pal"}:
                return Game.Region.EUROPE
            if token in {"japan", "jp"}:
                return Game.Region.JAPAN
            if token in {"world"}:
                return Game.Region.WORLD
            if token in {"spain"}:
                return Game.Region.SPAIN
            if token in {"germany"}:
                return Game.Region.GERMANY
            if token in {"france"}:
                return Game.Region.FRANCE
            if token in {"italy"}:
                return Game.Region.ITALY
            if token in {"brazil"}:
                return Game.Region.BRAZIL
            if token in {"korea"}:
                return Game.Region.KOREA
            if token in {"australia"}:
                return Game.Region.AUSTRALIA
    return ""


def _region_label(code: str) -> str:
    label = REGION_LABELS.get(code)
    if label:
        return _(label)
    return code.replace("_", " ").title() if code else ""


def _disc_marker(value: str) -> str:
    from apps.library.folder_import import _disc_marker as marker

    return marker(value)


def _strip_extension(name: str) -> str:
    return Path(name or "").stem


def _release_source_name(game_file: GameFile) -> str:
    """File name that describes the release, not an internal archive track.

    CHD files verified with ``chdman`` store the internal CD track label
    (``Track 1``) in ``archive_member``. That label must never replace the
    real disc file name when grouping multi-disc sets.
    """
    extension = (
        game_file.extension or Path(game_file.file_name).suffix
    ).lower()
    if game_file.archive_member and extension in {".zip", ".7z"}:
        return game_file.archive_member
    return game_file.file_name


def _region_rank(priority: list[str], code: str) -> int:
    return priority.index(code) if code in priority else len(priority)


class _DatIndex:
    """Resolve indexed files to their DAT release metadata."""

    def __init__(self, platform):
        self.by_crc: dict[str, list[dict]] = {}
        self.by_name: dict[str, list[dict]] = {}
        dat_files = list(platform.dat_files.all())
        if not dat_files:
            return
        from apps.dats.models import DatGame
        from apps.dats.parsers import (
            clone_family_groups,
            normalize_clone_title,
        )
        from apps.dats.sync import _load_clone_mapping

        clone_maps = {
            dat_file.pk: _load_clone_mapping(platform, dat_file)
            for dat_file in dat_files
        }
        rows = (
            DatGame.objects.filter(dat__in=dat_files)
            .order_by("-dat__is_primary", "pk")
            .values(
                "id",
                "dat_id",
                "name",
                "rom_name",
                "crc",
                "region",
                "variant_group",
                "cloneof",
            )
        )
        entries: list[dict] = []
        for row in rows.iterator():
            name = row["name"] or ""
            mapping = clone_maps.get(row["dat_id"], {})
            entry = {
                "id": row["id"],
                "name": name,
                "rom_name": row["rom_name"] or "",
                "crc": (row["crc"] or "").upper(),
                "region": row["region"] or "",
                "variant_group": (
                    mapping.get(normalize_clone_title(name))
                    or row["variant_group"]
                    or ""
                ),
                "cloneof": row["cloneof"] or "",
            }
            entries.append(entry)
        explicit_groups = clone_family_groups(entries)
        for entry in entries:
            group = explicit_groups.get(entry["name"])
            if group:
                entry["variant_group"] = group
            if entry["crc"]:
                self.by_crc.setdefault(entry["crc"], []).append(entry)
            for value in (entry["name"], entry["rom_name"]):
                stem = _strip_extension(value)
                key = normalize_loose_title(stem)
                if key:
                    self.by_name.setdefault(key, []).append(entry)

    def match(self, game_file: GameFile, game: Game) -> dict | None:
        crc = (game_file.crc32 or "").strip().upper()
        candidates = self.by_crc.get(crc, []) if crc else []
        source_name = _release_source_name(game_file)
        if not candidates:
            key = normalize_loose_title(_strip_extension(source_name))
            candidates = self.by_name.get(key, []) if key else []
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        member = normalize_loose_title(_strip_extension(source_name))

        def score(entry):
            matches_name = normalize_loose_title(
                _strip_extension(entry["rom_name"] or entry["name"])
            ) == member or normalize_loose_title(entry["name"]) == member
            return (
                0 if entry["variant_group"] == (game.variant_group or "") else 1,
                0 if matches_name else 1,
            )

        return min(candidates, key=score)


def _family_key(meta: dict, *, regions: bool, versions: bool) -> str | None:
    if regions and versions:
        return release_group_key(meta["variant_group"], meta["name"])
    if regions:
        return variant_group_key(meta["variant_group"], meta["name"])
    if versions:
        return version_group_key(meta["name"])
    return None


def _remove_file(game_file: GameFile) -> None:
    """Delete one indexed file, refusing paths outside its root folder."""
    root = Path(game_file.root.path).resolve()
    target = game_file.full_path.resolve()
    if not target.is_relative_to(root):
        raise ValueError("The file is outside its root folder.")
    target.unlink(missing_ok=True)


def _file_payload(game_file: GameFile) -> dict:
    size = int(game_file.size_bytes or 0)
    return {
        "id": game_file.pk,
        "name": game_file.file_name,
        "relative_path": game_file.relative_path,
        "path": str(Path(game_file.root.path) / game_file.relative_path),
        "size_bytes": size,
    }


def _build_candidates(
    platform, *, regions: bool, versions: bool, priority: list[str]
) -> list[dict]:
    files = list(
        GameFile.objects.filter(game__platform=platform)
        .exclude(game__isnull=True)
        .select_related("game", "root")
        .order_by("game_id", "relative_path", "pk")
    )
    if not files:
        return []
    dat_index = _DatIndex(platform)
    metas: list[dict] = []
    for game_file in files:
        game = game_file.game
        entry = dat_index.match(game_file, game)
        member = _release_source_name(game_file)
        file_title = _strip_extension(member)
        if entry is not None:
            name = entry["name"] or entry["rom_name"] or file_title
            variant_group = (
                entry["variant_group"] or game.variant_group or ""
            )
            region = _region_from_title(name) or _region_code(
                entry["region"], game.region or Game.Region.OTHER
            )
            name_mismatch = 0 if (
                normalize_loose_title(file_title)
                == normalize_loose_title(name)
            ) else 1
        else:
            name = file_title
            variant_group = game.variant_group or ""
            region = _region_from_title(file_title) or _region_code(
                game.region or Game.Region.OTHER
            )
            name_mismatch = 0
        rank = version_rank(name)
        meta = {
            "file": game_file,
            "game": game,
            "name": name,
            "variant_group": variant_group,
            "region": region,
            "region_rank": _region_rank(priority, region),
            "version_rank": rank,
            "name_mismatch": name_mismatch,
        }
        meta["family_key"] = _family_key(
            meta, regions=regions, versions=versions
        )
        meta["candidate_key"] = _candidate_key(meta, versions=versions)
        metas.append(meta)
    return metas


_PART_WORDS_RE = re.compile(r"\b(?:side|part|disc|disk|tape)\s+[a-z0-9]+\b")


def _candidate_key(meta: dict, *, versions: bool) -> tuple:
    """Identity of one release; discs/sides of the same release stay together."""
    marker = (
        _disc_marker(meta["file"].file_name)
        or _disc_marker(meta["file"].archive_member)
        or _disc_marker(meta["name"])
    )
    if not marker:
        return ("file", meta["file"].pk)
    rank = meta["version_rank"]
    release_title = _PART_WORDS_RE.sub(
        " ", normalize_release_title(meta["name"])
    ).strip()
    return (
        "discs",
        release_title,
        meta["region"],
        rank[0],
        rank[1],
        rank[2],
    )


def _pick_key(meta: dict, *, versions: bool) -> tuple:
    """Sort key for candidate releases (lower is better)."""
    rank = meta["version_rank"]
    if versions:
        quality = (rank[0], rank[1], rank[2])
        rank_part = (*quality, meta["region_rank"])
    else:
        rank_part = (meta["region_rank"], rank[0], rank[1], rank[2])
    return (
        *rank_part,
        meta["name_mismatch"],
        meta["name"].casefold(),
        meta["file"].file_name.casefold(),
        meta["file"].pk,
    )


def build_duplicate_plan(platform) -> dict:
    """Return the duplicate files/games that would be removed for a platform."""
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

    metas = _build_candidates(
        platform, regions=regions, versions=versions, priority=priority
    )
    if not metas:
        return empty

    # Group files that share a release family. Files linked to the same
    # catalogue game always belong to the same family: the catalogue already
    # collapsed their regional/version variants into one Game row.
    parent = list(range(len(metas)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first, second):
        root_a, root_b = find(first), find(second)
        if root_a != root_b:
            parent[root_b] = root_a

    by_key: dict[str, int] = {}
    by_game: dict[int, int] = {}
    for index, meta in enumerate(metas):
        key = meta["family_key"]
        if key:
            if key in by_key:
                union(index, by_key[key])
            else:
                by_key[key] = index
        game_id = meta["game"].pk
        game_index = by_game.get(game_id)
        if game_index is None:
            by_game[game_id] = index
            continue
        first_group = metas[game_index]["variant_group"]
        other_group = meta["variant_group"]
        # A stale catalogue link must not merge two explicitly different
        # clone families; only fall back to the Game row when the DAT has no
        # clone group to distinguish them.
        if not (first_group and other_group and first_group != other_group):
            union(index, game_index)

    families: dict[int, list[dict]] = {}
    for index, meta in enumerate(metas):
        families.setdefault(find(index), []).append(meta)

    items = []
    for family in families.values():
        candidates: dict[tuple, list[dict]] = {}
        for meta in family:
            candidates.setdefault(meta["candidate_key"], []).append(meta)
        if len(candidates) < 2:
            continue
        ordered = sorted(
            candidates.values(),
            key=lambda member: min(
                _pick_key(meta, versions=versions) for meta in member
            ),
        )
        keeper_meta = min(
            ordered[0],
            key=lambda meta: _pick_key(meta, versions=versions),
        )
        keeper_game = keeper_meta["game"]
        for member in ordered[1:]:
            files = sorted(
                (meta["file"] for meta in member),
                key=lambda game_file: (game_file.relative_path, game_file.pk),
            )
            total = sum(int(game_file.size_bytes or 0) for game_file in files)
            representative = min(
                member,
                key=lambda meta: _pick_key(meta, versions=versions),
            )
            duplicate_game = representative["game"]
            items.append(
                {
                    "id": duplicate_game.pk,
                    "game_id": duplicate_game.pk,
                    "title": representative["name"],
                    "region": _region_label(representative["region"]),
                    "keeper": {
                        "id": keeper_game.pk,
                        "game_id": keeper_game.pk,
                        "title": keeper_meta["name"],
                        "region": _region_label(keeper_meta["region"]),
                    },
                    "files": [_file_payload(game_file) for game_file in files],
                    "file_count": len(files),
                    "size_bytes": total,
                }
            )

    items.sort(
        key=lambda item: (
            item["keeper"]["title"].casefold(),
            item["title"].casefold(),
            item["id"],
            item["files"][0]["relative_path"].casefold(),
        )
    )
    counts = {
        "games": len(items),
        "files": sum(item["file_count"] for item in items),
        "bytes": sum(item["size_bytes"] for item in items),
    }
    return {"platform": platform.name, "counts": counts, "items": items}


def iter_duplicate_plan_cleanup(platform):
    """Yield progress events while deleting duplicate files and games."""
    from apps.games.cache import invalidate_catalogue_cache
    from apps.games.covers import delete_cover_file

    plan = build_duplicate_plan(platform)
    total_files = int(plan["counts"]["files"])
    total_releases = int(plan["counts"]["games"])
    yield {
        "event": "start",
        "total_files": total_files,
        "total_releases": total_releases,
        "total_bytes": int(plan["counts"]["bytes"]),
    }

    processed = 0
    deleted_games = 0
    deleted_releases = 0
    deleted_files = 0
    bytes_freed = 0
    failed = 0
    errors = []
    touched_games: set[int] = set()
    for item in plan["items"]:
        release_deleted = False
        for file_info in item["files"]:
            processed += 1
            game_file = (
                GameFile.objects.filter(
                    pk=file_info["id"], game__platform=platform
                )
                .select_related("root", "game")
                .first()
            )
            if game_file is None:
                yield {
                    "event": "progress",
                    "done": processed,
                    "total": total_files,
                    "deleted": deleted_files,
                    "failed": failed,
                    "file": file_info.get("name", ""),
                }
                continue
            touched_games.add(game_file.game_id)
            file_name = game_file.file_name
            try:
                _remove_file(game_file)
            except (OSError, ValueError) as exc:
                failed += 1
                errors.append(f"{file_name}: {exc}")
                yield {
                    "event": "progress",
                    "done": processed,
                    "total": total_files,
                    "deleted": deleted_files,
                    "failed": failed,
                    "file": file_name,
                    "error": str(exc),
                }
                continue
            size = int(game_file.size_bytes or 0)
            game_file.delete()
            deleted_files += 1
            bytes_freed += size
            release_deleted = True
            yield {
                "event": "progress",
                "done": processed,
                "total": total_files,
                "deleted": deleted_files,
                "failed": failed,
                "file": file_name,
            }
        if release_deleted:
            deleted_releases += 1

    if touched_games:
        remaining = set(
            GameFile.objects.filter(game_id__in=touched_games)
            .values_list("game_id", flat=True)
            .distinct()
        )
        empty_games = list(
            Game.objects.filter(pk__in=touched_games - remaining)
            .select_related("platform")
        )
        for game in empty_games:
            if game.cover_path:
                delete_cover_file(game.cover_path)
            game.delete()
            deleted_games += 1

    if deleted_releases or deleted_files:
        invalidate_catalogue_cache()
        HistoryEvent.objects.create(
            event_type=HistoryEvent.EventType.DELETED,
            source="duplicate_cleanup",
            message=ngettext(
                "Removed %(releases)s duplicate release and %(files)s file "
                "on %(platform)s.",
                "Removed %(releases)s duplicate releases and %(files)s files "
                "on %(platform)s.",
                deleted_releases or deleted_files,
            )
            % {
                "releases": deleted_releases,
                "files": deleted_files,
                "platform": platform.name,
            },
            data={
                "platform_id": platform.pk,
                "releases": deleted_releases,
                "games": deleted_games,
                "files": deleted_files,
                "bytes": bytes_freed,
                "failed": failed,
            },
        )
    yield {
        "event": "done",
        "deleted_releases": deleted_releases,
        "deleted_games": deleted_games,
        "deleted_files": deleted_files,
        "bytes_freed": bytes_freed,
        "failed": failed,
        "errors": errors,
    }


def apply_duplicate_plan(platform) -> dict:
    """Delete the duplicate files and catalogue entries of a platform."""
    result = {
        "deleted_releases": 0,
        "deleted_games": 0,
        "deleted_files": 0,
        "bytes_freed": 0,
        "failed": 0,
        "errors": [],
    }
    for event in iter_duplicate_plan_cleanup(platform):
        if event.get("event") == "done":
            result = {
                key: value for key, value in event.items() if key != "event"
            }
    return result


__all__ = [
    "apply_duplicate_plan",
    "build_duplicate_plan",
    "iter_duplicate_plan_cleanup",
]
