"""Preview and apply ROM file renames for a platform.

The target name is derived from the original DAT ROM name for the game file,
not from the display title stored in the catalogue, and keeps the original
extension and folder. Renaming is deliberately conservative: a file is only
touched when the new name is free both in the database and on disk.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.models import ImportItem
from apps.dats.index import DatIndex
from apps.games.titles import normalize_release_title
from apps.history.models import HistoryEvent
from apps.library.models import GameFile
from apps.library.naming import INVALID_NAME as INVALID_FILENAME_CHARS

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


def target_file_name(
    game_file: GameFile,
    dat_stem: str | None = None,
    *,
    arcade_archive: str = "",
) -> str:
    """Name a ROM file after its DAT ROM entry, preserving its extension."""
    extension = game_file.extension or Path(game_file.file_name).suffix
    if extension and not extension.startswith("."):
        extension = f".{extension}"
    game = game_file.game
    from apps.dats.mame_source import is_mame_platform

    if (
        game is not None
        and is_mame_platform(game.platform)
        and (game.short_name or "").strip()
    ):
        stem = (arcade_archive or game.short_name).strip()
        if extension.lower() == ".zip":
            extension = ".zip"
    else:
        stem = dat_stem or game.title
    return f"{sanitize_filename_stem(stem)}{extension}"


def _arcade_sample_target(game_file: GameFile) -> str | None:
    """Canonical ``samples/<sample_set>.zip`` path for a MAME sample pack."""
    from apps.dats.mame_source import is_mame_platform
    from apps.library.arcade import arcade_sample_set

    game = game_file.game
    if (
        game is None
        or not is_mame_platform(game.platform)
        or not (game.short_name or "").strip()
    ):
        return None
    if (
        game_file.extension or Path(game_file.file_name).suffix
    ).lower() != ".zip":
        return None
    parts = {part.casefold() for part in Path(game_file.relative_path).parts}
    is_sample = "samples" in parts or any(
        member.expected_state == "sample"
        for member in game_file.members.all()
    )
    if not is_sample:
        return None
    sample_set, sample_names = arcade_sample_set(game)
    if not sample_set or not sample_names:
        return None
    return str(
        Path("samples")
        / f"{sanitize_filename_stem(sample_set)}.zip"
    )


def _arcade_disk_target(
    game_file: GameFile, archive_short: str = ""
) -> str | None:
    """Canonical ``<short_name>/<disk>.chd`` path for an Arcade CHD file."""
    from apps.dats.mame_source import is_mame_platform

    game = game_file.game
    if (
        game is None
        or not is_mame_platform(game.platform)
        or not (game.short_name or "").strip()
    ):
        return None
    extension = (
        game_file.extension or Path(game_file.file_name).suffix
    ).lower()
    if extension != ".chd":
        return None
    member_name = ""
    for member in game_file.members.all():
        if member.name:
            member_name = member.name
            break
    disk_name = member_name or Path(game_file.file_name).stem
    folder = sanitize_filename_stem(
        (archive_short or game.short_name).strip()
    )
    filename = f"{sanitize_filename_stem(disk_name)}.chd"
    return str(Path(folder) / filename)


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
        .prefetch_related("members")
        .order_by("relative_path")
    )

    targets: dict[int, str] = {}
    target_counts: dict[str, int] = {}
    dat_index = DatIndex.for_platform(platform)
    archive_names: dict[int, str] = {}

    def archive_short_for(game) -> str:
        from apps.dats.mame_source import is_mame_platform
        from apps.library.arcade import arcade_archive_machine

        if game is None or not is_mame_platform(game.platform):
            return ""
        if game.pk not in archive_names:
            archive_names[game.pk] = arcade_archive_machine(game)
        return archive_names[game.pk]

    for game_file in files:
        game = game_file.game
        archive_short = archive_short_for(game)
        entry = dat_index.match_for_rename(
            crc=(game_file.crc32 or "").strip().upper(),
            variant_group=game.variant_group or "",
            release_title=normalize_release_title(game.title),
            region=game.region or "",
            archive_member=game_file.archive_member or "",
            game_title=game.title,
        )
        dat_stem = entry.stem if entry is not None else ""
        sample_target = _arcade_sample_target(game_file)
        disk_target = _arcade_disk_target(game_file, archive_short)
        if sample_target is not None:
            target = sample_target
        elif disk_target is not None:
            target = disk_target
        else:
            target = _target_relative_path(
                game_file,
                target_file_name(
                    game_file, dat_stem, arcade_archive=archive_short
                ),
            )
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


def iter_rename_plan_apply(platform, plan: dict | None = None):
    """Yield progress events while renaming a platform's ROM files."""
    yield {"event": "preparing"}
    if plan is None:
        plan = build_rename_plan(platform)

    counts = plan["counts"]
    total = int(counts.get("rename") or 0)
    skipped = int(counts.get("conflict") or 0) + int(
        counts.get("missing") or 0
    )
    yield {
        "event": "start",
        "total_files": total,
        "total_renames": total,
        "skipped": skipped,
    }

    renamed = 0
    failed = 0
    processed = 0
    errors = []
    history_rows = []

    for item in plan["items"]:
        if item["status"] != "rename":
            continue
        processed += 1
        source = Path(item["source_path"])
        target = Path(item["target_path"])
        file_name = item.get("current_name") or source.name
        try:
            if not source.is_file():
                raise FileNotFoundError("The source file is no longer on disk.")
            if target.exists() and not _same_file(source, target):
                raise FileExistsError("The target file already exists.")
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
        except OSError as exc:
            failed += 1
            errors.append(f"{item['current']}: {exc}")
            history_rows.append(
                ImportItem(
                    path=item["source_path"],
                    file_name=source.name[:512],
                    destination=item["target_path"],
                    game=str(item.get("game") or "")[:512],
                    platform=platform.name[:255],
                    status=ImportItem.Status.FAILED,
                    message=str(exc),
                    processed=False,
                )
            )
            yield {
                "event": "progress",
                "done": processed,
                "total": total,
                "renamed": renamed,
                "failed": failed,
                "file": file_name,
                "error": str(exc),
            }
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
            history_rows.append(
                ImportItem(
                    path=item["source_path"],
                    file_name=source.name[:512],
                    destination=item["target_path"],
                    game=str(item.get("game") or "")[:512],
                    platform=platform.name[:255],
                    status=ImportItem.Status.FAILED,
                    message=str(exc),
                    processed=False,
                )
            )
            yield {
                "event": "progress",
                "done": processed,
                "total": total,
                "renamed": renamed,
                "failed": failed,
                "file": file_name,
                "error": str(exc),
            }
            continue

        renamed += 1
        history_rows.append(
            ImportItem(
                path=item["source_path"],
                file_name=source.name[:512],
                destination=item["target_path"],
                game=str(item.get("game") or "")[:512],
                platform=platform.name[:255],
                status=ImportItem.Status.RENAMED,
                message=_("Renamed to the DAT ROM name."),
                processed=True,
            )
        )
        yield {
            "event": "progress",
            "done": processed,
            "total": total,
            "renamed": renamed,
            "failed": failed,
            "file": file_name,
        }

    if history_rows:
        ImportItem.objects.bulk_create(history_rows, batch_size=500)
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

    yield {
        "event": "done",
        "renamed": renamed,
        "skipped": skipped,
        "failed": failed,
        "errors": errors,
        "counts": counts,
    }


def apply_rename_plan(platform) -> dict:
    """Rename every file whose plan entry is ready and update the index."""
    result = {}
    for event in iter_rename_plan_apply(platform):
        if event.get("event") == "done":
            result = {
                key: value for key, value in event.items() if key != "event"
            }
    return result
