"""Read-only folder browser restricted to the app's configured locations."""

from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings
from django.utils.translation import gettext as _

from apps.core.models import AppSetting
from apps.library.models import RootFolder


class BrowseError(Exception):
    """The requested path is missing or outside the allowed folders."""


def _normalise(value) -> Path | None:
    if not value:
        return None
    try:
        return Path(str(value)).expanduser().resolve()
    except (OSError, RuntimeError):
        return None


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def allowed_roots() -> list[dict]:
    """Configured folders the browser may expose, de-duplicated."""
    candidates = [
        getattr(settings, "PRESERVARR_IMPORT_PATH", ""),
        getattr(settings, "PRESERVARR_LIBRARY_PATH", ""),
        settings.DATA_DIR,
    ]
    try:
        candidates.append(AppSetting.get_solo().library_path)
    except Exception:  # the database may not be ready yet
        pass
    try:
        candidates.extend(
            RootFolder.objects.order_by("path").values_list("path", flat=True)
        )
    except Exception:  # the database may not be ready yet
        pass

    roots = []
    seen: set[Path] = set()
    for value in candidates:
        path = _normalise(value)
        if path is None or path in seen:
            continue
        # A folder nested inside one we already expose is still browsable;
        # do not add it again as a separate quick-access root.
        if any(_within(path, root) for root in seen):
            continue
        try:
            if not path.is_dir():
                continue
        except OSError:
            continue
        seen.add(path)
        # Show the real folder name: it is a filesystem path, not UI copy.
        roots.append({"name": path.name or str(path), "path": str(path)})
    return roots


def _parent_within(path: Path, roots: list[Path]) -> str | None:
    parent = path.parent
    if parent == path:
        return None
    if any(_within(parent, root) for root in roots):
        return str(parent)
    return None


def browse(raw_path: str | None = None) -> dict:
    """List direct subfolders of ``raw_path`` inside an allowed root."""
    roots = allowed_roots()
    if not roots:
        raise BrowseError(_("No folders are available to browse."))

    root_paths = [Path(root["path"]) for root in roots]
    if raw_path:
        path = _normalise(raw_path)
        if path is None:
            raise BrowseError(_("That folder does not exist."))
        if not any(_within(path, root) for root in root_paths):
            raise BrowseError(
                _("That folder is outside the allowed locations.")
            )
        if not path.is_dir():
            raise BrowseError(_("That folder does not exist."))
    else:
        path = root_paths[0]

    directories = []
    files_skipped = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=True):
                        files_skipped += 1
                        continue
                    child = Path(entry.path).resolve()
                except (OSError, RuntimeError):
                    continue
                # A symlink must not be used to escape the allowed folders.
                if not any(_within(child, root) for root in root_paths):
                    continue
                directories.append(
                    {"name": entry.name, "path": str(child)}
                )
    except PermissionError as exc:
        raise BrowseError(_("Permission denied.")) from exc
    except OSError as exc:
        raise BrowseError(_("That folder could not be read.")) from exc

    directories.sort(key=lambda item: item["name"].casefold())
    return {
        "path": str(path),
        "parent": _parent_within(path, root_paths),
        "roots": roots,
        "breadcrumbs": _breadcrumbs(path, roots),
        "directories": directories,
        "files_skipped": files_skipped,
    }


def _breadcrumbs(path: Path, roots: list[dict]) -> list[dict]:
    """Path segments from the narrowest allowed root down to ``path``."""
    candidates = [
        Path(root["path"])
        for root in roots
        if _within(path, Path(root["path"]))
    ]
    if not candidates:
        return []
    base = max(candidates, key=lambda item: len(item.parts))
    root = next(root for root in roots if Path(root["path"]) == base)
    crumbs = [{"name": root["name"], "path": str(base)}]
    current = base
    for part in path.relative_to(base).parts:
        current = current / part
        crumbs.append({"name": part, "path": str(current)})
    return crumbs
