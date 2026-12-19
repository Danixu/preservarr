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


def arcade_archive_machine(game) -> str:
    """Machine name owning the ZIP/CHD archive for this game/layout."""
    definition = arcade_set_definition(game)
    if (
        definition is not None
        and definition.archive_machine
        and definition.layout == "merged"
    ):
        return definition.archive_machine.strip()
    return arcade_short_name(game)


def arcade_container_game(game):
    """Parent Game that owns a merged set archive for a clone game."""
    if not arcade_is_game(game):
        return game
    definition = arcade_set_definition(game)
    if definition is None or definition.layout != "merged":
        return game
    archive = (definition.archive_machine or "").strip()
    if not archive or archive == arcade_short_name(game):
        return game
    from apps.games.models import Game

    parent = (
        Game.objects.filter(
            platform=game.platform, short_name=archive
        ).first()
    )
    return parent or game


def arcade_family_game_ids_for_platform(
    platform, short_names
) -> set[int]:
    """All catalogue Game ids in the merged parent/clone families."""
    if not is_mame_platform(platform):
        return set()
    names = {name.strip() for name in short_names if (name or "").strip()}
    if not names:
        return set()
    from apps.dats.mame_sets import MameSetResolver, normalize_set_layout
    from apps.dats.models import DatFile
    from apps.games.models import Game

    dat_file = DatFile.objects.filter(
        platform=platform, is_primary=True
    ).first()
    if dat_file is None:
        return set()
    try:
        layout = normalize_set_layout(
            getattr(platform, "set_layout", "non-merged")
        )
    except ValueError:
        layout = "non-merged"
    if layout != "merged":
        return set()
    resolver = MameSetResolver.from_dat_file(dat_file)
    family: set[str] = set()
    for name in names:
        if name in resolver.machines:
            family.update(resolver.clone_family(name))
    if not family:
        return set()
    return set(
        Game.objects.filter(
            platform=platform, short_name__in=family
        ).values_list("pk", flat=True)
    )


def _container_files(game, files=None) -> list:
    container = arcade_container_game(game)
    if container.pk != getattr(game, "pk", None):
        return list(container.files.all())
    if files is None:
        return list(game.files.all())
    return list(files)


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


def _arcade_resolver_for(game) -> tuple[object, str, str]:
    platform = getattr(game, "platform", None)
    short_name = arcade_short_name(game)
    if not arcade_is_game(game):
        return None, "", ""
    from apps.dats.mame_sets import MameSetResolver, normalize_set_layout
    from apps.dats.models import DatFile

    dat_file = DatFile.objects.filter(
        platform=platform, is_primary=True
    ).first()
    if dat_file is None:
        return None, short_name, "non-merged"
    try:
        layout = normalize_set_layout(
            getattr(platform, "set_layout", "non-merged")
        )
    except ValueError:
        layout = "non-merged"
    try:
        resolver = MameSetResolver.from_dat_file_machine(
            dat_file, short_name, layout=layout
        )
    except (KeyError, ValueError):
        return None, short_name, layout
    return resolver, short_name, layout


def arcade_sample_set(game) -> tuple[str, tuple[str, ...]]:
    resolver, short_name, _layout = _arcade_resolver_for(game)
    if resolver is None:
        return "", ()
    return resolver.sample_set(short_name)


def arcade_sample_owner_game(game):
    sample_set, names = arcade_sample_set(game)
    if not names:
        return game
    platform = getattr(game, "platform", None)
    if not sample_set or sample_set == arcade_short_name(game):
        return game
    from apps.games.models import Game

    owner = Game.objects.filter(
        platform=platform, short_name=sample_set
    ).first()
    return owner or game


def arcade_missing_sample_names(game, *, files=None) -> tuple[str, ...]:
    sample_set, names = arcade_sample_set(game)
    if not names:
        return ()
    owner = arcade_sample_owner_game(game)
    if owner.pk != getattr(game, "pk", None):
        files = list(owner.files.all())
    elif files is None:
        files = list(game.files.all())
    else:
        files = list(files)
    valid: set[str] = set()
    for game_file in files:
        for member in game_file.members.all():
            if (
                member.expected_state == "sample"
                and member.status == GameFileMember.Status.VALID
            ):
                valid.add(member.name.casefold())
    return tuple(
        name for name in names if name.casefold() not in valid
    )


def arcade_missing_disk_names(game, *, files=None) -> tuple[str, ...]:
    """Required CHD disk images not present as valid library files."""
    if not arcade_is_game(game):
        return ()
    files = _container_files(game, files)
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
    files = _container_files(game, files)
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
    files = _container_files(game, files)
    if not files:
        return False
    if any(
        game_file.validation != game_file.Validation.VALID
        for game_file in files
    ):
        return True
    if arcade_missing_sample_names(game, files=files):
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
    archive_short = arcade_archive_machine(game).casefold()
    full_names = {
        archive_short,
        f"{archive_short}.zip",
        f"{archive_short}.chd",
    }
    if identifiers & full_names:
        return "full", ""
    container = arcade_container_game(game)
    title_values = [
        (getattr(game, "title", "") or "").strip(),
        (getattr(container, "title", "") or "").strip(),
    ]
    titles = list(dict.fromkeys(value for value in title_values if value))
    title_norms = {normalize_loose_title(title) for title in titles}
    short_norm = normalize_loose_title(archive_short)
    if any(
        identifier == title.casefold()
        or identifier == f"{title.casefold()}.zip"
        for title in titles
        for identifier in identifiers
    ):
        return "full", ""
    normalized = {normalize_loose_title(value) for value in identifiers}
    if title_norms & normalized:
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
    "arcade_archive_machine",
    "arcade_container_game",
    "arcade_disks",
    "arcade_family_game_ids_for_platform",
    "arcade_game_for_member",
    "arcade_is_game",
    "arcade_member_names",
    "arcade_members",
    "arcade_missing_disk_names",
    "arcade_missing_member_names",
    "arcade_missing_sample_names",
    "arcade_release_match",
    "arcade_sample_owner_game",
    "arcade_sample_set",
    "arcade_set_incomplete",
    "arcade_short_name",
    "release_supplies_missing_arcade",
]
