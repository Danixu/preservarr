"""Read the server log file for the administrator log viewer."""

from __future__ import annotations

from collections import deque
from pathlib import Path

from django.conf import settings

LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def log_files() -> list[Path]:
    directory = Path(settings.LOGS_DIR)
    if not directory.exists():
        return []
    return sorted(
        (
            path
            for path in directory.glob("preservarr.log*")
            if path.is_file()
        ),
        key=lambda path: path.name,
    )


def read_logs(
    *,
    file_name: str = "",
    level: str = "",
    query: str = "",
    limit: int = 500,
) -> dict:
    files = log_files()
    selected = None
    if file_name:
        selected = next(
            (path for path in files if path.name == file_name), None
        )
    if selected is None and files:
        selected = next(
            (path for path in files if path.name == "preservarr.log"),
            files[0],
        )
    if selected is None:
        return {"files": [], "selected": None, "lines": [], "error": ""}

    level = level.upper()
    if level not in LEVELS:
        level = ""
    query = query.strip()
    limit = min(2000, max(10, int(limit)))
    matched = deque(maxlen=limit)
    try:
        with selected.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if level and f"] {level} " not in line:
                    continue
                if query and query.casefold() not in line.casefold():
                    continue
                matched.append(line.rstrip("\n"))
    except OSError as exc:
        return {
            "files": files,
            "selected": selected.name,
            "lines": [],
            "error": str(exc),
        }
    return {
        "files": files,
        "selected": selected.name,
        "lines": list(matched),
        "error": "",
    }
