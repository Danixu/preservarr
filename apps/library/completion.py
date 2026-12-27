"""Detect and complete owned sets that are missing files.

The library already knows how to verify Arcade ZIP/CHD/sample sets and
multi-part releases.  This module persists that completeness state on each
``Game`` after scans/imports/DAT syncs and can copy missing files from another
owned game in the same clone family, merging ZIP members in place without
discarding the members already present.
"""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from django.db.models import Q

from apps.dats.index import DatIndex
from apps.dats.mame_source import is_mame_platform
from apps.games.models import Game
from apps.library.models import GameFile, GameFileMember


@dataclass
class CompleteSetResult:
    game_id: int
    written: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.written)


def _format_part_marker(marker: str) -> str:
    """Turn a compact part marker (``disc2``) into readable text."""
    labels = {
        "disc": "Disc",
        "side": "Side",
        "tape": "Tape",
        "part": "Part",
        "cd": "CD",
    }
    tokens = re.findall(r"[a-z]+|\d+", marker or "")
    formatted: list[str] = []
    for token in tokens:
        if token.isdigit():
            if formatted:
                formatted[-1] = f"{formatted[-1]} {token}"
            else:
                formatted.append(token)
        elif token in labels:
            formatted.append(labels[token])
        else:
            formatted.append(token.capitalize())
    return " ".join(formatted) if formatted else marker


def missing_files_for_game(game, *, files=None, index=None) -> list[str]:
    """Human-readable list of files still missing from an owned game."""
    platform = getattr(game, "platform", None)
    if platform is None:
        return []
    if is_mame_platform(platform):
        from apps.library.arcade import (
            arcade_missing_disk_names,
            arcade_missing_member_names,
            arcade_missing_sample_names,
            arcade_sample_set,
        )

        disk_names = set(
            arcade_missing_disk_names(game, files=files)
        )
        missing: list[str] = []
        seen: set[str] = set()
        for name in arcade_missing_member_names(game, files=files):
            if name in disk_names or name in seen:
                continue
            seen.add(name)
            missing.append(name)
        for name in sorted(disk_names):
            label = f"{name}.chd"
            if label not in seen:
                seen.add(label)
                missing.append(label)
        sample_set, _sample_names = arcade_sample_set(game)
        prefix = f"samples/{sample_set}/" if sample_set else "samples/"
        for name in arcade_missing_sample_names(game, files=files):
            label = f"{prefix}{name}"
            if label not in seen:
                seen.add(label)
                missing.append(label)
        return missing

    from apps.library.parts import missing_part_markers

    try:
        markers = missing_part_markers(
            game, files=files, index=index
        )
    except Exception:  # pragma: no cover - defensive for legacy data
        markers = set()
    return [_format_part_marker(marker) for marker in sorted(markers)]


def _game_incomplete(game, *, files, index) -> bool:
    platform = getattr(game, "platform", None)
    if platform is None:
        return False
    if is_mame_platform(platform):
        from apps.library.arcade import arcade_set_incomplete

        return arcade_set_incomplete(game, files=files)
    if not files:
        return False
    from apps.library.parts import game_is_incomplete

    return game_is_incomplete(game, files=files, index=index)


def refresh_game_completion(game, *, files=None, index=None) -> bool:
    """Refresh persisted completion fields for one game.

    Returns ``True`` when the stored fields changed.
    """
    platform = getattr(game, "platform", None)
    if platform is None:
        return False
    if not getattr(platform, "auto_detect_incomplete_sets", True):
        incomplete = False
        missing: list[str] = []
    else:
        own_files = (
            list(files)
            if files is not None
            else list(GameFile.objects.filter(game=game).prefetch_related("members"))
        )
        incomplete = _game_incomplete(game, files=own_files, index=index)
        missing = (
            missing_files_for_game(game, files=own_files, index=index)
            if incomplete
            else []
        )
    if game.set_incomplete == incomplete and (game.missing_parts or []) == missing:
        return False
    game.set_incomplete = incomplete
    game.missing_parts = missing
    if getattr(game, "pk", None):
        Game.objects.filter(pk=game.pk).update(
            set_incomplete=incomplete, missing_parts=missing
        )
    return True


def refresh_platform_completion(
    platform,
    *,
    game_ids=None,
    allow_auto_complete: bool = True,
    on_auto_complete=None,
) -> int:
    """Recompute persisted incomplete-set state for one platform.

    ``game_ids`` limits the pass to affected games.  When automatic set
    completion is enabled on the platform, incomplete games are completed
    from owned clone-family files and their state is refreshed again.
    ``on_auto_complete`` receives the set of completed game ids.
    """
    if platform is None:
        return 0
    changed = 0
    queryset = Game.objects.filter(platform=platform)
    if game_ids is not None:
        ids = {int(value) for value in game_ids if value is not None}
        if not ids:
            return 0
        queryset = queryset.filter(pk__in=ids)

    if not getattr(platform, "auto_detect_incomplete_sets", True):
        updated = queryset.filter(
            Q(set_incomplete=True) | ~Q(missing_parts=[])
        ).update(set_incomplete=False, missing_parts=[])
        changed += updated
        if updated:
            from apps.games.cache import invalidate_catalogue_cache

            invalidate_catalogue_cache()
        return changed

    if game_ids is None:
        changed += (
            queryset.exclude(status=Game.Status.OWNED)
            .filter(Q(set_incomplete=True) | ~Q(missing_parts=[]))
            .update(set_incomplete=False, missing_parts=[])
        )

    index = None if is_mame_platform(platform) else DatIndex.for_platform(platform)
    owned = list(
        queryset.filter(status=Game.Status.OWNED).prefetch_related(
            "files__members"
        )
    )
    updates = []
    for game in owned:
        files = list(game.files.all())
        incomplete = _game_incomplete(game, files=files, index=index)
        missing = (
            missing_files_for_game(game, files=files, index=index)
            if incomplete
            else []
        )
        if (
            game.set_incomplete == incomplete
            and (game.missing_parts or []) == missing
        ):
            continue
        game.set_incomplete = incomplete
        game.missing_parts = missing
        updates.append(game)
    if updates:
        Game.objects.bulk_update(
            updates,
            ["set_incomplete", "missing_parts"],
            batch_size=500,
        )
        changed += len(updates)
        from apps.games.cache import invalidate_catalogue_cache

        invalidate_catalogue_cache()

    if (
        allow_auto_complete
        and getattr(platform, "auto_complete_missing_zip_files", False)
    ):
        completed = auto_complete_platform_sets(platform)
        if completed:
            if on_auto_complete is not None:
                on_auto_complete(completed)
            changed += refresh_platform_completion(
                platform,
                game_ids=completed,
                allow_auto_complete=False,
            )
    return changed


def refresh_games_completion(game_ids) -> int:
    """Refresh completion flags for a set of games grouped by platform."""
    ids = {int(value) for value in game_ids if value is not None}
    if not ids:
        return 0
    grouped: dict[int, set[int]] = {}
    platform_ids: dict[int, object] = {}
    for game in Game.objects.filter(pk__in=ids).select_related("platform"):
        if not game.platform_id:
            continue
        grouped.setdefault(game.platform_id, set()).add(game.pk)
        platform_ids[game.platform_id] = game.platform
    changed = 0
    for platform_id, ids_for_platform in grouped.items():
        changed += refresh_platform_completion(
            platform_ids[platform_id], game_ids=ids_for_platform
        )
    return changed


def auto_complete_platform_sets(platform) -> set[int]:
    """Try to complete every currently incomplete owned game on a platform."""
    if platform is None or not getattr(
        platform, "auto_detect_incomplete_sets", True
    ):
        return set()
    ids = list(
        Game.objects.filter(
            platform=platform,
            status=Game.Status.OWNED,
            set_incomplete=True,
        ).values_list("pk", flat=True)
    )
    completed: set[int] = set()
    for game in Game.objects.filter(pk__in=ids).select_related("platform"):
        try:
            result = complete_game_from_owned(game)
        except Exception:  # pragma: no cover - keep background flows alive
            continue
        if result.changed:
            completed.add(game.pk)
    return completed


def _clone_family_names(platform, short_name: str) -> set[str]:
    from apps.dats.models import DatFile, DatMachine

    names = {short_name} if short_name else set()
    if not short_name:
        return names
    dat_file = DatFile.objects.filter(platform=platform, is_primary=True).first()
    if dat_file is None:
        return names
    machine = (
        DatMachine.objects.filter(dat=dat_file, name=short_name)
        .only("name", "cloneof")
        .first()
    )
    if machine is None:
        return names
    root = short_name
    seen: set[str] = {root}
    current = machine
    while getattr(current, "cloneof", ""):
        parent_name = (current.cloneof or "").strip()
        if not parent_name or parent_name in seen:
            break
        parent = (
            DatMachine.objects.filter(dat=dat_file, name=parent_name)
            .only("name", "cloneof")
            .first()
        )
        if parent is None:
            break
        seen.add(parent_name)
        root = parent_name
        current = parent
    family = {root}
    frontier = [root]
    while frontier:
        children = list(
            DatMachine.objects.filter(
                dat=dat_file, cloneof__in=frontier
            ).values_list("name", flat=True)
        )
        frontier = []
        for child in children:
            if child in family:
                continue
            family.add(child)
            frontier.append(child)
    return family


def _member_expected_match(info, expected) -> bool:
    if expected is None:
        return True
    if expected.size is not None and info.file_size != expected.size:
        return False
    if expected.crc:
        crc = f"{info.CRC & 0xFFFFFFFF:08X}"
        if crc.upper() != expected.crc.upper():
            return False
    return True


def _complete_arcade_from_owned(game, *, apply: bool = True) -> CompleteSetResult:
    from apps.dats.mame_catalogue import arcade_set_definition
    from apps.library.arcade import (
        arcade_archive_machine,
        arcade_container_game,
        arcade_disks,
        arcade_missing_disk_names,
        arcade_missing_member_names,
        arcade_missing_sample_names,
        arcade_sample_owner_game,
        arcade_sample_set,
        arcade_short_name,
    )
    from apps.library.importing import (
        _arcade_expected_members,
        _arcade_merge_member,
        _import_limits,
    )
    from apps.library.services import (
        ensure_platform_root,
        index_library_files,
        platform_library_path,
    )
    from apps.library.streaming import ZipMemberPayload

    platform = game.platform
    short_name = arcade_short_name(game)
    result = CompleteSetResult(game_id=game.pk)
    if not short_name:
        result.errors.append("Arcade game has no short name.")
        return result
    definition = arcade_set_definition(game)
    if definition is None:
        result.errors.append("No MAME set definition is available.")
        return result

    family_names = _clone_family_names(platform, short_name)
    candidate_ids = list(
        Game.objects.filter(
            platform=platform,
            status=Game.Status.OWNED,
            short_name__in=family_names,
        )
        .exclude(pk=game.pk)
        .values_list("pk", flat=True)
    )
    source_files: dict[int, GameFile] = {}
    for candidate in Game.objects.filter(pk__in=candidate_ids).select_related(
        "platform"
    ):
        container = arcade_container_game(candidate)
        for game_file in container.files.select_related("root").prefetch_related(
            "members"
        ):
            source_files[game_file.pk] = game_file

    rom_sources: dict[str, tuple[GameFile, str]] = {}
    sample_sources: dict[str, tuple[GameFile, str]] = {}
    disk_sources: dict[str, GameFile] = {}
    destination_dir = platform_library_path(platform)
    archive_short = arcade_archive_machine(game)
    destination_zip = destination_dir / f"{archive_short}.zip"
    destination_zip_resolved = destination_zip.resolve()

    for game_file in source_files.values():
        try:
            source_path = game_file.full_path.resolve()
        except OSError:
            source_path = Path(game_file.full_path)
        extension = (game_file.extension or source_path.suffix).lower()
        members = list(game_file.members.all())
        if extension == ".zip":
            if source_path == destination_zip_resolved:
                continue
            for member in members:
                if member.status != GameFileMember.Status.VALID:
                    continue
                key = (member.name or "").casefold()
                if not key:
                    continue
                if member.expected_state == "sample":
                    sample_sources.setdefault(key, (game_file, member.name))
                else:
                    rom_sources.setdefault(key, (game_file, member.name))
        elif extension == ".chd":
            if game_file.validation != GameFile.Validation.VALID:
                continue
            stem = Path(game_file.file_name or source_path.name).stem.casefold()
            disk_sources.setdefault(stem, game_file)
            for member in members:
                if member.status == GameFileMember.Status.VALID and member.name:
                    disk_sources.setdefault(member.name.casefold(), game_file)

    written_paths: list[Path] = []
    max_bytes, _max_members = _import_limits()

    def source_member_info(game_file: GameFile, member_name: str):
        path = Path(game_file.full_path)
        try:
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo(member_name)
                return path, info
        except (KeyError, OSError, zipfile.BadZipFile):
            return None, None

    missing_rom_names = [
        name
        for name in arcade_missing_member_names(game)
        if name not in {disk.name for disk in arcade_disks(game)}
    ]
    expected_members = _arcade_expected_members(game)
    for name in missing_rom_names:
        source = rom_sources.get(name.casefold())
        if source is None:
            result.skipped.append(name)
            continue
        source_file, member_name = source
        source_path, info = source_member_info(source_file, member_name)
        expected = expected_members.get(name)
        if (
            source_path is None
            or info is None
            or not _member_expected_match(info, expected)
        ):
            result.skipped.append(name)
            continue
        if not apply:
            result.written.append(str(destination_zip))
            continue
        payload = ZipMemberPayload(
            source_path, info, name, max_bytes=max_bytes
        )
        try:
            changed = _arcade_merge_member(
                destination_zip,
                name,
                payload,
                platform.compression_level,
                expected=expected,
            )
        except Exception as exc:  # noqa: BLE001 - report per member
            result.errors.append(f"{name}: {exc}")
            continue
        if changed:
            result.written.append(name)
            if destination_zip not in written_paths:
                written_paths.append(destination_zip)
        else:
            result.skipped.append(name)

    missing_disks = list(arcade_missing_disk_names(game))
    for disk_name in missing_disks:
        source_file = disk_sources.get(disk_name.casefold())
        if source_file is None:
            result.skipped.append(f"{disk_name}.chd")
            continue
        source_path = Path(source_file.full_path)
        destination = (
            destination_dir / archive_short / f"{disk_name}.chd"
        )
        try:
            if source_path.resolve() == destination.resolve():
                result.skipped.append(f"{disk_name}.chd")
                continue
        except OSError:
            pass
        if not apply:
            result.written.append(str(destination))
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            temp = destination.with_name(f"{destination.name}.part")
            try:
                shutil.copy2(source_path, temp)
                os.replace(temp, destination)
            except OSError as exc:
                temp.unlink(missing_ok=True)
                result.errors.append(f"{disk_name}.chd: {exc}")
                continue
            result.written.append(f"{disk_name}.chd")
            if destination not in written_paths:
                written_paths.append(destination)

    sample_set, _sample_names = arcade_sample_set(game)
    missing_samples = list(arcade_missing_sample_names(game))
    if missing_samples and sample_set:
        sample_destination = destination_dir / "samples" / f"{sample_set}.zip"
        sample_owner = arcade_sample_owner_game(game)
        sample_family = _clone_family_names(platform, sample_owner.short_name or sample_set)
        if sample_owner.pk != game.pk:
            sample_candidate_ids = list(
                Game.objects.filter(
                    platform=platform,
                    status=Game.Status.OWNED,
                    short_name__in=sample_family,
                )
                .exclude(pk=game.pk)
                .values_list("pk", flat=True)
            )
            for candidate in Game.objects.filter(
                pk__in=sample_candidate_ids
            ).select_related("platform"):
                container = arcade_container_game(candidate)
                for game_file in container.files.select_related(
                    "root"
                ).prefetch_related("members"):
                    if (game_file.extension or "").lower() != ".zip":
                        continue
                    for member in game_file.members.all():
                        if (
                            member.status == GameFileMember.Status.VALID
                            and member.expected_state == "sample"
                        ):
                            sample_sources.setdefault(
                                (member.name or "").casefold(),
                                (game_file, member.name),
                            )
        for name in missing_samples:
            source = sample_sources.get(name.casefold())
            if source is None:
                result.skipped.append(f"{sample_set}/{name}")
                continue
            source_file, member_name = source
            source_path, info = source_member_info(source_file, member_name)
            if source_path is None or info is None:
                result.skipped.append(f"{sample_set}/{name}")
                continue
            if not apply:
                result.written.append(str(sample_destination))
                continue
            payload = ZipMemberPayload(
                source_path, info, name, max_bytes=max_bytes
            )
            try:
                changed = _arcade_merge_member(
                    sample_destination,
                    name,
                    payload,
                    platform.compression_level,
                )
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"samples/{sample_set}/{name}: {exc}")
                continue
            if changed:
                result.written.append(f"samples/{sample_set}/{name}")
                if sample_destination not in written_paths:
                    written_paths.append(sample_destination)
            else:
                result.skipped.append(f"samples/{sample_set}/{name}")

    if apply and written_paths:
        root = ensure_platform_root(platform)
        index_library_files(
            root,
            written_paths,
            compute_hashes=True,
            fetch_covers=False,
            refresh_completion=False,
        )
    return result


def _complete_multipart_from_owned(game, *, apply: bool = True) -> CompleteSetResult:
    from apps.games.titles import release_part_marker
    from apps.library.parts import (
        missing_part_markers,
        release_source_name,
    )
    from apps.library.services import (
        ensure_platform_root,
        index_library_files,
    )

    platform = game.platform
    result = CompleteSetResult(game_id=game.pk)
    missing = missing_part_markers(game)
    if not missing:
        return result
    root = ensure_platform_root(platform)
    destination_dir = Path(root.path)
    candidate_games = Game.objects.filter(
        platform=platform, status=Game.Status.OWNED
    ).exclude(pk=game.pk)
    if game.variant_group:
        candidate_games = candidate_games.filter(
            variant_group=game.variant_group
        )
    else:
        candidate_games = candidate_games.filter(title=game.title)
    remaining = set(missing)
    written_paths: list[Path] = []
    source_rows = (
        GameFile.objects.filter(game__in=candidate_games)
        .select_related("root")
        .order_by("pk")
    )
    for source_file in source_rows:
        if not remaining:
            break
        marker = release_part_marker(release_source_name(source_file))
        if marker not in remaining:
            continue
        source_path = Path(source_file.full_path)
        if not source_path.is_file():
            continue
        destination = destination_dir / source_file.relative_path
        try:
            if source_path.resolve() == destination.resolve():
                continue
        except OSError:
            pass
        if not apply:
            result.written.append(str(destination))
            remaining.discard(marker)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_name(f"{destination.name}.part")
        try:
            shutil.copy2(source_path, temp)
            os.replace(temp, destination)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            result.errors.append(f"{source_file.file_name}: {exc}")
            continue
        result.written.append(source_file.file_name)
        remaining.discard(marker)
        written_paths.append(destination)
    for marker in sorted(remaining):
        result.skipped.append(marker)
    if apply and written_paths:
        index_library_files(
            root,
            written_paths,
            compute_hashes=True,
            fetch_covers=False,
            refresh_completion=False,
        )
        destination_paths = []
        for destination in written_paths:
            try:
                destination_paths.append(
                    str(destination.relative_to(Path(root.path)))
                )
            except ValueError:
                continue
        copied_ids = list(
            GameFile.objects.filter(
                root=root, relative_path__in=destination_paths
            ).values_list("pk", flat=True)
        )
        if copied_ids:
            GameFile.objects.filter(pk__in=copied_ids).update(game=game)
            from apps.core.search import reindex_file_ids

            reindex_file_ids(set(copied_ids))
    return result


def complete_game_from_owned(game, *, apply: bool = True) -> CompleteSetResult:
    """Copy missing files from another owned game in the same family."""
    platform = getattr(game, "platform", None)
    if platform is None:
        return CompleteSetResult(
            game_id=game.pk, errors=["Game has no platform."]
        )
    if is_mame_platform(platform):
        return _complete_arcade_from_owned(game, apply=apply)
    return _complete_multipart_from_owned(game, apply=apply)


__all__ = [
    "CompleteSetResult",
    "auto_complete_platform_sets",
    "complete_game_from_owned",
    "missing_files_for_game",
    "refresh_game_completion",
    "refresh_games_completion",
    "refresh_platform_completion",
]
