"""Optional 7-Zip command line helper for archives py7zr cannot extract.

py7zr covers writing and inspecting archives, including the metadata needed
for CRC verification, but does not implement every 7z compression filter
(for example BCJ2). When the official ``7z`` binary is available it is used
for extraction and py7zr remains the fallback.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class SevenZipError(Exception):
    """7-Zip could not extract the archive."""


def sevenzip_path() -> str | None:
    for name in ("7zz", "7z", "7za"):
        path = shutil.which(name)
        if path:
            return path
    return None


def extract_archive(source: Path, destination: Path, *, timeout: int = 1800):
    """Extract ``source`` with 7-Zip.

    Returns ``True`` when it ran successfully and ``None`` when no 7-Zip
    binary is installed so callers can fall back to py7zr.
    """
    executable = sevenzip_path()
    if not executable:
        return None
    destination.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            [
                executable,
                "x",
                "-y",
                f"-o{destination}",
                "--",
                str(source),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SevenZipError("7-Zip timed out while extracting the archive.") from exc
    except OSError as exc:
        raise SevenZipError(f"Could not run 7-Zip: {exc}") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise SevenZipError(f"7-Zip failed: {message[:500]}")
    return True


__all__ = ["SevenZipError", "extract_archive", "sevenzip_path"]
