"""Preview and apply ROM file renames for a platform.

The target name is derived from the original DAT ROM name for the game file,
not from the display title stored in the catalogue, and keeps the original
extension and folder. Renaming is deliberately conservative: a file is only
touched when the new name is free both in the database and on disk.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.models import ImportItem
from apps.dats.models import DatGame
from apps.games.regions import map_region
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


@dataclass(frozen=True, slots=True)
class _DatEntry:
    """The DAT fields needed to name a file after its original ROM entry."""

    name: str
    rom_name: str
    crc: str
    variant_group: str
    region: str

    @property
    def file_stem(self) -> str:
        return Path(self.rom_name or self.name).stem


class _DatNameIndex:
    """Resolve the DAT entry that corresponds to each indexed ROM file."""

    def __init__(self, platform):
        self._by_crc: dict[str, list[_DatEntry]] = {}
        self._by_group: dict[str, list[_DatEntry]] = {}
        self._by_title: dict[str, list[_DatEntry]] = {}

        dat_files = list(platform.dat_files.all())
        if not dat_files:
            return

        rows = (
            DatGame.objects.filter(dat__in=dat_files)
            .order_by("-dat__is_primary", "pk")
            .values_list(
                "name", "rom_name", "crc", "variant_group", "region"
            )
        )
        for name, rom_name, crc, variant_group, region in rows.iterator():
            entry = _DatEntry(
                name=name,
                rom_name=rom_name or "",
                crc=(crc or "").upper(),
                variant_group=variant_group or "",
                region=region or "",
            )
            if entry.crc:
                self._by_crc.setdefault(entry.crc, []).append(entry)
            if entry.variant_group:
                self._by_group.setdefault(
                    entry.variant_group, []
                ).append(entry)
            self._by_title.setdefault(
                normalize_release_title(entry.name), []
            ).append(entry)

    def stem_for(self, game_file: GameFile) -> str:
        game = game_file.game
        if game is None:
            return ""

        candidates: list[_DatEntry] = []
        crc = (game_file.crc32 or "").strip().upper()
        if crc:
            candidates = self._by_crc.get(crc, [])

        if not candidates and game.variant_group:
            candidates = self._by_group.get(game.variant_group, [])

        if not candidates:
            candidates = self._by_title.get(
                normalize_release_title(game.title), []
            )

        if not candidates:
            return ""

        # A clone group can contain several regional releases, and a game can
        # have several DAT entries (for example digital or update catalogues).
        # Narrow the candidates without losing the original DAT spelling.
        if game.variant_group:
            matching = [
                entry
                for entry in candidates
                if entry.variant_group == game.variant_group
            ]
            if matching:
                candidates = matching

        matching = [
            entry
            for entry in candidates
            if map_region(entry.region) == game.region
        ]
        if matching:
            candidates = matching

        if game_file.archive_member:
            member = Path(game_file.archive_member).name.casefold()
            matching = [
                entry
                for entry in candidates
                if Path(entry.rom_name or entry.name).name.casefold() == member
            ]
            if matching:
                candidates = matching

        title = normalize_release_title(game.title)
        matching = [
            entry
            for entry in candidates
            if normalize_release_title(entry.name) == title
        ]
        if matching:
            candidates = matching

        return candidates[0].file_stem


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
    game_file: GameFile, dat_stem: str | None = None
) -> str:
    """Name a ROM file after its DAT ROM entry, preserving its extension."""
    extension = game_file.extension or Path(game_file.file_name).suffix
    if extension and not extension.startswith("."):
        extension = f".{extension}"
    stem = dat_stem or game_file.game.title
    return f"{sanitize_filename_stem(stem)}{extension}"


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
    dat_index = _DatNameIndex(platform)
    for game_file in files:
        dat_stem = dat_index.stem_for(game_file)
        target = _target_relative_path(
            game_file, target_file_name(game_file, dat_stem)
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


def apply_rename_plan(platform) -> dict:
    """Rename every file whose plan entry is ready and update the index."""
    plan = build_rename_plan(platform)
    renamed = 0
    skipped = 0
    failed = 0
    errors = []
    history_rows = []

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

    return {
        "renamed": renamed,
        "skipped": skipped,
        "failed": failed,
        "errors": errors,
        "counts": plan["counts"],
    }
