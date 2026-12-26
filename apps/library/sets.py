"""Multi-disc set detection and playlist generation for library imports."""

from __future__ import annotations

import re
from pathlib import Path

from django.utils.translation import gettext as _

from apps.games.titles import release_part_sort_key
from apps.library.naming import safe_name
from apps.library.parts import expected_part_markers

DISC_EXTENSIONS = {
    ".chd",
    ".iso",
    ".cue",
    ".gdi",
    ".cdi",
    ".pbp",
    ".cso",
    ".zso",
    ".bin",
}
def _natural_key(value: str) -> tuple:
    parts = re.split(r"(\d+)", value.casefold())
    return tuple(int(part) if part.isdigit() else part for part in parts)


def disc_sort_key(path: Path) -> tuple:
    """Sort discs by their disc/side/part marker, then by file name."""
    return release_part_sort_key(path.stem), _natural_key(path.name)


def _expected_discs(game) -> int:
    return len(expected_part_markers(game))


def _game_disc_paths(game) -> list[Path]:
    """Return indexed disc image files for ``game`` that still exist."""
    from apps.library.models import GameFile

    rows = (
        GameFile.objects.filter(game=game, ignored=False)
        .select_related("root")
        .only("relative_path", "extension", "root__path")
    )
    candidates: set[Path] = set()
    for game_file in rows:
        suffix = (game_file.extension or "").lower()
        if not suffix:
            suffix = Path(game_file.relative_path).suffix.lower()
        if suffix not in DISC_EXTENSIONS:
            continue
        path = Path(game_file.root.path) / game_file.relative_path
        try:
            if path.is_file():
                candidates.add(path)
        except OSError:
            continue
    if not candidates:
        return []

    # A CUE/GDI descriptor is the entry point; its BIN tracks should not also
    # be listed in the playlist.
    descriptors = {
        path for path in candidates if path.suffix.lower() != ".bin"
    }
    if descriptors:
        candidates = descriptors
    return sorted(candidates, key=disc_sort_key)


def ensure_playlist(game) -> tuple[Path | None, str]:
    """Create/update an ``.m3u`` from the indexed ``GameFile`` rows.

    Returns the playlist path (or ``None`` when there is only one disc) and a
    warning when the indexed discs do not cover every DAT disc entry.
    """
    discs = _game_disc_paths(game)
    if not discs:
        return None, ""
    expected = _expected_discs(game)

    if len(discs) < 2:
        if expected > len(discs):
            return None, _(
                "%(game)s: only %(found)s of %(total)s discs are present."
            ) % {
                "game": game.title,
                "found": len(discs),
                "total": expected,
            }
        return None, ""

    parent = discs[0].parent
    playlist = parent / f"{safe_name(game.title, fallback='game')}.m3u"
    content = "".join(f"{path.name}\n" for path in discs)
    try:
        if not playlist.exists() or playlist.read_text(encoding="utf-8") != content:
            playlist.write_text(content, encoding="utf-8")
    except OSError:
        return None, _("%(game)s: could not write the .m3u playlist.") % {
            "game": game.title
        }

    warning = ""
    if expected > len(discs):
        warning = _(
            "%(game)s: playlist includes %(found)s of %(total)s discs."
        ) % {
            "game": game.title,
            "found": len(discs),
            "total": expected,
        }
    return playlist, warning


def ensure_playlists_for_games(
    game_ids,
) -> tuple[list[Path], list[str]]:
    """Update playlists for a batch of indexed games.

    Only games whose indexed files include disc-image extensions are queried,
    which keeps batch imports and Arcade ROM imports from doing unnecessary
    per-game work.
    """
    from apps.games.models import Game
    from apps.library.models import GameFile

    ids = {int(value) for value in game_ids if value is not None}
    if not ids:
        return [], []
    disc_game_ids: set[int] = set()
    rows = GameFile.objects.filter(
        game_id__in=ids, ignored=False
    ).values_list("game_id", "relative_path", "extension")
    for game_id, relative_path, extension in rows.iterator():
        suffix = (extension or "").lower()
        if not suffix:
            suffix = Path(relative_path or "").suffix.lower()
        if suffix in DISC_EXTENSIONS:
            disc_game_ids.add(game_id)
    if not disc_game_ids:
        return [], []
    playlists: list[Path] = []
    warnings: list[str] = []
    for game in Game.objects.filter(pk__in=disc_game_ids).select_related(
        "platform"
    ):
        playlist, warning = ensure_playlist(game)
        if playlist is not None:
            playlists.append(playlist)
        if warning:
            warnings.append(warning)
    return playlists, warnings


__all__ = [
    "DISC_EXTENSIONS",
    "disc_sort_key",
    "ensure_playlist",
    "ensure_playlists_for_games",
]
