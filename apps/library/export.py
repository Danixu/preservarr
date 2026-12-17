"""Export catalogue metadata for EmulationStation and RetroArch."""

from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

from django.conf import settings

from apps.games.models import Game
from apps.games.regions import catalogue_games
from apps.library.services import platform_library_path
from apps.platforms.models import Platform


def _game_file(game):
    return (
        game.files.filter(validation__in=["valid", "unverified", "unsupported"])
        .order_by("-is_primary", "pk")
        .first()
    )


def _cover_source(game) -> Path | None:
    if not game.cover_path:
        return None
    path = Path(settings.MEDIA_ROOT) / game.cover_path
    return path if path.is_file() else None


def export_emulationstation(
    platform, output_dir: Path, *, include_covers: bool = True
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = output_dir / "images"
    root = ET.Element("gameList")
    games = catalogue_games(platform).filter(
        status=Game.Status.OWNED
    ).order_by("sort_title", "title")
    for game in games:
        game_file = _game_file(game)
        if game_file is None:
            continue
        node = ET.SubElement(root, "game")
        ET.SubElement(node, "name").text = game.title
        ET.SubElement(node, "path").text = f"./{game_file.relative_path}"
        if game.description:
            ET.SubElement(node, "desc").text = game.description
        if game.cover_path and include_covers:
            source = _cover_source(game)
            if source is not None:
                images_dir.mkdir(parents=True, exist_ok=True)
                target = images_dir / f"{game.pk}{source.suffix.lower()}"
                shutil.copyfile(source, target)
                ET.SubElement(node, "image").text = f"./images/{target.name}"
        if game.release_year:
            ET.SubElement(
                node, "releasedate"
            ).text = f"{game.release_year}0101T000000"
        if game.developer:
            ET.SubElement(node, "developer").text = game.developer
        if game.publisher:
            ET.SubElement(node, "publisher").text = game.publisher
        if game.genre:
            ET.SubElement(node, "genre").text = game.genre
    target = output_dir / "gamelist.xml"
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(target, encoding="utf-8", xml_declaration=True)
    return target


def export_retroarch(platform, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    items = []
    games = catalogue_games(platform).filter(
        status=Game.Status.OWNED
    ).order_by("sort_title", "title")
    for game in games:
        game_file = _game_file(game)
        if game_file is None:
            continue
        items.append(
            {
                "path": str(game_file.full_path),
                "label": game.title,
                "core_path": "DETECT",
                "core_name": "DETECT",
                "crc32": (game_file.crc32 or "").upper(),
                "db_name": "Preservarr.lpl",
            }
        )
    target = output_dir / f"{platform.name}.lpl"
    target.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "DETECT",
                "default_core_name": "DETECT",
                "label_display_mode": 0,
                "right_thumbnail_mode": 0,
                "left_thumbnail_mode": 0,
                "sort_mode": 0,
                "items": items,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return target


def export_platform(
    platform,
    output_dir: Path | None = None,
    *,
    formats: tuple[str, ...] = ("emulationstation", "retroarch"),
) -> dict:
    output_dir = Path(output_dir) if output_dir else platform_library_path(platform)
    files = []
    if "emulationstation" in formats:
        files.append(export_emulationstation(platform, output_dir))
    if "retroarch" in formats:
        files.append(export_retroarch(platform, output_dir))
    return {
        "platform": platform.name,
        "output": str(output_dir),
        "files": [str(path) for path in files],
    }


def export_all(
    output_root: Path | None = None,
    *,
    formats: tuple[str, ...] = ("emulationstation", "retroarch"),
) -> list[dict]:
    results = []
    for platform in Platform.objects.managed().ordered():
        target = (
            Path(output_root) / platform.folder_name
            if output_root is not None
            else None
        )
        results.append(
            export_platform(platform, target, formats=formats)
        )
    return results
