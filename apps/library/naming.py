"""Configurable naming rules for imported files."""

from __future__ import annotations

import re
from pathlib import Path

INVALID_NAME = re.compile(r'[\x00-\x1f<>:"|?*]')


def safe_name(value: str, *, fallback: str = "rom") -> str:
    return INVALID_NAME.sub("_", Path(str(value)).name).strip() or fallback


class _SafeValues(dict):
    def __missing__(self, key):
        return ""


def destination_names(platform, payload: Path, entry, game) -> tuple[str, str]:
    """Return the target stem and archive member for one payload."""
    from apps.core.models import AppSetting

    app_setting = AppSetting.get_solo()
    dat_stem = (
        Path(entry.rom_name or entry.name).stem
        if entry is not None
        else payload.stem
    )
    dat_member = (
        Path(entry.rom_name or entry.name).name
        if entry is not None
        else payload.name
    )
    style = (
        app_setting.import_naming
        if app_setting.rename_files
        else AppSetting.ImportNaming.ORIGINAL
    )
    pattern = (
        (app_setting.import_name_pattern or "").strip()
        if app_setting.rename_files
        else ""
    )
    if pattern:
        values = _SafeValues(
            {
                "title": game.title if game is not None else dat_stem,
                "platform": platform.name,
                "region": (
                    game.get_region_display()
                    if game is not None and hasattr(game, "get_region_display")
                    else ""
                ),
                "dat": dat_stem,
                "original": payload.stem,
            }
        )
        stem = pattern.format_map(values)
    elif style == AppSetting.ImportNaming.TITLE and game is not None:
        stem = game.title
    elif style == AppSetting.ImportNaming.ORIGINAL:
        stem = payload.stem
    else:
        stem = dat_stem
    return safe_name(stem), safe_name(dat_member)
