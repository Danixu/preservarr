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

import hashlib
import zipfile
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.dats.index import DatIndex
from apps.dats.mame_source import is_mame_platform
from apps.games.models import Game
from apps.games.regions import (
    REGION_LABELS,
    effective_region_priority,
    one_game_one_rom_enabled,
    region_code,
    region_from_title,
)
from apps.games.titles import (
    normalize_exact_title,
    normalize_loose_title,
    normalize_release_title,
    release_group_key,
    release_part_marker,
    variant_group_key,
    version_group_key,
    version_rank,
)
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, IgnoredDuplicate
from apps.library.parts import release_source_name


def _region_label(code: str) -> str:
    label = REGION_LABELS.get(code)
    if label:
        return _(label)
    return code.replace("_", " ").title() if code else ""


def _strip_extension(name: str) -> str:
    return Path(name or "").stem


def _region_rank(priority: list[str], code: str) -> int:
    return priority.index(code) if code in priority else len(priority)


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
    dat_index = DatIndex.for_platform(platform)
    metas: list[dict] = []
    for game_file in files:
        game = game_file.game
        member = release_source_name(game_file)
        file_format = (
            game_file.extension or Path(game_file.file_name).suffix
        ).lower()
        entry = dat_index.match_file(
            crc=(game_file.crc32 or "").strip().upper(),
            source_name=member,
            variant_group=game.variant_group or "",
            game_title=game.title,
            extension=file_format,
        )
        file_title = _strip_extension(member)
        if entry is not None:
            name = entry.name or entry.rom_name or file_title
            variant_group = (
                entry.variant_group or game.variant_group or ""
            )
            region = region_from_title(name) or region_code(
                entry.region, game.region or Game.Region.OTHER
            )
            name_mismatch = 0 if (
                normalize_loose_title(file_title)
                == normalize_loose_title(name)
            ) else 1
            entry_key = (
                entry.pk,
                entry.dat_id,
                entry.name,
                entry.rom_name,
                entry.crc,
            )
        else:
            name = file_title
            variant_group = game.variant_group or ""
            region = region_from_title(file_title) or region_code(
                game.region or Game.Region.OTHER
            )
            name_mismatch = 0
            entry_key = None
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
            "format": file_format,
            "entry_key": entry_key,
        }
        meta["family_key"] = _family_key(
            meta, regions=regions, versions=versions
        )
        meta["candidate_key"] = _candidate_key(meta, versions=versions)
        metas.append(meta)
    return metas


def _meta_part_marker(meta: dict) -> str:
    return (
        release_part_marker(meta["file"].file_name)
        or release_part_marker(meta["file"].archive_member)
        or release_part_marker(meta["name"])
    )


def _candidate_key(meta: dict, *, versions: bool) -> tuple:
    """Identity of one release; all files of the same release stay together."""
    rank = meta["version_rank"]
    return (
        "release",
        normalize_release_title(meta["name"]),
        meta["region"],
        rank[0],
        rank[1],
        rank[2],
    )


def _meta_file_role(meta: dict) -> tuple:
    """Identity of one file inside its release (part, DAT ROM or filename)."""
    marker = _meta_part_marker(meta)
    file_format = meta.get("format") or ""
    if marker:
        return ("part", marker, file_format)
    entry_key = meta.get("entry_key")
    if entry_key is not None:
        return ("entry", entry_key, file_format)
    return (
        "file",
        normalize_exact_title(meta["file"].file_name),
        file_format,
    )


def _duplicate_part_copies(member: list[dict], *, versions: bool) -> list[dict]:
    """Extra files that repeat the same part/file inside one release."""
    groups: dict[tuple, list[dict]] = {}
    for meta in member:
        key = _meta_file_role(meta)
        groups.setdefault(key, []).append(meta)
    extras: list[dict] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        keeper = min(group, key=lambda meta: _pick_key(meta, versions=versions))
        extras.extend(meta for meta in group if meta is not keeper)
    return extras


def _duplicate_item(keeper_meta: dict, member: list[dict], *, versions: bool) -> dict:
    files = sorted(
        (meta["file"] for meta in member),
        key=lambda game_file: (game_file.relative_path, game_file.pk),
    )
    total = sum(int(game_file.size_bytes or 0) for game_file in files)
    representative = min(
        member, key=lambda meta: _pick_key(meta, versions=versions)
    )
    duplicate_game = representative["game"]
    keeper_game = keeper_meta["game"]
    return {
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


def _pick_key(meta: dict, *, versions: bool) -> tuple:
    """Sort key for candidate releases (lower is better).

    Region priority always comes first, matching 1G1R. Version quality is the
    next tie-breaker inside the preferred region.
    """
    rank = meta["version_rank"]
    return (
        meta["region_rank"],
        rank[0],
        rank[1],
        rank[2],
        meta["name_mismatch"],
        meta["name"].casefold(),
        meta["file"].file_name.casefold(),
        meta["file"].pk,
    )


def _item_key(item: dict) -> str:
    """Stable identity for one duplicate cleanup suggestion."""
    games = sorted(
        [
            int(item.get("game_id") or 0),
            int(item["keeper"].get("game_id") or 0),
        ]
    )
    titles = sorted(
        [
            (item.get("title") or "").strip().casefold(),
            (item["keeper"].get("title") or "").strip().casefold(),
        ]
    )
    raw = "\x1f".join(str(value) for value in (*games, *titles))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _arcade_file_fingerprint(game_file: GameFile):
    """Exact set identity of one Arcade archive/file copy.

    The stored ``crc32`` for an Arcade ZIP is the CRC of one ROM member, not
    of the archive itself, so two different sets could share it. For a ZIP,
    fingerprint every member by name, size and CRC so recompressed copies of
    the same set are still exact duplicates. Other files fall back to a hash
    of their bytes, then to the stored hashes when the file is unavailable.
    """
    try:
        path = game_file.full_path
        if path.is_file():
            if path.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(path) as archive:
                        members = [
                            (
                                info.filename,
                                info.file_size,
                                f"{info.CRC & 0xFFFFFFFF:08X}",
                            )
                            for info in archive.infolist()
                            if not info.is_dir()
                        ]
                except (OSError, zipfile.BadZipFile):
                    members = []
                if members:
                    members.sort()
                    raw = "\x1f".join(
                        f"{name}\x1e{size}\x1e{crc}"
                        for name, size, crc in members
                    )
                    return (
                        "zip-members",
                        hashlib.sha1(raw.encode("utf-8")).hexdigest().upper(),
                        len(members),
                    )
            digest = hashlib.sha1()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            return (
                "file-sha1",
                digest.hexdigest().upper(),
                int(path.stat().st_size),
            )
    except OSError:
        pass
    size = int(game_file.size_bytes or 0)
    crc = (game_file.crc32 or "").strip().upper()
    if crc:
        return ("crc32", crc, size)
    md5 = (game_file.md5 or "").strip().upper()
    if md5:
        return ("md5", md5, size)
    sha1 = (game_file.sha1 or "").strip().upper()
    if sha1:
        return ("sha1", sha1, size)
    return None


def _arcade_duplicate_items(platform) -> list[dict]:
    """Arcade duplicates are only exact copies of the same set/file.

    Clones and different sets are never merged or suggested for deletion,
    even when their descriptions or filenames look similar.
    """
    files = list(
        GameFile.objects.filter(game__platform=platform)
        .exclude(game__isnull=True)
        .select_related("game", "root")
        .order_by("game_id", "relative_path", "pk")
    )
    groups: dict[tuple, list[GameFile]] = {}
    for game_file in files:
        fingerprint = _arcade_file_fingerprint(game_file)
        if fingerprint is None:
            continue
        key = (game_file.game_id, fingerprint)
        groups.setdefault(key, []).append(game_file)

    items = []
    for group in groups.values():
        if len(group) < 2:
            continue
        keeper = min(
            group,
            key=lambda game_file: (
                not bool(game_file.is_primary),
                len(game_file.relative_path),
                game_file.relative_path.casefold(),
                game_file.pk,
            ),
        )
        extras = [game_file for game_file in group if game_file is not keeper]
        if not extras:
            continue
        game = keeper.game
        title = game.title
        region_label = game.get_region_display()
        items.append(
            {
                "id": game.pk,
                "game_id": game.pk,
                "title": title,
                "region": region_label,
                "keeper": {
                    "id": keeper.pk,
                    "game_id": game.pk,
                    "title": title,
                    "region": region_label,
                },
                "files": [_file_payload(game_file) for game_file in extras],
                "file_count": len(extras),
                "size_bytes": sum(
                    int(game_file.size_bytes or 0) for game_file in extras
                ),
            }
        )
    return items


def _finish_duplicate_plan(platform, items: list[dict]) -> dict:
    ignored_keys = set(
        IgnoredDuplicate.objects.filter(platform=platform).values_list(
            "key", flat=True
        )
    )
    for item in items:
        item["key"] = _item_key(item)
    items = [item for item in items if item["key"] not in ignored_keys]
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
    if is_mame_platform(platform):
        return _finish_duplicate_plan(
            platform, _arcade_duplicate_items(platform)
        )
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
        ordered = sorted(
            candidates.values(),
            key=lambda member: min(
                _pick_key(meta, versions=versions) for meta in member
            ),
        )
        keeper_member = ordered[0]
        keeper_meta = min(
            keeper_member,
            key=lambda meta: _pick_key(meta, versions=versions),
        )
        for member in ordered[1:]:
            items.append(
                _duplicate_item(keeper_meta, member, versions=versions)
            )
        copies = _duplicate_part_copies(keeper_member, versions=versions)
        if copies:
            items.append(
                _duplicate_item(keeper_meta, copies, versions=versions)
            )

    return _finish_duplicate_plan(platform, items)


def ignore_duplicate(platform, key: str) -> IgnoredDuplicate | None:
    """Persistently skip one duplicate cleanup suggestion."""
    plan = build_duplicate_plan(platform)
    item = next(
        (entry for entry in plan["items"] if entry["key"] == key), None
    )
    if item is None:
        return None
    ignored, _created = IgnoredDuplicate.objects.get_or_create(
        platform=platform,
        key=key,
        defaults={
            "duplicate_game_id": item.get("game_id"),
            "keeper_game_id": item["keeper"].get("game_id"),
            "duplicate_title": item.get("title") or "",
            "keeper_title": item["keeper"].get("title") or "",
        },
    )
    return ignored


def _select_plan_items(plan: dict, selected_keys) -> dict:
    if selected_keys is None:
        return plan
    selected = set(selected_keys)
    items = [item for item in plan["items"] if item["key"] in selected]
    return {
        **plan,
        "items": items,
        "counts": {
            "games": len(items),
            "files": sum(item["file_count"] for item in items),
            "bytes": sum(item["size_bytes"] for item in items),
        },
    }


def iter_duplicate_plan_cleanup(platform, selected_keys=None):
    """Yield progress events while deleting duplicate files and games."""
    from apps.games.cache import invalidate_catalogue_cache
    from apps.games.covers import delete_cover_file

    plan = _select_plan_items(
        build_duplicate_plan(platform), selected_keys
    )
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


def apply_duplicate_plan(platform, selected_keys=None) -> dict:
    """Delete the duplicate files and catalogue entries of a platform."""
    result = {
        "deleted_releases": 0,
        "deleted_games": 0,
        "deleted_files": 0,
        "bytes_freed": 0,
        "failed": 0,
        "errors": [],
    }
    for event in iter_duplicate_plan_cleanup(
        platform, selected_keys=selected_keys
    ):
        if event.get("event") == "done":
            result = {
                key: value for key, value in event.items() if key != "event"
            }
    return result


__all__ = [
    "apply_duplicate_plan",
    "build_duplicate_plan",
    "ignore_duplicate",
    "iter_duplicate_plan_cleanup",
]
