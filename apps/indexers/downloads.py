"""Download a direct release into a staging folder for import."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlparse
from urllib.request import Request

from django.conf import settings

from apps.core.outbound import open_url as urlopen
from apps.indexers.services import Release

CHUNK = 1024 * 1024


class DownloadError(Exception):
    """The release could not be downloaded."""


def _safe_filename(value: str) -> str:
    name = Path(unquote(value or "")).name
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip()
    if name in {"", ".", ".."}:
        raise DownloadError("The release does not have a valid filename.")
    return name


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 2
    while True:
        candidate = directory / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def download_release(
    game, release: Release, progress=None, destination: Path | None = None
) -> Path:
    if destination is None:
        destination = Path(settings.DATA_DIR) / "downloads" / "direct"
    destination.mkdir(parents=True, exist_ok=True)
    filename = _safe_filename(
        release.filename or urlparse(release.url).path.rsplit("/", 1)[-1]
    )
    target = _unique_path(destination, filename)
    partial = target.with_name(target.name + ".part")

    request = Request(
        release.url,
        headers={
            "User-Agent": "Preservarr/1.0 (self-hosted ROM manager)",
        },
    )
    max_bytes = int(
        getattr(settings, "PRESERVARR_MAX_DOWNLOAD_BYTES", 0) or 0
    )
    try:
        with urlopen(
            request, timeout=settings.PRESERVARR_DOWNLOAD_TIMEOUT
        ) as response:
            length = int(response.headers.get("Content-Length") or 0)
            if max_bytes and length > max_bytes:
                raise DownloadError(
                    f"Download is larger than the {max_bytes} byte limit."
                )
            if progress is not None and length:
                progress.set_total(length)
            written = 0
            with partial.open("wb") as handle:
                while True:
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if max_bytes and written > max_bytes:
                        raise DownloadError(
                            f"Download is larger than the {max_bytes} byte limit."
                        )
                    handle.write(chunk)
                    if progress is not None:
                        progress.advance(len(chunk))
            if length and written != length:
                raise DownloadError(
                    f"Incomplete download: received {written} of {length} bytes."
                )
    except (HTTPError, URLError, OSError) as exc:
        partial.unlink(missing_ok=True)
        raise DownloadError(str(exc)) from exc
    except Exception:
        partial.unlink(missing_ok=True)
        raise

    os.replace(partial, target)
    return target


__all__ = ["DownloadError", "download_release"]
