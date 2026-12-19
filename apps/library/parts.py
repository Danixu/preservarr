"""Shared multi-part release helpers (discs, sides, tapes and parts)."""

from __future__ import annotations

from pathlib import Path

from apps.dats.index import DatIndex
from apps.games.titles import release_part_marker


def release_source_name(game_file) -> str:
    """Return the name that identifies the release part for a library file.

    CHD files store internal track labels such as ``Track 1`` in
    ``archive_member``; those labels never identify a separate disc.
    """
    extension = (
        getattr(game_file, "extension", "")
        or Path(getattr(game_file, "file_name", "") or "").suffix
    ).lower()
    archive_member = getattr(game_file, "archive_member", "") or ""
    if archive_member and extension in {".zip", ".7z"}:
        return archive_member
    return getattr(game_file, "file_name", "") or ""


def expected_part_markers(game, *, index=None) -> set[str]:
    """Part markers that the DAT defines for this game."""
    if index is None:
        index = DatIndex.for_platform(game.platform)
    markers = set()
    short_name = getattr(game, "short_name", "") or ""
    entries = (
        index.entries_for_game(
            game.title, getattr(game, "variant_group", "") or "",
            short_name=short_name,
        )
        if short_name
        else index.entries_for_title(game.title)
    )
    for entry in entries:
        marker = release_part_marker(entry.name)
        if marker:
            markers.add(marker)
    return markers


def owned_part_markers(game, *, files=None, index=None) -> set[str]:
    """Part markers already present among the game's library files."""
    if files is None:
        files = list(game.files.all())
    markers = set()
    for game_file in files:
        source = release_source_name(game_file)
        marker = release_part_marker(source)
        if not marker and index is not None:
            entry = index.match_file(
                crc=getattr(game_file, "crc32", "") or "",
                source_name=source,
                variant_group=getattr(game, "variant_group", "") or "",
                short_name=getattr(game, "short_name", "") or "",
            )
            if entry is not None:
                marker = release_part_marker(entry.name)
        if marker:
            markers.add(marker)
    return markers


def missing_part_markers(game, *, files=None, index=None) -> set[str]:
    """Parts the DAT expects for a multi-part release but are not in the library."""
    if index is None:
        index = DatIndex.for_platform(game.platform)
    expected = expected_part_markers(game, index=index)
    if len(expected) < 2:
        return set()
    owned = owned_part_markers(game, files=files, index=index)
    return expected - owned


def release_part_value(release) -> str:
    """Part marker named by an indexer release, if any."""
    for value in (
        getattr(release, "title", ""),
        getattr(release, "filename", ""),
    ):
        marker = release_part_marker(value or "")
        if marker:
            return marker
    return ""


def release_supplies_missing_part(release, missing_markers: set[str]) -> bool:
    """Whether a release can provide one of the missing parts."""
    marker = release_part_value(release)
    return not marker or marker in missing_markers


def game_has_files(game) -> bool:
    """Whether a game has its own files or the archive of a merged parent."""
    from apps.dats.mame_source import is_mame_platform

    platform = getattr(game, "platform", None)
    if platform is not None and is_mame_platform(platform):
        from apps.library.arcade import arcade_container_game

        container = arcade_container_game(game)
        if container.pk != getattr(game, "pk", None):
            return container.files.exists()
    return game.files.exists()


def game_is_incomplete(game, *, files=None, index=None) -> bool:
    """Whether an owned game still needs a missing part or set member."""
    from apps.dats.mame_source import is_mame_platform

    platform = getattr(game, "platform", None)
    if platform is not None and is_mame_platform(platform):
        from apps.library.arcade import arcade_set_incomplete

        return arcade_set_incomplete(game, files=files)
    return bool(missing_part_markers(game, files=files, index=index))


def release_supplies_missing(game, release, missing_markers=None) -> bool:
    """Whether ``release`` can supply what the game is missing."""
    from apps.dats.mame_source import is_mame_platform
    from apps.library.arcade import release_supplies_missing_arcade

    platform = getattr(game, "platform", None)
    if platform is not None and is_mame_platform(platform):
        return release_supplies_missing_arcade(
            game, release, missing_markers
        )
    if missing_markers is None:
        missing_markers = missing_part_markers(game)
    return release_supplies_missing_part(release, missing_markers)


__all__ = [
    "expected_part_markers",
    "game_has_files",
    "game_is_incomplete",
    "missing_part_markers",
    "owned_part_markers",
    "release_part_value",
    "release_supplies_missing",
    "release_supplies_missing_part",
    "release_source_name",
]
