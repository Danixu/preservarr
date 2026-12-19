"""Safe association of the legacy Libretro Arcade catalogue to MAME machines.

The old consolidated Libretro ``MAME.dat`` stored human titles as ``game``
names and ``<short_name>.zip`` as ROM names.  The MAME catalogue instead has
one catalogue row per machine (``short_name``) with the machine description as
display title.  This module previews and prepares that association without
deleting any physical library file:

* files are associated by ZIP/short name and CRC;
* a previous ``Game`` row is preserved only when the association is
  unambiguous;
* unmatched files stay in the library and become unmatched ("sin
  identificar") instead of being deleted.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from apps.dats.models import DatFile, DatGame
from apps.games.models import Game
from apps.games.titles import (
    clean_title,
    normalize_release_title,
)
from apps.library.models import GameFile


@dataclass(frozen=True, slots=True)
class TargetMachine:
    """Minimal machine metadata needed during the migration preview."""

    name: str
    description: str = ""
    cloneof: str = ""
    romof: str = ""
    is_bios: bool = False
    is_device: bool = False
    runnable: bool = True

    @property
    def title(self) -> str:
        return (self.description or self.name or "").strip() or self.name


def _fold(value: str | None) -> str:
    return (value or "").strip().casefold()


def _entry_stem(value: str) -> str:
    return Path((value or "").strip()).stem.casefold()


def _is_eligible_machine(machine) -> bool:
    return bool(
        getattr(machine, "runnable", True)
        and not getattr(machine, "is_bios", False)
        and not getattr(machine, "is_device", False)
        and (getattr(machine, "name", "") or "").strip()
    )


def target_machines_from_parsed(parsed) -> dict[str, TargetMachine]:
    """Eligible runnable MAME machines from a parsed ListXML/DAT."""
    result: dict[str, TargetMachine] = {}
    for machine in getattr(parsed, "machines", ()) or ():
        if not _is_eligible_machine(machine):
            continue
        result[machine.name] = TargetMachine(
            name=machine.name,
            description=getattr(machine, "description", ""),
            cloneof=getattr(machine, "cloneof", ""),
            romof=getattr(machine, "romof", ""),
            is_bios=bool(getattr(machine, "is_bios", False)),
            is_device=bool(getattr(machine, "is_device", False)),
            runnable=bool(getattr(machine, "runnable", True)),
        )
    return result


def target_machines_from_dat(dat_file) -> dict[str, TargetMachine]:
    """Eligible runnable MAME machines persisted for a DAT."""
    if dat_file is None:
        return {}
    result: dict[str, TargetMachine] = {}
    for machine in dat_file.machines.all():
        if not _is_eligible_machine(machine):
            continue
        result[machine.name] = TargetMachine(
            name=machine.name,
            description=machine.description,
            cloneof=machine.cloneof,
            romof=machine.romof,
            is_bios=machine.is_bios,
            is_device=machine.is_device,
            runnable=machine.runnable,
        )
    return result


def legacy_libretro_dat(platform) -> DatFile | None:
    """Return the old Libretro Arcade DAT if the platform still uses it."""
    from apps.dats.mame_source import is_mame_platform

    if not is_mame_platform(platform):
        return None
    dat_file = getattr(platform, "dat_file", None)
    if dat_file is None or dat_file.pk is None:
        return None
    if dat_file.source != DatFile.Source.LIBRETRO:
        return None
    if dat_file.machines.exists():
        return None
    return dat_file


def is_legacy_libretro_catalogue(platform) -> bool:
    return legacy_libretro_dat(platform) is not None


def _old_entry_indexes(dat_file):
    exact: dict[str, list[DatGame]] = {}
    releases: dict[str, list[DatGame]] = {}
    cleaned: dict[str, list[DatGame]] = {}
    by_crc: dict[str, list[DatGame]] = {}
    if dat_file is None:
        return exact, releases, cleaned, by_crc
    for entry in dat_file.entries.all():
        name = entry.name or ""
        exact.setdefault(name, []).append(entry)
        releases.setdefault(normalize_release_title(name), []).append(entry)
        cleaned.setdefault(fold_title(clean_title(name)), []).append(entry)
        crc = (entry.crc or "").strip().upper()
        if crc:
            by_crc.setdefault(crc, []).append(entry)
    return exact, releases, cleaned, by_crc


def fold_title(value: str) -> str:
    return _fold(value)


def _entry_target_names(entries, target_by_fold: dict[str, str]) -> set[str]:
    names: set[str] = set()
    for entry in entries:
        for raw in (entry.rom_name, entry.name):
            target = target_by_fold.get(_entry_stem(raw))
            if target:
                names.add(target)
    return names


def _file_info(game_file: GameFile) -> dict:
    return {
        "id": game_file.pk,
        "name": game_file.file_name,
        "relative_path": game_file.relative_path,
        "crc32": game_file.crc32 or "",
    }


def _game_info(game: Game, file_count: int) -> dict:
    return {
        "id": game.pk,
        "title": game.title,
        "short_name": game.short_name or "",
        "file_count": file_count,
    }


def plan_arcade_migration(platform, parsed=None, *, target_machines=None) -> dict:
    """Preview how legacy Arcade games/files associate to MAME machines.

    ``parsed`` should be the target MAME ListXML/DAT being previewed.  When
    omitted, persisted ``DatMachine`` rows of the platform's primary DAT are
    used.
    """
    legacy = legacy_libretro_dat(platform)
    if target_machines is None:
        if parsed is not None:
            target_machines = target_machines_from_parsed(parsed)
        else:
            target_machines = target_machines_from_dat(
                getattr(platform, "dat_file", None)
            )
    target_by_fold = {
        _fold(name): name for name in target_machines
    }

    target_entry_crc: dict[str, set[str]] = {}
    if parsed is not None:
        for entry in getattr(parsed, "entries", ()) or ():
            machine = getattr(entry, "name", "")
            if machine not in target_machines:
                continue
            crc = (getattr(entry, "crc", "") or "").strip().upper()
            if crc:
                target_entry_crc.setdefault(crc, set()).add(machine)

    old_exact, old_releases, old_cleaned, old_by_crc = _old_entry_indexes(
        legacy
    )

    games = list(
        Game.objects.filter(platform=platform)
        .prefetch_related("files")
        .order_by("pk")
    )
    files = list(
        GameFile.objects.filter(root__platform=platform)
        .select_related("root")
        .order_by("pk")
    )
    files_by_game: dict[int, list[GameFile]] = {}
    for game_file in files:
        if game_file.game_id:
            files_by_game.setdefault(game_file.game_id, []).append(game_file)

    proposals: dict[int, dict] = {}
    ambiguous: list[dict] = []
    for game in games:
        title_fold = _fold(game.title)
        strong: set[str] = set()
        weak: set[str] = set()
        reasons: dict[str, str] = {}

        def add(target: str, reason: str, *, strong_signal: bool) -> None:
            if target not in target_machines:
                return
            (strong if strong_signal else weak).add(target)
            reasons.setdefault(target, reason)

        direct = target_by_fold.get(_fold(game.short_name))
        if direct:
            add(direct, "short_name", strong_signal=True)
        name_match = target_by_fold.get(title_fold)
        if name_match:
            add(name_match, "title", strong_signal=True)
        for target_name, machine in target_machines.items():
            if _fold(machine.title) == title_fold:
                add(target_name, "description", strong_signal=True)

        game_files = files_by_game.get(game.pk, [])
        for game_file in game_files:
            stem_target = target_by_fold.get(
                _entry_stem(game_file.file_name or game_file.relative_path)
            )
            if stem_target:
                add(stem_target, "zip_name", strong_signal=True)
            crc = (game_file.crc32 or "").strip().upper()
            if crc:
                for entry in old_by_crc.get(crc, ()):
                    for target_name in _entry_target_names(
                        [entry], target_by_fold
                    ):
                        add(target_name, "crc", strong_signal=False)
                for target_name in target_entry_crc.get(crc, ()):
                    add(target_name, "rom_crc", strong_signal=False)

        related_entries = []
        related_entries.extend(old_exact.get(game.title, ()))
        related_entries.extend(
            old_releases.get(normalize_release_title(game.title), ())
        )
        related_entries.extend(
            old_cleaned.get(fold_title(clean_title(game.title)), ())
        )
        for target_name in _entry_target_names(
            related_entries, target_by_fold
        ):
            add(target_name, "legacy_dat", strong_signal=False)

        if len(strong) == 1:
            chosen = next(iter(strong))
        elif not strong and len(weak) == 1:
            chosen = next(iter(weak))
        else:
            chosen = ""
        if chosen:
            proposals[game.pk] = {
                "game": game,
                "short_name": chosen,
                "reason": reasons.get(chosen, ""),
                "files": game_files,
            }
        else:
            candidates = sorted(strong or weak)
            if candidates:
                ambiguous.append(
                    {
                        "game": _game_info(game, len(game_files)),
                        "candidates": candidates,
                    }
                )

    # Resolve many-old-games-to-one-machine conflicts.  An already identified
    # row (short_name already set) wins; otherwise the association is not
    # unambiguous and is left for the user.
    by_target: dict[str, list[dict]] = {}
    for proposal in proposals.values():
        by_target.setdefault(proposal["short_name"], []).append(proposal)
    matched_by_game: dict[int, dict] = {}
    conflicts: list[dict] = []
    for target_name, entries in by_target.items():
        if len(entries) == 1:
            matched_by_game[entries[0]["game"].pk] = entries[0]
            continue
        identified = [
            entry
            for entry in entries
            if entry["game"].short_name == target_name
        ]
        if len(identified) == 1:
            matched_by_game[identified[0]["game"].pk] = identified[0]
            for entry in entries:
                if entry is identified[0]:
                    continue
                ambiguous.append(
                    {
                        "game": _game_info(
                            entry["game"], len(entry["files"])
                        ),
                        "candidates": [target_name],
                    }
                )
            continue
        conflict = {
            "short_name": target_name,
            "title": target_machines[target_name].title,
            "games": [
                _game_info(entry["game"], len(entry["files"]))
                for entry in entries
            ],
        }
        conflicts.append(conflict)
        for entry in entries:
            ambiguous.append(
                {
                    "game": _game_info(entry["game"], len(entry["files"])),
                    "candidates": [target_name],
                }
            )

    matched_items = []
    matched_targets: set[str] = set()
    matched_game_ids: set[int] = set()
    for game_id, proposal in sorted(
        matched_by_game.items(),
        key=lambda item: (
            item[1]["short_name"].casefold(),
            item[0],
        ),
    ):
        game = proposal["game"]
        target_name = proposal["short_name"]
        matched_targets.add(target_name)
        matched_game_ids.add(game_id)
        matched_items.append(
            {
                "short_name": target_name,
                "title": target_machines[target_name].title,
                "game_id": game.pk,
                "current_title": game.title,
                "reason": proposal["reason"],
                "files": [
                    _file_info(game_file)
                    for game_file in proposal["files"]
                ],
            }
        )

    matched_by_game_pk = {
        item["game_id"]: item["short_name"] for item in matched_items
    }
    file_items = []
    matched_file_ids: set[int] = set()
    for game_file in files:
        target_name = ""
        reason = ""
        if game_file.game_id in matched_by_game_pk:
            target_name = matched_by_game_pk[game_file.game_id]
            reason = "linked_game"
        else:
            stem_target = target_by_fold.get(
                _entry_stem(game_file.file_name or game_file.relative_path)
            )
            if stem_target:
                target_name = stem_target
                reason = "zip_name"
            else:
                crc = (game_file.crc32 or "").strip().upper()
                candidates = set()
                for entry in old_by_crc.get(crc, ()):
                    candidates.update(
                        _entry_target_names([entry], target_by_fold)
                    )
                candidates.update(target_entry_crc.get(crc, ()))
                if len(candidates) == 1:
                    target_name = next(iter(candidates))
                    reason = "crc"
        if target_name:
            matched_file_ids.add(game_file.pk)
        file_items.append(
            {
                **_file_info(game_file),
                "game_id": game_file.game_id,
                "target_short_name": target_name,
                "reason": reason,
            }
        )

    unmatched_games = []
    for game in games:
        game_files = files_by_game.get(game.pk, [])
        if game.pk in matched_game_ids:
            continue
        if any(
            item["game"]["id"] == game.pk for item in ambiguous
        ):
            continue
        unmatched_games.append(_game_info(game, len(game_files)))
    ambiguous_items = [item["game"] for item in ambiguous]
    unmatched_files = [
        item for item in file_items if item["id"] not in matched_file_ids
    ]
    matched_files = [
        item for item in file_items if item["id"] in matched_file_ids
    ]

    return {
        "legacy": legacy is not None,
        "source": legacy.source if legacy is not None else "",
        "source_name": legacy.name if legacy is not None else "",
        "old_entries": (
            legacy.entry_count if legacy is not None else 0
        ),
        "target_machines": len(target_machines),
        "matched": matched_items,
        "unmatched_games": unmatched_games,
        "ambiguous_games": ambiguous_items,
        "conflicts": conflicts,
        "files": file_items,
        "matched_files": matched_files,
        "unmatched_files": unmatched_files,
        "counts": {
            "matched_games": len(matched_items),
            "unmatched_games": len(unmatched_games),
            "ambiguous_games": len(ambiguous_items),
            "conflicts": len(conflicts),
            "matched_machines": len(matched_targets),
            "unmatched_machines": len(target_machines) - len(matched_targets),
            "files": len(file_items),
            "matched_files": len(matched_files),
            "unmatched_files": len(unmatched_files),
        },
    }


def prepare_legacy_arcade_games(platform, parsed) -> dict | None:
    """Persist unambiguous legacy associations as ``Game.short_name``.

    Called before the new MAME DAT replaces the legacy Libretro entries so the
    sync that follows can keep the exact same ``Game`` rows (status, covers,
    metadata and linked files).
    """
    from apps.dats.mame_source import is_mame_platform

    if not is_mame_platform(platform):
        return None
    target_machines = target_machines_from_parsed(parsed)
    if not target_machines:
        return None
    plan = plan_arcade_migration(
        platform, parsed=parsed, target_machines=target_machines
    )
    assignments = {
        item["game_id"]: item["short_name"] for item in plan["matched"]
    }
    if not assignments:
        return plan
    # Temporarily clear existing short names so a machine version switch can
    # never trip the per-platform uniqueness constraint while reassigning.
    Game.objects.filter(platform=platform).exclude(short_name="").update(
        short_name=""
    )
    for game_id, short_name in assignments.items():
        Game.objects.filter(pk=game_id).update(short_name=short_name)
    return plan


__all__ = [
    "TargetMachine",
    "is_legacy_libretro_catalogue",
    "legacy_libretro_dat",
    "plan_arcade_migration",
    "prepare_legacy_arcade_games",
    "target_machines_from_dat",
    "target_machines_from_parsed",
]
