"""Multi-disc set detection and playlist generation for library imports."""

from __future__ import annotations

import re
from pathlib import Path

from django.utils.translation import gettext as _

from apps.dats.models import DatGame
from apps.games.titles import normalize_dat_title, normalize_release_title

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
_DISC_TAG = re.compile(
    r"(?i)\b(?:disc|disk|cd|side|part|tape)\s*([a-z0-9]+)"
)
_SAFE_NAME = re.compile(r'[\x00-\x1f<>:"|?*]')


def _safe_name(value: str) -> str:
    return _SAFE_NAME.sub("_", Path(value).name).strip() or "game"


def _natural_key(value: str) -> tuple:
    parts = re.split(r"(\d+)", value.casefold())
    return tuple(int(part) if part.isdigit() else part for part in parts)


def disc_sort_key(path: Path) -> tuple:
    """Sort discs by their disc/side/part marker, then by file name."""
    match = _DISC_TAG.search(path.stem)
    marker = match.group(1).casefold() if match else ""
    if marker.isdigit():
        marker_key = (0, int(marker))
    elif marker:
        marker_key = (1, marker)
    else:
        marker_key = (2, "")
    return marker_key, _natural_key(path.name)


def _expected_discs(game) -> int:
    dat_file = getattr(game.platform, "dat_file", None)
    if dat_file is None:
        return 0
    target = normalize_release_title(game.title)
    return sum(
        1
        for name in DatGame.objects.filter(dat=dat_file).values_list(
            "name", flat=True
        )
        if _DISC_TAG.search(name)
        and normalize_release_title(name) == target
    )


def _candidate_discs(game, written_paths) -> list[Path]:
    """Find all disc files of this game beside the written files."""
    key = normalize_dat_title(game.title)
    parents = {path.parent for path in written_paths if path.parent.is_dir()}
    candidates: set[Path] = set()
    for parent in parents:
        try:
            entries = list(parent.iterdir())
        except OSError:
            continue
        for path in entries:
            if not path.is_file() or path.suffix.lower() not in DISC_EXTENSIONS:
                continue
            if normalize_dat_title(path.stem) != key:
                continue
            candidates.add(path)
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


def ensure_playlist(game, written_paths) -> tuple[Path | None, str]:
    """Create/update an ``.m3u`` for a multi-disc game.

    Returns the playlist path (or ``None`` when there is only one disc) and a
    warning when the imported discs do not cover every DAT disc entry.
    """
    written_paths = [Path(path) for path in written_paths if path.exists()]
    discs = _candidate_discs(game, written_paths)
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
    playlist = parent / f"{_safe_name(game.title)}.m3u"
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


__all__ = [
    "DISC_EXTENSIONS",
    "disc_sort_key",
    "ensure_playlist",
]
