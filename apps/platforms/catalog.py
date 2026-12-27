"""Predefined platform catalogue based on RomM's supported platforms.

Preservarr does not create custom platforms.  Every platform is identified by
its RomM/IGDB slug, which is also the folder name RomM expects.  A platform is
either *managed* (visible in Games and used by the library) or simply available
in the catalogue to be enabled later.
"""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.utils.text import slugify

CATALOG_PATH = Path(__file__).resolve().parent / "data" / "romm_platforms.json"
ICON_DIR = Path(settings.BASE_DIR) / "static" / "platforms" / "icons"


def normalize_platform_name(value: str) -> str:
    """Normalise a platform name for alias matching."""
    value = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode()
        .casefold()
    )
    return " ".join("".join(char if char.isalnum() else " " for char in value).split())


@lru_cache(maxsize=1)
def load_catalog() -> tuple[dict, ...]:
    entries = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    for entry in entries:
        icon = ""
        for extension in (".svg", ".png", ".webp", ".ico"):
            candidate = f"platforms/icons/{entry['slug']}{extension}"
            if (ICON_DIR / f"{entry['slug']}{extension}").exists():
                icon = candidate
                break
        entry["icon"] = icon
    return tuple(entries)


def sync_catalog() -> int:
    """Create missing catalogue platforms and align existing ones.

    Existing rows keep their ``managed`` state, custom ROM extensions and BIOS
    flag.  Fixed metadata (name, slug, manufacturer, folder name, artwork) is
    aligned with the RomM catalogue.
    """
    from apps.platforms.models import Platform

    catalog = load_catalog()
    existing = list(Platform.objects.all())
    by_slug: dict[str, Platform] = {platform.slug: platform for platform in existing}
    by_name: dict[str, Platform] = {
        normalize_platform_name(platform.name): platform for platform in existing
    }

    matched_ids: set[int] = set()
    to_create: list[Platform] = []
    to_update: list[Platform] = []
    update_fields = {
        "name",
        "slug",
        "manufacturer",
        "generation",
        "release_year",
        "folder_name",
        "icon",
        "sort_order",
        "description",
        "extensions",
    }

    for entry in catalog:
        match = by_slug.get(entry["slug"])
        if not match:
            match = by_name.get(normalize_platform_name(entry["name"]))
        if not match:
            for alias in entry.get("aliases", []):
                match = by_name.get(normalize_platform_name(alias))
                if match:
                    break
        if match and match.pk in matched_ids:
            match = None

        fields = {
            "name": entry["name"],
            "slug": entry["slug"],
            "manufacturer": entry.get("manufacturer", ""),
            "generation": entry.get("generation"),
            "release_year": entry.get("release_year"),
            "folder_name": entry["slug"],
            "icon": entry["icon"],
            "sort_order": entry.get("sort_order", 1000),
            "description": entry.get("description", ""),
        }

        if match:
            matched_ids.add(match.pk)
            # Users may customise the subfolder from the platform editor.
            # Only align it with RomM while it is still the automatic value.
            automatic_folders = {
                "",
                match.slug,
                slugify(match.name),
                slugify(entry["name"]),
            }
            if match.folder_name not in automatic_folders:
                fields.pop("folder_name")
            changed = False
            for field, value in fields.items():
                if getattr(match, field) != value:
                    setattr(match, field, value)
                    changed = True
            if not match.extensions and entry.get("extensions"):
                match.extensions = entry["extensions"]
                changed = True
            if changed:
                to_update.append(match)
        else:
            to_create.append(
                Platform(
                    managed=False,
                    extensions=entry.get("extensions", ""),
                    **fields,
                )
            )

    if to_update:
        Platform.objects.bulk_update(to_update, sorted(update_fields))
    if to_create:
        Platform.objects.bulk_create(to_create)

    # Remove unmanaged predefined platforms that are no longer part of the
    # catalogue. Managed platforms are kept to avoid losing library data.
    stale_ids = [
        platform.pk
        for platform in existing
        if platform.pk not in matched_ids
        and (
            not platform.managed
            or (
                not platform.games.exists()
                and not platform.root_folders.exists()
            )
        )
    ]
    if stale_ids:
        Platform.objects.filter(pk__in=stale_ids).delete()

    return len(to_create)
