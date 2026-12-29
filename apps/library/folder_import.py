"""Import a mixed folder of ROMs into their matching managed platforms."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from django.db.models import Q
from django.utils.translation import gettext as _

from apps.core.db import close_old_connections
from apps.dats.mame_source import is_mame_platform
from apps.dats.models import DatGame
from apps.games.catalogue import release_region, variant_key
from apps.games.regions import filtered_game_ids
from apps.games.titles import (
    normalize_loose_title,
    normalize_release_title,
    release_part_marker,
)
from apps.library.arcade import (
    arcade_container_game,
    arcade_game_for_member,
    arcade_rom_extensions,
)
from apps.library.importing import ImportCache, import_source
from apps.library.models import GameFile, GameFileMember
from apps.library.services import ensure_platform_root, index_library_files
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


def _same_release_variant(
    first_name: str,
    first_region: str,
    second_name: str,
    second_region: str,
) -> bool:
    """Whether two titles describe the same regional build (ignoring parts)."""
    first = variant_key(
        first_name, release_region(first_name, first_region)
    )
    second = variant_key(
        second_name, release_region(second_name, second_region)
    )
    if first[1:] != second[1:]:
        return False
    if first[0] != "world" and second[0] != "world":
        return first[0] == second[0]
    return True


def _is_additional_disc(entry, existing_names: list[str]) -> bool:
    """Whether an entry is another part of the release already in the library."""
    marker = release_part_marker(entry.name)
    if not marker:
        return False
    release = normalize_release_title(entry.name)
    entry_region = getattr(entry, "region", "") or ""
    markers = set()
    for name in existing_names:
        stem = Path(name).stem
        existing_marker = release_part_marker(stem)
        if (
            existing_marker
            and normalize_release_title(stem) == release
            and _same_release_variant(
                entry.name, entry_region, stem, ""
            )
        ):
            markers.add(existing_marker)
    return bool(markers) and marker not in markers


def _folder_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    )


def _candidate_files(root: Path, extensions: set[str]) -> list[Path]:
    return [
        path
        for path in _folder_files(root)
        if path.suffix.lower() in extensions
    ]


def _match_sort_key(item):
    platform, entry, payload = item
    target = normalize_loose_title(Path(payload.name).stem)
    return (
        normalize_loose_title(Path(entry.rom_name or entry.name).stem) != target,
        platform.import_priority,
        platform.sort_order,
        platform.name,
    )


def _dat_matches_for_path(crc_values: list[str]):
    """Return lightweight DAT entries for payload CRCs across all games.

    Shared ROM CRCs intentionally fan out to every catalogue game that needs
    them so importing a shared/loose file can complete all affected sets.
    Only the columns needed for matching are read from the database.
    """
    from apps.dats.index import DatEntry
    from apps.dats.models import DatGame

    rows = (
        DatGame.objects.filter(
            crc__in=crc_values,
            dat__platform__managed=True,
            selected=True,
        )
        .exclude(crc="")
        .values_list(
            "dat__platform_id",
            "pk",
            "dat_id",
            "name",
            "rom_name",
            "variant_group",
            "crc",
            "region",
            "size",
            "cloneof",
        )
    )
    return [
        (
            platform_id,
            DatEntry(
                name or "",
                rom_name or "",
                variant_group or "",
                crc=crc or "",
                region=region or "",
                size=size,
                pk=pk,
                dat_id=dat_id,
                cloneof=cloneof or "",
            ),
        )
        for (
            platform_id,
            pk,
            dat_id,
            name,
            rom_name,
            variant_group,
            crc,
            region,
            size,
            cloneof,
        ) in rows
    ]


def import_folder(
    root,
    progress=None,
    cancel_check=None,
    on_item=None,
    on_path_done=None,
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
        "auto_completed": 0,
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

    if not (
        DatGame.objects.filter(
            dat__platform__managed=True, selected=True
        )
        .filter(~Q(crc="") | Q(is_disk=True, sha1__gt=""))
        .exists()
    ):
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

    game_cache: dict[tuple[int, str, str], object | None] = {}

    def find_game(platform, entry):
        key = (
            platform.pk,
            entry.name or "",
            getattr(entry, "variant_group", "") or "",
        )
        if key in game_cache:
            return game_cache[key]
        game = indexes_for(platform).match_dat_entry(
            entry.name,
            entry.variant_group,
            selected=bool(getattr(entry, "selected", True)),
        )
        game_cache[key] = game
        return game

    extensions = set(EXTRA_EXTENSIONS)
    mame_platforms = []
    for platform in platforms:
        extensions.update(
            extension.lower() for extension in platform.extension_list
        )
        if is_mame_platform(platform):
            mame_platforms.append(platform)
    all_files = _folder_files(root)
    present_extensions = {path.suffix.lower() for path in all_files}
    if mame_platforms and present_extensions - extensions:
        for platform in mame_platforms:
            extensions.update(arcade_rom_extensions(platform))
    files = [
        path
        for path in all_files
        if path.suffix.lower() in extensions
    ]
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

    def progress_message(message: str) -> None:
        setter = getattr(progress, "set_message", None)
        if setter is not None:
            setter(message)

    def report_activity() -> None:
        toucher = getattr(progress, "touch", None)
        if toucher is not None:
            toucher()

    auto_completed_ids: set[int] = set()

    def record_auto_completed(game_ids) -> None:
        new_ids = {
            int(game_id)
            for game_id in (game_ids or ())
            if game_id is not None
        } - auto_completed_ids
        if not new_ids:
            return
        auto_completed_ids.update(new_ids)
        result["auto_completed"] += len(new_ids)
        progress_message(
            _("Auto-completed %(count)s incomplete set(s)…")
            % {"count": len(new_ids)}
        )
        updater = getattr(progress, "update_data", None)
        if updater is not None:
            updater(auto_completed=result["auto_completed"])

    def finish_path(path, failures_before: int) -> None:
        if (
            on_path_done is not None
            and result["failed"] == failures_before
        ):
            on_path_done(str(path))

    existing_crcs = {
        crc.upper()
        for crc in GameFile.objects.exclude(crc32="").values_list(
            "crc32", flat=True
        )
        if crc
    }
    seen_crcs: set[str] = set()
    written_paths: dict[int, list[Path]] = {}
    written_game_ids: dict[int, set[int]] = {}
    game_file_names: dict[int, list[str]] = {}
    arcade_member_games: dict[tuple[int, str, str], object | None] = {}
    arcade_containers: dict[int, object] = {}

    def resolve_arcade_member(platform, entry):
        rom_name = getattr(entry, "rom_name", "") or ""
        crc = getattr(entry, "crc", "") or ""
        key = (
            platform.pk,
            Path(rom_name).name.casefold(),
            crc.strip().upper(),
        )
        if key in arcade_member_games:
            return arcade_member_games[key]
        game = arcade_game_for_member(
            platform, rom_name=rom_name, crc=crc
        )
        arcade_member_games[key] = game
        return game

    def container_game(game):
        cached = arcade_containers.get(game.pk)
        if cached is None:
            cached = arcade_container_game(game)
            arcade_containers[game.pk] = cached
        return cached

    def existing_names_for(game) -> list[str]:
        names = game_file_names.get(game.pk)
        if names is None:
            names = []
            for file_name, archive_member in game.files.values_list(
                "file_name", "archive_member"
            ):
                if file_name:
                    names.append(file_name)
                if archive_member and archive_member not in names:
                    names.append(archive_member)
            game_file_names[game.pk] = names
        return names

    arcade_members: dict[int, tuple[set[str], set[str]]] = {}

    def arcade_state_for(game) -> tuple[set[str], set[str]]:
        state = arcade_members.get(game.pk)
        if state is None:
            names: set[str] = set()
            crcs: set[str] = set()
            rows = GameFileMember.objects.filter(
                game_file__game=game
            ).values_list("name", "status", "actual_crc32")
            for name, status, crc in rows:
                if status in {
                    GameFileMember.Status.VALID,
                    GameFileMember.Status.NODUMP,
                    GameFileMember.Status.OPTIONAL_MISSING,
                }:
                    names.add((name or "").casefold())
                if crc:
                    crcs.add(crc.upper())
            state = (names, crcs)
            arcade_members[game.pk] = state
        return state

    def arcade_candidates_present(game, candidates) -> bool:
        names, crcs = arcade_state_for(game)
        for _platform, entry, payload in candidates:
            member_name = (
                getattr(entry, "rom_name", "") or payload.name
            )
            payload_crc = (payload.crc32 or "").upper()
            if member_name.casefold() in names:
                continue
            if payload_crc and payload_crc in crcs:
                continue
            return False
        return True

    def remember_arcade_candidates(game, candidates) -> None:
        names, crcs = arcade_state_for(game)
        for _platform, entry, payload in candidates:
            member_name = (
                getattr(entry, "rom_name", "") or payload.name
            )
            names.add(member_name.casefold())
            payload_crc = (payload.crc32 or "").upper()
            if payload_crc:
                crcs.add(payload_crc)
    for path in files:
        if cancel_check is not None and cancel_check():
            break
        result["checked"] += 1
        if progress is not None:
            progress.advance()
        if skip_paths and str(path) in skip_paths:
            result["skipped"] += 1
            continue
        failures_before = result["failed"]
        progress_message(_("Processing %(file)s…") % {"file": path})
        extension = path.suffix.lower()
        matches = None
        chd_handled = False
        if extension == ".chd":
            for platform in platforms:
                if not is_mame_platform(platform):
                    continue
                verifier = import_cache.verifier(platform)
                verification, _payloads = verifier.inspect(path, ".chd")
                if not getattr(verification, "arcade_set", False):
                    continue
                chd_handled = True
                if verification.validation != GameFile.Validation.VALID:
                    result["failed"] += 1
                    emit(
                        path,
                        "failed",
                        platform=platform,
                        message=(
                            verification.note
                            or "CHD does not match the DAT"
                        ),
                    )
                    break
                member = (
                    verification.members[0]
                    if verification.members
                    else None
                )
                disk_name = (
                    (member.name if member is not None else "").strip()
                    or path.stem
                )
                entry = (
                    DatGame.objects.filter(
                        dat__platform=platform,
                        name=verification.dat_entry_name,
                        rom_name=disk_name,
                        is_disk=True,
                        selected=True,
                    )
                    .select_related("dat__platform")
                    .first()
                )
                if entry is None:
                    entry = (
                        DatGame.objects.filter(
                            dat__platform=platform,
                            name=verification.dat_entry_name,
                            is_disk=True,
                            selected=True,
                        )
                        .select_related("dat__platform")
                        .first()
                    )
                if entry is None:
                    entry = (
                        DatGame.objects.filter(
                            dat__platform=platform,
                            rom_name=disk_name,
                            is_disk=True,
                            selected=True,
                        )
                        .select_related("dat__platform")
                        .first()
                    )
                if entry is None:
                    result["unmatched"] += 1
                    emit(
                        path,
                        "unmatched",
                        platform=platform,
                        message="No matching Arcade disk in the DAT",
                    )
                    break
                payload = SimpleNamespace(
                    name=f"{disk_name}.chd",
                    crc32="",
                    suffix=".chd",
                )
                matches = [(platform, entry, payload)]
                break
            if chd_handled and matches is None:
                finish_path(path, failures_before)
                continue
        if matches is None:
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
                platform_by_id = {platform.pk: platform for platform in platforms}
                by_crc: dict[str, list[tuple[object, object]]] = {}
                for platform_id, entry in _dat_matches_for_path(
                    [
                        payload.crc32.upper() for payload in candidates
                    ]
                ):
                    platform = platform_by_id.get(platform_id)
                    if platform is not None:
                        by_crc.setdefault(entry.crc.upper(), []).append(
                            (platform, entry)
                        )
                found = []
                for payload in candidates:
                    for platform, entry in by_crc.get(
                        payload.crc32.upper(), []
                    ):
                        found.append((platform, entry, payload))
                return found

            matches = dat_matches(payloads)
            if not matches:
                matches = dat_matches(
                    _header_payloads(path, extension, payloads)
                )
            if not matches and extension == ".zip":
                for platform in platforms:
                    if not is_mame_platform(platform):
                        continue
                    verifier = import_cache.verifier(platform)
                    sample_verification = verifier.inspect_arcade_sample(
                        path
                    )
                    if (
                        not getattr(
                            sample_verification, "arcade_set", False
                        )
                        or sample_verification.validation
                        != GameFile.Validation.VALID
                    ):
                        continue
                    sample_set = (
                        sample_verification.dat_entry_name or path.stem
                    )
                    entry = SimpleNamespace(
                        name=sample_set,
                        rom_name=sample_set,
                        crc="",
                        variant_group="",
                    )
                    payload = SimpleNamespace(
                        name=f"{sample_set}.zip",
                        crc32="",
                        suffix=".zip",
                    )
                    matches = [(platform, entry, payload)]
                    break
            if not matches:
                result["unmatched"] += 1
                emit(path, "unmatched", message="No DAT match")
                finish_path(path, failures_before)
                continue

        grouped: dict[tuple[int, str], list] = {}
        arcade_group_games = {}
        unresolved_arcade = []
        for platform, entry, payload in matches:
            if is_mame_platform(platform):
                game = find_game(platform, entry)
                if game is None:
                    game = resolve_arcade_member(platform, entry)
                if game is not None:
                    game = container_game(game)
                if game is None:
                    unresolved_arcade.append((platform, entry, payload))
                    continue
                key = (platform.pk, f"arcade:{game.pk}")
                arcade_group_games[key] = game
            else:
                key = (platform.pk, entry.name)
            grouped.setdefault(key, []).append(
                (platform, entry, payload)
            )
        resolved_arcade_platforms = {
            platform_id
            for platform_id, name in grouped
            if name.startswith("arcade:")
        }
        for platform, _entry, _payload in unresolved_arcade:
            if platform.pk in resolved_arcade_platforms:
                continue
            result["unmatched"] += 1
            emit(
                path,
                "unmatched",
                platform=platform,
                message="No matching Arcade set for this ROM",
            )

        grouped_items = list(grouped.items())
        for group_index, (
            (platform_id, entry_name),
            candidates,
        ) in enumerate(grouped_items, start=1):
            platform, entry, payload = min(candidates, key=_match_sort_key)
            if is_mame_platform(platform):
                game = arcade_group_games.get((platform_id, entry_name))
            else:
                game = None
            if game is None:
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
            arcade = is_mame_platform(platform)
            if arcade:
                if arcade_candidates_present(game, candidates):
                    result["duplicates"] += 1
                    emit(
                        path,
                        "duplicate",
                        game=game,
                        platform=platform,
                        message=(
                            "These MAME set members are already present in "
                            "the library."
                        ),
                    )
                    continue
            else:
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
            if progress is not None:
                progress_message(
                    _(
                        "%(action)s %(game)s for %(platform)s "
                        "(%(index)s/%(total)s)…"
                    )
                    % {
                        "action": _("Checking")
                        if dry_run
                        else _("Importing"),
                        "game": game.title,
                        "platform": platform.name,
                        "index": group_index,
                        "total": len(grouped_items),
                    }
                )
            if dry_run:
                result["ready"] += 1
                if arcade:
                    remember_arcade_candidates(game, candidates)
                else:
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
                    selected_payload=None if arcade else payload,
                    activity=report_activity,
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
                if getattr(game, "pk", None):
                    written_game_ids.setdefault(platform_id, set()).add(
                        game.pk
                    )
                if arcade:
                    remember_arcade_candidates(game, candidates)
                else:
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
        finish_path(path, failures_before)

    if written_paths:
        progress_message(_("Indexing imported files…"))
    for platform_id, paths in written_paths.items():
        platform = next(
            (item for item in platforms if item.pk == platform_id), None
        )
        if platform is not None:
            progress_message(
                _("Indexing imported files for %(platform)s…")
                % {"platform": platform.name}
            )
            index_library_files(
                ensure_platform_root(platform),
                paths,
                compute_hashes=True,
                fetch_covers=False,
                verifier=import_cache.verifier(platform),
                game_index=import_cache.matcher(platform),
                progress=progress,
                on_auto_complete=record_auto_completed,
            )
            from apps.library.sets import ensure_playlists_for_games

            playlists, warnings = ensure_playlists_for_games(
                written_game_ids.get(platform_id, set())
            )
            result["warnings"].extend(warnings)
            for playlist in playlists:
                value = str(playlist)
                if value not in result["playlists"]:
                    result["playlists"].append(value)
    close_old_connections()
    return result


__all__ = ["import_folder"]
