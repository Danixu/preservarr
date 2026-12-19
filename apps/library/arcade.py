"""Shared helpers for Arcade/MAME set imports, search and completeness."""

from __future__ import annotations

from pathlib import Path

from apps.dats.mame_catalogue import arcade_set_definition
from apps.dats.mame_source import is_mame_platform
from apps.games.titles import normalize_loose_title
from apps.library.models import GameFileMember


def arcade_short_name(game) -> str:
    return (getattr(game, "short_name", "") or "").strip()


def arcade_is_game(game) -> bool:
    platform = getattr(game, "platform", None)
    return bool(
        platform is not None
        and is_mame_platform(platform)
        and arcade_short_name(game)
    )


def arcade_members(game):
    definition = arcade_set_definition(game)
    return definition.members if definition is not None else ()


def arcade_member_names(game) -> tuple[str, ...]:
    return tuple(member.name for member in arcade_members(game))


def arcade_disks(game):
    definition = arcade_set_definition(game)
    return definition.disks if definition is not None else ()


def _valid_member_names(files) -> set[str]:
    valid: set[str] = set()
    for game_file in files:
        for member in game_file.members.all():
            if member.status in {
                GameFileMember.Status.VALID,
                GameFileMember.Status.NODUMP,
            }:
                valid.add(member.name)
        if (
            game_file.validation == game_file.Validation.VALID
            and (game_file.extension or "").lower() == ".chd"
        ):
            valid.add(Path(game_file.file_name or game_file.relative_path).stem)
    return valid


def arcade_missing_disk_names(game, *, files=None) -> tuple[str, ...]:
    """Required CHD disk images not present as valid library files."""
    if not arcade_is_game(game):
        return ()
    files = list(game.files.all()) if files is None else list(files)
    valid = _valid_member_names(files)
    missing: list[str] = []
    for disk in arcade_disks(game):
        if not disk.required:
            continue
        if disk.name in valid or disk.name in missing:
            continue
        missing.append(disk.name)
    return tuple(missing)


def arcade_game_for_member(platform, *, rom_name: str = "", crc: str = ""):
    """Unique catalogue game whose set definition contains this member."""
    if not is_mame_platform(platform):
        return None
    key_name = Path(rom_name or "").name.casefold()
    key_crc = (crc or "").strip().upper()
    if not key_name and not key_crc:
        return None
    from apps.dats.mame_sets import MameSetResolver, normalize_set_layout
    from apps.dats.models import DatFile
    from apps.games.models import Game

    dat_file = DatFile.objects.filter(
        platform=platform, is_primary=True
    ).first()
    if dat_file is None:
        return None
    try:
        layout = normalize_set_layout(
            getattr(platform, "set_layout", "non-merged")
        )
    except ValueError:
        layout = "non-merged"
    resolver = MameSetResolver.from_dat_file(dat_file)
    matches = []
    games = (
        Game.objects.filter(platform=platform)
        .exclude(short_name="")
        .only("pk", "short_name")
    )
    for game in games:
        try:
            definition = resolver.definition(
                game.short_name, layout=layout
            )
        except (KeyError, ValueError):
            continue
        for member in definition.members:
            if member.is_disk:
                continue
            if key_name and member.name.casefold() != key_name:
                continue
            if (
                key_crc
                and member.crc
                and member.crc.casefold() != key_crc.casefold()
            ):
                continue
            matches.append(game)
            break
        if len(matches) > 1:
            return None
    return matches[0] if len(matches) == 1 else None


def arcade_missing_member_names(
    game, *, files=None
) -> tuple[str, ...]:
    """Required members marked missing by the last set verification."""
    platform = getattr(game, "platform", None)
    if platform is None or not is_mame_platform(platform):
        return ()
    if files is None:
        files = list(game.files.all())
    else:
        files = list(files)
    missing: list[str] = []
    seen: set[str] = set()
    for game_file in files:
        for member in game_file.members.all():
            if member.status != GameFileMember.Status.MISSING:
                continue
            if member.name not in seen:
                seen.add(member.name)
                missing.append(member.name)
    valid = _valid_member_names(files)
    for member in arcade_members(game):
        if not member.required:
            continue
        if member.name in valid or member.name in seen:
            continue
        seen.add(member.name)
        missing.append(member.name)
    for name in arcade_missing_disk_names(game, files=files):
        if name not in seen:
            seen.add(name)
            missing.append(name)
    return tuple(missing)


def arcade_set_incomplete(game, *, files=None) -> bool:
    """Whether an existing Arcade set is missing members or invalid."""
    platform = getattr(game, "platform", None)
    if platform is None or not is_mame_platform(platform):
        return False
    files = list(game.files.all()) if files is None else list(files)
    if not files:
        return False
    if any(
        game_file.validation != game_file.Validation.VALID
        for game_file in files
    ):
        return True
    return bool(arcade_missing_member_names(game, files=files))


def _release_identifiers(release) -> set[str]:
    identifiers: set[str] = set()
    values = (
        getattr(release, "filename", ""),
        getattr(release, "title", ""),
        getattr(release, "source_path", ""),
    )
    for value in values:
        if not value:
            continue
        base = Path(str(value).replace("\\", "/")).name.strip()
        if not base:
            continue
        current = base.casefold()
        identifiers.add(current)
        while current.endswith((".zip", ".7z", ".chd")):
            current = current[:-4]
            if current:
                identifiers.add(current)
    return identifiers


def arcade_release_match(game, release) -> tuple[str, str]:
    """Classify a release as a full set, one member, or something else.

    Returns ``("full", "")``, ``("member", member_name)`` or ``("", "")``.
    """
    if not arcade_is_game(game):
        return "", ""
    identifiers = _release_identifiers(release)
    if not identifiers:
        return "", ""
    short_name = arcade_short_name(game).casefold()
    full_names = {short_name, f"{short_name}.zip"}
    if identifiers & full_names:
        return "full", ""
    title = (getattr(game, "title", "") or "").strip()
    title_norm = normalize_loose_title(title)
    short_norm = normalize_loose_title(arcade_short_name(game))
    if title and any(
        identifier == title.casefold()
        or identifier == f"{title.casefold()}.zip"
        for identifier in identifiers
    ):
        return "full", ""
    normalized = {normalize_loose_title(value) for value in identifiers}
    if title_norm and title_norm in normalized:
        return "full", ""
    if short_norm and short_norm in normalized:
        return "full", ""

    members = (*arcade_members(game), *arcade_disks(game))
    for member in members:
        name = member.name.casefold()
        if (
            name in identifiers
            or f"{name}.zip" in identifiers
            or f"{name}.chd" in identifiers
        ):
            return "member", member.name
    for member in members:
        target = normalize_loose_title(member.name)
        if target and target in normalized:
            return "member", member.name
    return "", ""


def release_supplies_missing_arcade(
    game, release, missing_names=None
) -> bool:
    """Whether a release can fill a missing member or complete the set."""
    platform = getattr(game, "platform", None)
    if platform is None or not is_mame_platform(platform):
        return True
    if missing_names is None:
        missing_names = arcade_missing_member_names(game)
    missing = set(missing_names)
    kind, name = arcade_release_match(game, release)
    if missing:
        if kind == "full":
            return True
        return kind == "member" and name in missing
    # No missing member names left, but the file is still invalid/extra/hash
    # mismatch: only replacing the whole set can repair it.
    return kind == "full"


__all__ = [
    "arcade_disks",
    "arcade_game_for_member",
    "arcade_is_game",
    "arcade_member_names",
    "arcade_members",
    "arcade_missing_disk_names",
    "arcade_missing_member_names",
    "arcade_release_match",
    "arcade_set_incomplete",
    "arcade_short_name",
    "release_supplies_missing_arcade",
]
