"""Import a mixed folder of ROMs into their matching managed platforms."""

from __future__ import annotations

import re
from pathlib import Path

from apps.core.db import close_old_connections
from apps.dats.models import DatGame
from apps.games.regions import filtered_game_ids
from apps.games.titles import normalize_release_title
from apps.library.importing import ImportCache, import_source
from apps.library.models import GameFile
from apps.library.services import (
    ensure_platform_root,
    index_library_files,
    normalize_title,
)
from apps.library.verification import (
    DescriptorFileError,
    UnsupportedArchiveError,
    _header_payloads,
    _payloads_for,
)
from apps.platforms.models import Platform

EXTRA_EXTENSIONS = {
    ".zip",
    ".7z",
    ".chd",
    ".zso",
    ".cso",
    ".iso",
    ".bin",
    ".cue",
    ".gdi",
    ".m3u",
    ".ccd",
    ".toc",
}


_DISC_TAG_RE = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
_DISC_TAG_PREFIX_RE = re.compile(
    r"^(?:disc|disk|cd|side|part|tape)\b", re.IGNORECASE
)
_DISC_TAG_WORDS = {"of", "side", "part", "disc", "disk", "cd", "tape"}
_PLAIN_DISC_MARKER_RE = re.compile(
    r"(?i)(?:^|[\s\-_]+)(?:side|part|disc|disk|tape)\s+([a-z0-9]+)\b"
)


def _part_marker(inner: str) -> str:
    """Return a marker for tags such as ``Side A`` or ``Tape 1 of 2 Side B``."""
    inner = inner.strip()
    if not inner or not _DISC_TAG_PREFIX_RE.match(inner):
        return ""
    tokens = [
        token for token in re.split(r"[\s,/]+", inner.casefold()) if token
    ]
    for token in tokens[1:]:
        if token in _DISC_TAG_WORDS or token.isdigit():
            continue
        if len(token) == 1 and token.isalpha():
            continue
        return ""
    return re.sub(r"[^a-z0-9]+", "", inner.casefold())


def _disc_marker(value: str) -> str:
    markers = []
    for match in _DISC_TAG_RE.finditer(value or ""):
        marker = _part_marker(match.group(1))
        if marker:
            markers.append(marker)
    if markers:
        return "-".join(markers)
    match = _PLAIN_DISC_MARKER_RE.search(value or "")
    if match:
        token = match.group(1).casefold()
        if token.isdigit() or (len(token) == 1 and token.isalpha()):
            return re.sub(r"[^a-z0-9]+", "", match.group(0).casefold())
    return ""


def _is_additional_disc(entry, existing_names: list[str]) -> bool:
    """Whether an entry is another disc of a set already in the library."""
    marker = _disc_marker(entry.name)
    if not marker:
        return False
    release = normalize_release_title(entry.name)
    markers = set()
    for name in existing_names:
        stem = Path(name).stem
        existing_marker = _disc_marker(stem)
        if (
            existing_marker
            and normalize_release_title(stem) == release
        ):
            markers.add(existing_marker)
    return bool(markers) and marker not in markers


def _candidate_files(root: Path, extensions: set[str]) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and not path.name.startswith(".")
        and path.suffix.lower() in extensions
    )


def _match_sort_key(item):
    platform, entry, payload = item
    target = normalize_title(Path(payload.name).stem)
    return (
        normalize_title(Path(entry.rom_name or entry.name).stem) != target,
        platform.import_priority,
        platform.sort_order,
        platform.name,
    )


def import_folder(
    root,
    progress=None,
    cancel_check=None,
    on_item=None,
    mode: str = "copy",
    skip_paths: set[str] | None = None,
    dry_run: bool = False,
) -> dict:
    """Scan ``root`` and import every payload whose CRC exists in a DAT."""
    root = Path(root)
    result = {
        "checked": 0,
        "imported": 0,
        "skipped": 0,
        "unmatched": 0,
        "failed": 0,
        "ready": 0,
        "duplicates": 0,
        "error": None,
        "errors": [],
        "warnings": [],
        "playlists": [],
        "dry_run": dry_run,
    }
    if not root.is_dir():
        result["error"] = "not_found"
        return result

    platforms = list(Platform.objects.managed())
    if not platforms:
        result["error"] = "no_platforms"
        return result

    if not DatGame.objects.filter(
        dat__platform__managed=True
    ).exclude(crc="").exists():
        result["error"] = "no_dat"
        return result

    import_cache = ImportCache()
    allowed_ids: dict[int, set[int] | None] = {}

    def indexes_for(platform):
        return import_cache.matcher(platform)

    def game_is_allowed(platform, game) -> bool:
        if platform.pk not in allowed_ids:
            ids = filtered_game_ids(platform)
            allowed_ids[platform.pk] = set(ids) if ids is not None else None
        allowed = allowed_ids[platform.pk]
        return allowed is None or game.pk in allowed

    def find_game(platform, entry):
        return indexes_for(platform).match_dat_entry(
            entry.name, entry.variant_group
        )

    extensions = set(EXTRA_EXTENSIONS)
    for platform in platforms:
        extensions.update(
            extension.lower() for extension in platform.extension_list
        )
    files = _candidate_files(root, extensions)
    if progress is not None:
        progress.set_total(len(files))

    def emit(
        path,
        status,
        game=None,
        platform=None,
        message="",
        destination="",
    ):
        if on_item is None:
            return
        on_item(
            {
                "file": path.name,
                "path": str(path),
                "destination": destination,
                "game": game.title if game is not None else "",
                "platform": platform.name if platform is not None else "",
                "status": status,
                "message": message,
            }
        )

    existing_crcs = {
        crc.upper()
        for crc in GameFile.objects.exclude(crc32="").values_list(
            "crc32", flat=True
        )
        if crc
    }
    seen_crcs: set[str] = set()
    written_paths: dict[int, list[Path]] = {}
    game_file_names: dict[int, list[str]] = {}

    def existing_names_for(game) -> list[str]:
        names = game_file_names.get(game.pk)
        if names is None:
            names = list(game.files.values_list("file_name", flat=True))
            game_file_names[game.pk] = names
        return names
    for path in files:
        if cancel_check is not None and cancel_check():
            break
        result["checked"] += 1
        if progress is not None:
            progress.advance()
        if skip_paths and str(path) in skip_paths:
            result["skipped"] += 1
            continue
        extension = path.suffix.lower()
        try:
            payloads = _payloads_for(path, extension)
        except (
            DescriptorFileError,
            UnsupportedArchiveError,
            OSError,
        ) as exc:
            result["failed"] += 1
            emit(path, "failed", message=str(exc))
            continue

        def dat_matches(candidates):
            by_crc: dict[str, list[DatGame]] = {}
            for entry in (
                DatGame.objects.filter(
                    crc__in=[
                        payload.crc32.upper() for payload in candidates
                    ],
                    dat__platform__managed=True,
                )
                .exclude(crc="")
                .select_related("dat__platform")
            ):
                by_crc.setdefault(entry.crc.upper(), []).append(entry)
            found = []
            for payload in candidates:
                for entry in by_crc.get(payload.crc32.upper(), []):
                    found.append((entry.dat.platform, entry, payload))
            return found

        matches = dat_matches(payloads)
        if not matches:
            matches = dat_matches(
                _header_payloads(path, extension, payloads)
            )
        if not matches:
            result["unmatched"] += 1
            emit(path, "unmatched", message="No DAT match")
            continue

        grouped: dict[tuple[int, str], list] = {}
        for platform, entry, payload in matches:
            grouped.setdefault((platform.pk, entry.name), []).append(
                (platform, entry, payload)
            )

        for (platform_id, entry_name), candidates in grouped.items():
            platform, entry, payload = min(candidates, key=_match_sort_key)
            game = find_game(platform, entry)
            if game is None or not game_is_allowed(platform, game):
                # The CRC matched a DAT, but this entry did not survive the
                # catalogue filters (1G1R or version grouping). Do not copy
                # a file that the catalogue will reject later.
                result["unmatched"] += 1
                emit(
                    path,
                    "unmatched",
                    platform=platform,
                    message="The DAT game is not in the catalogue filters",
                )
                continue
            crc = (payload.crc32 or "").upper()
            if crc and (crc in existing_crcs or crc in seen_crcs):
                result["duplicates"] += 1
                emit(
                    path,
                    "duplicate",
                    game=game,
                    platform=platform,
                    message="This CRC is already present in the library.",
                )
                continue
            existing_names = existing_names_for(game)
            if existing_names and not _is_additional_disc(
                entry, existing_names
            ):
                result["duplicates"] += 1
                emit(
                    path,
                    "duplicate",
                    game=game,
                    platform=platform,
                    message=(
                        "This game already has a different release in the "
                        "library."
                    ),
                )
                continue
            if crc:
                seen_crcs.add(crc)
            if dry_run:
                result["ready"] += 1
                existing_names.append(
                    Path(entry.rom_name or entry.name).name
                )
                emit(
                    path,
                    "ready",
                    game=game,
                    platform=platform,
                    message="Ready to import.",
                )
                continue
            try:
                imported = import_source(
                    path,
                    game,
                    platform=platform,
                    restrict_to_game=True,
                    scan=False,
                    mode=mode,
                    cache=import_cache,
                    resolved_entry=entry,
                    selected_payload=payload,
                )
            except Exception as exc:  # noqa: BLE001 - keep importing others
                result["failed"] += 1
                result["errors"].append(f"{path.name}: {exc}")
                emit(
                    path,
                    "failed",
                    game=game,
                    platform=platform,
                    message=str(exc),
                )
                continue
            for playlist in imported.playlists:
                value = str(playlist)
                if value not in result["playlists"]:
                    result["playlists"].append(value)
            if imported.written:
                result["imported"] += 1
                result["warnings"].extend(imported.warnings)
                written_paths.setdefault(platform_id, []).extend(
                    imported.written
                )
                existing_names.extend(
                    target.name for target in imported.written
                )
                if crc:
                    existing_crcs.add(crc)
                emit(
                    path,
                    "imported",
                    game=game,
                    platform=platform,
                    message="; ".join(imported.warnings),
                    destination="; ".join(
                        str(target) for target in imported.written
                    ),
                )
            elif imported.skipped:
                result["skipped"] += 1
                result["warnings"].extend(imported.warnings)
                details = list(imported.warnings)
                for target in imported.skipped:
                    reason = (
                        imported.skip_reason(target)
                        if hasattr(imported, "skip_reason")
                        else ""
                    )
                    if reason:
                        details.append(reason)
                message = "; ".join(dict.fromkeys(details))
                emit(
                    path,
                    "skipped",
                    game=game,
                    platform=platform,
                    message=message,
                    destination="; ".join(
                        str(target) for target in imported.skipped
                    ),
                )
            else:
                result["unmatched"] += 1
                emit(
                    path,
                    "unmatched",
                    game=game,
                    platform=platform,
                    message="; ".join(imported.errors),
                )

    for platform_id, paths in written_paths.items():
        platform = next(
            (item for item in platforms if item.pk == platform_id), None
        )
        if platform is not None:
            index_library_files(
                ensure_platform_root(platform),
                paths,
                compute_hashes=True,
                fetch_covers=False,
                verifier=import_cache.verifier(platform),
                game_index=import_cache.matcher(platform),
            )
    close_old_connections()
    return result


__all__ = ["import_folder"]
