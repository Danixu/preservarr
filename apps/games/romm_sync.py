"""One-way import of platforms, games and owned files from RomM."""

from __future__ import annotations

import logging
from pathlib import Path

from apps.core.models import AppSetting
from apps.dats.game_sync import map_region
from apps.games.metadata import (
    MetadataError,
    _fetch_romm_roms,
    romm_configured,
    romm_platform_id,
    update_game_metadata_romm,
)
from apps.games.models import Game, GameRommLink
from apps.games.titles import (
    normalize_loose_title,
    normalize_release_title,
)
from apps.library.models import GameFile
from apps.library.services import ensure_platform_root, platform_library_path

logger = logging.getLogger(__name__)


ROM_PROVIDER_FIELDS = {
    "igdb_id": "igdb_id",
    "ss_id": "screenscraper_id",
    "moby_id": "mobygames_id",
    "tgdb_id": "thegamesdb_id",
    "launchbox_id": "launchbox_id",
    "ra_id": "retroachievements_id",
    "hasheous_id": "hasheous_id",
    "steam_id": "steam_id",
    "flashpoint_id": "flashpoint_id",
}


def _provider_ids(rom: dict) -> dict:
    values = {}
    for source, target in ROM_PROVIDER_FIELDS.items():
        value = rom.get(source)
        if value in (None, "", 0):
            continue
        if target == "flashpoint_id":
            values[target] = str(value)
        else:
            try:
                values[target] = int(value)
            except (TypeError, ValueError):
                continue
    return values


def _apply_provider_ids(game, rom: dict, dry_run: bool = False) -> bool:
    if dry_run:
        return False
    changed = []
    for target, value in _provider_ids(rom).items():
        if getattr(game, target) in (None, "", 0):
            setattr(game, target, value)
            changed.append(target)
    if changed:
        game.save(update_fields=changed)
    return bool(changed)


def _link_romm(game, rom: dict, dry_run: bool = False) -> tuple[bool, bool]:
    """Create or update the ``Game ↔ RomM ROM`` link."""
    romm_id = rom.get("id")
    if romm_id is None:
        return False, False
    exists = GameRommLink.objects.filter(romm_id=romm_id).exists()
    if dry_run:
        return (not exists), exists
    region = " ".join(str(item) for item in rom.get("regions") or [])
    _, created = GameRommLink.objects.update_or_create(
        romm_id=romm_id,
        defaults={
            "game": game,
            "title": _romm_title(rom),
            "region": region[:50],
            "provider_ids": _provider_ids(rom),
        },
    )
    return created, not created


def _romm_title(rom: dict) -> str:
    for key in ("name", "fs_name_no_tags", "fs_name_no_ext", "fs_name"):
        value = str(rom.get(key) or "").strip()
        if value:
            return value
    return f"RomM {rom.get('id') or ''}".strip()


def _local_file(platform, rom: dict, item: dict) -> Path | None:
    """Translate a RomM file path into a Preservarr library path."""
    full_path = str(item.get("full_path") or "").strip()
    if not full_path:
        file_path = str(item.get("file_path") or "").strip()
        file_name = str(item.get("file_name") or "").strip()
        full_path = str(Path(file_path) / file_name) if file_path else file_name
    if not full_path:
        return None
    relative = Path(full_path)
    fs_slug = str(
        rom.get("platform_fs_slug") or platform.folder_name or ""
    ).strip()
    if fs_slug and relative.parts and relative.parts[0] == fs_slug:
        relative = Path(*relative.parts[1:])
    if relative.is_absolute():
        return relative
    settings_obj = AppSetting.get_solo()
    local_root = platform_library_path(platform)
    candidates = [local_root / relative]
    romm_root = (settings_obj.romm_library_path or "").strip()
    if romm_root:
        remote_root = Path(romm_root).expanduser()
        remote_platform = (
            remote_root / fs_slug if fs_slug else remote_root
        )
        remote_file = remote_root / Path(full_path)
        if remote_file.is_file():
            try:
                remote_relative = remote_file.relative_to(remote_platform)
            except ValueError:
                remote_relative = relative
            candidates.insert(0, local_root / remote_relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _fallback_file(root, item: dict, file_index) -> Path | None:
    """Find a local file by CRC or file name when the path does not match."""
    crc = str(item.get("crc_hash") or "").strip().lower()
    if crc:
        match = GameFile.objects.filter(root=root, crc32=crc).first()
        if match is not None:
            return Path(root.path) / match.relative_path
    name = str(item.get("file_name") or "").strip()
    if not name:
        return None
    match = GameFile.objects.filter(root=root, file_name=name).first()
    if match is not None:
        return Path(root.path) / match.relative_path
    if file_index is not None:
        return file_index.get(name.casefold())
    return None


def _file_index(root) -> dict[str, Path]:
    index: dict[str, Path] = {}
    try:
        for path in Path(root.path).rglob("*"):
            if path.is_file():
                index.setdefault(path.name.casefold(), path)
    except OSError:
        pass
    return index


def _link_file(game, root, path: Path, item: dict) -> bool:
    try:
        relative = path.relative_to(root.path)
    except ValueError:
        return False
    if not path.is_file():
        return False
    defaults = {
        "game": game,
        "file_name": path.name,
        "extension": path.suffix.lower(),
        "size_bytes": item.get("file_size_bytes") or path.stat().st_size,
        "crc32": str(item.get("crc_hash") or "").lower(),
        "md5": str(item.get("md5_hash") or "").lower(),
        "sha1": str(item.get("sha1_hash") or "").lower(),
    }
    game_file, created = GameFile.objects.update_or_create(
        root=root, relative_path=str(relative), defaults=defaults
    )
    if created:
        game_file.validation = GameFile.Validation.UNVERIFIED
        game_file.validation_note = "Linked from RomM."
        game_file.save(
            update_fields=["validation", "validation_note"]
        )
    return True


def _find_or_create_game(
    platform,
    rom: dict,
    *,
    create: bool = True,
    dry_run: bool = False,
) -> tuple[Game | None, bool]:
    romm_id = rom.get("id")
    if romm_id is not None:
        link = (
            GameRommLink.objects.select_related("game")
            .filter(romm_id=romm_id)
            .first()
        )
        if link is not None:
            return link.game, False
    games = list(Game.objects.filter(platform=platform))
    by_romm = {
        game.romm_id: game for game in games if game.romm_id is not None
    }
    game = by_romm.get(romm_id) if romm_id is not None else None
    if game is not None:
        return game, False

    titles = [
        _romm_title(rom),
        str(rom.get("fs_name_no_ext") or "").strip(),
        str(rom.get("fs_name") or "").strip(),
    ]
    titles = [title for title in dict.fromkeys(titles) if title]
    exact = {game.title: game for game in games}
    for title in titles:
        game = exact.get(title)
        if game is not None:
            break
    if game is None:
        release_keys = {
            normalize_release_title(title) for title in titles
        }
        candidates = [
            item
            for item in games
            if normalize_release_title(item.title) in release_keys
        ]
        if len({item.pk for item in candidates}) == 1:
            game = candidates[0]
    if game is None:
        loose_keys = {normalize_loose_title(title) for title in titles}
        candidates = [
            item
            for item in games
            if normalize_loose_title(item.title) in loose_keys
        ]
        if len({item.pk for item in candidates}) == 1:
            game = candidates[0]

    if game is not None:
        if romm_id is not None and not dry_run and not game.romm_id:
            game.romm_id = romm_id
            game.save(update_fields=["romm_id"])
        return game, False

    if not create or dry_run:
        return None, True

    title = titles[0] if titles else f"RomM {romm_id}"
    region = map_region(" ".join(str(item) for item in rom.get("regions") or []))
    game = Game.objects.create(
        title=title,
        platform=platform,
        region=region,
        monitored=platform.monitored,
        status=Game.Status.MISSING,
        romm_id=romm_id,
    )
    return game, True


DEFAULT_SYNC_OPTIONS = {
    "import_games": True,
    "link_files": True,
    "update_metadata": True,
    "dry_run": False,
}


def sync_options(value: dict | None = None) -> dict:
    options = dict(DEFAULT_SYNC_OPTIONS)
    options.update(
        {key: bool(item) for key, item in (value or {}).items() if key in options}
    )
    return options


def sync_platform(
    platform, language: str = "en", options: dict | None = None
) -> dict:
    """Import one platform's RomM games and link files that already exist."""
    options = sync_options(options)
    dry_run = options["dry_run"]
    result = {
        "roms": 0,
        "created": 0,
        "updated": 0,
        "files_linked": 0,
        "files_found": 0,
        "links_created": 0,
        "links_updated": 0,
        "skipped": 0,
        "error": None,
    }
    try:
        roms = _fetch_romm_roms(platform, with_files=True)
    except MetadataError as exc:
        result["error"] = str(exc)
        return result
    root = None if dry_run else ensure_platform_root(platform)
    file_index = None
    for rom in roms:
        if not isinstance(rom, dict):
            continue
        result["roms"] += 1
        game, would_create = _find_or_create_game(
            platform,
            rom,
            create=options["import_games"],
            dry_run=dry_run,
        )
        if would_create and options["import_games"]:
            result["created"] += 1
        if game is None:
            if dry_run and options["link_files"]:
                for item in rom.get("files") or []:
                    if not isinstance(item, dict):
                        continue
                    category = str(item.get("category") or "game")
                    if category not in {"game", ""}:
                        continue
                    if item.get("missing_from_fs"):
                        continue
                    path = _local_file(platform, rom, item)
                    if path is not None and path.is_file():
                        result["files_found"] += 1
            if not options["import_games"]:
                result["skipped"] += 1
            continue
        _apply_provider_ids(game, rom, dry_run=dry_run)
        link_created, link_updated = _link_romm(
            game, rom, dry_run=dry_run
        )
        if link_created:
            result["links_created"] += 1
        elif link_updated:
            result["links_updated"] += 1
        if options["update_metadata"] and not dry_run:
            try:
                if update_game_metadata_romm(game, rom, language):
                    result["updated"] += 1
            except Exception:
                logger.exception(
                    "Could not update RomM metadata for %s", game.pk
                )
        linked = 0
        if options["link_files"]:
            for item in rom.get("files") or []:
                if not isinstance(item, dict):
                    continue
                category = str(item.get("category") or "game")
                if category not in {"game", ""}:
                    continue
                if item.get("missing_from_fs"):
                    continue
                path = _local_file(platform, rom, item)
                if (path is None or not path.is_file()) and root is not None:
                    if file_index is None:
                        file_index = _file_index(root)
                    path = _fallback_file(root, item, file_index)
                if path is None or not path.is_file():
                    continue
                result["files_found"] += 1
                if dry_run:
                    continue
                if root is not None and _link_file(game, root, path, item):
                    linked += 1
            result["files_linked"] += linked
            if not dry_run and linked:
                Game.objects.filter(pk=game.pk).update(
                    status=Game.Status.OWNED
                )
            elif not dry_run:
                result["skipped"] += 1
        elif not dry_run:
            result["skipped"] += 1
    return result


def sync_romm(
    platforms,
    language: str = "en",
    progress=None,
    skip_ids: set[int] | None = None,
    on_platform=None,
    options: dict | None = None,
) -> dict:
    """Synchronise the given managed platforms from RomM."""
    options = sync_options(options)
    result = {
        "platforms": 0,
        "matched": 0,
        "roms": 0,
        "created": 0,
        "updated": 0,
        "files_linked": 0,
        "files_found": 0,
        "links_created": 0,
        "links_updated": 0,
        "skipped": 0,
        "dry_run": options["dry_run"],
        "error": None,
        "errors": [],
    }
    if not romm_configured():
        result["error"] = "not_configured"
        return result
    platforms = list(platforms)
    if progress is not None:
        progress.set_total(len(platforms))
        if skip_ids:
            progress.advance(len(skip_ids))
    for platform in platforms:
        if skip_ids and platform.pk in skip_ids:
            continue
        result["platforms"] += 1
        if romm_platform_id(platform) is None:
            result["skipped"] += 1
            if on_platform is not None:
                on_platform(
                    platform,
                    {"matched": False, "error": None},
                )
            if progress is not None:
                progress.advance()
            continue
        result["matched"] += 1
        platform_result = sync_platform(
            platform, language, options=options
        )
        if platform_result.get("error"):
            result["errors"].append(
                f"{platform.name}: {platform_result['error']}"
            )
        for key in (
            "roms",
            "created",
            "updated",
            "files_linked",
            "files_found",
            "links_created",
            "links_updated",
            "skipped",
        ):
            result[key] += platform_result.get(key, 0)
        if on_platform is not None:
            on_platform(platform, platform_result)
        if progress is not None:
            progress.advance()
    if result["errors"]:
        result["error"] = "; ".join(result["errors"][:3])
    return result


__all__ = ["sync_platform", "sync_romm"]
