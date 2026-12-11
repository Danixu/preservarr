"""Preview and apply ROM file renames for a platform.

The target name is derived from the game title stored in the catalogue (DAT
names already follow the No-Intro convention) and keeps the original extension
and folder.  Renaming is deliberately conservative: a file is only touched
when the new name is free both in the database and on disk.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from django.utils.translation import ngettext

from apps.history.models import HistoryEvent
from apps.library.models import GameFile

INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}

STATUS_LABELS = {
    "rename": "Rename",
    "unchanged": "Already correct",
    "conflict": "Conflict",
    "missing": "File not found",
}


def sanitize_filename_stem(value: str) -> str:
    """Turn a game title into a filename that is safe on every platform."""
    name = (value or "").strip().replace(":", " - ")
    name = INVALID_FILENAME_CHARS.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "Unknown Game"
    if name.split(".")[0].upper() in RESERVED_WINDOWS_NAMES:
        name = f"_{name}"
    return name


def target_file_name(game_file: GameFile) -> str:
    """Name a ROM file after its catalogue game, preserving its extension."""
    extension = game_file.extension or Path(game_file.file_name).suffix
    if extension and not extension.startswith("."):
        extension = f".{extension}"
    return f"{sanitize_filename_stem(game_file.game.title)}{extension}"


def _target_relative_path(game_file: GameFile, name: str) -> str:
    parent = Path(game_file.relative_path).parent
    if str(parent) in {"", "."}:
        return name
    return str(parent / name)


def _same_file(first: Path, second: Path) -> bool:
    """True when two paths point to the same file (handles case-only names)."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def build_rename_plan(platform) -> dict:
    """Return every ROM file of ``platform`` with its proposed new name."""
    files = list(
        GameFile.objects.filter(root__platform=platform, game__isnull=False)
        .select_related("game", "root")
        .order_by("relative_path")
    )

    targets: dict[int, str] = {}
    target_counts: dict[str, int] = {}
    for game_file in files:
        target = _target_relative_path(game_file, target_file_name(game_file))
        targets[game_file.pk] = target
        key = target.casefold()
        target_counts[key] = target_counts.get(key, 0) + 1

    items = []
    counts = {"total": 0, "rename": 0, "unchanged": 0, "conflict": 0, "missing": 0}
    for game_file in files:
        target_relative = targets[game_file.pk]
        source_path = Path(game_file.root.path) / game_file.relative_path
        target_path = Path(game_file.root.path) / target_relative

        reason = ""
        try:
            source_exists = source_path.is_file()
        except OSError:
            source_exists = False

        if not source_exists:
            status = "missing"
            reason = "The file is no longer on disk."
        elif target_relative == game_file.relative_path:
            status = "unchanged"
        elif target_counts.get(target_relative.casefold(), 0) > 1:
            status = "conflict"
            reason = "Another file would be renamed to the same name."
        elif target_path.exists() and not _same_file(source_path, target_path):
            status = "conflict"
            reason = "A different file already exists at the target path."
        else:
            status = "rename"

        counts["total"] += 1
        counts[status] += 1
        items.append(
            {
                "id": game_file.pk,
                "game": game_file.game.title,
                "current": game_file.relative_path,
                "current_name": game_file.file_name,
                "target": target_relative,
                "target_name": Path(target_relative).name,
                "source_path": str(source_path),
                "target_path": str(target_path),
                "status": status,
                "status_label": STATUS_LABELS.get(status, status.title()),
                "reason": reason,
            }
        )

    return {"items": items, "counts": counts}


def apply_rename_plan(platform) -> dict:
    """Rename every file whose plan entry is ready and update the index."""
    plan = build_rename_plan(platform)
    renamed = 0
    skipped = 0
    failed = 0
    errors = []

    for item in plan["items"]:
        status = item["status"]
        if status == "unchanged":
            continue
        if status == "conflict" or status == "missing":
            skipped += 1
            continue
        if status != "rename":
            continue

        source = Path(item["source_path"])
        target = Path(item["target_path"])
        try:
            if not source.is_file():
                raise FileNotFoundError("The source file is no longer on disk.")
            if target.exists() and not _same_file(source, target):
                raise FileExistsError("The target file already exists.")
            source.rename(target)
        except OSError as exc:
            failed += 1
            errors.append(f"{item['current']}: {exc}")
            continue

        try:
            GameFile.objects.filter(pk=item["id"]).update(
                relative_path=item["target"],
                file_name=item["target_name"],
            )
        except Exception as exc:  # noqa: BLE001 - defensive rollback
            try:
                target.rename(source)
            except OSError:
                pass
            failed += 1
            errors.append(f"{item['current']}: {exc}")
            continue

        renamed += 1

    if renamed:
        HistoryEvent.objects.create(
            event_type=HistoryEvent.EventType.OTHER,
            source="renaming",
            message=ngettext(
                "Renamed %(count)s file on %(platform)s.",
                "Renamed %(count)s files on %(platform)s.",
                renamed,
            )
            % {"count": renamed, "platform": platform.name},
            data={
                "platform_id": platform.pk,
                "renamed": renamed,
                "skipped": skipped,
                "failed": failed,
            },
        )

    return {
        "renamed": renamed,
        "skipped": skipped,
        "failed": failed,
        "errors": errors,
        "counts": plan["counts"],
    }
