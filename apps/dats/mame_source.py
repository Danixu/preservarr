"""Versioned MAME DAT sources, downloads and per-version cache.

The official progetto-SNAPS MAME page publishes one 7z package per MAME
version.  This module parses that version list, downloads/extracts the full
MAME ListXML-style DAT, and keeps every version in its own cache directory so
switching versions never destroys the previous DAT.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError
from urllib.parse import unquote
from urllib.request import Request

from bs4 import BeautifulSoup
from django.conf import settings

from apps.core.outbound import (
    ResponseTooLargeError,
    open_url,
    read_limited,
    validate_outbound_url,
)

PROGETTO_SNAPS_MAME_PAGE_URL = "https://www.progettosnaps.net/dats/MAME/"
PROGETTO_SNAPS_PACKAGE_URL = (
    "https://www.progettosnaps.net/download/"
    "?tipo=dat_mame&file=/dats/MAME/packs/MAME_Dats_{token}.7z"
)
MAX_MAME_PACKAGE_BYTES = 128 * 1024 * 1024
MAX_MAME_DAT_BYTES = 512 * 1024 * 1024
MAX_MAME_VERSIONS_HTML_BYTES = 8 * 1024 * 1024
STREAM_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class MameVersionInfo:
    version: str
    date: str = ""
    download_url: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "version": self.version,
            "date": self.date,
            "download_url": self.download_url,
        }


def is_mame_platform(platform) -> bool:
    """Whether a platform is managed as the MAME arcade catalogue."""
    return getattr(platform, "slug", "") == "arcade"


def normalize_mame_version(value: str | None) -> str:
    """Return a compact MAME version such as ``0.289`` or ``0.37b1``."""
    text = (value or "").strip()
    match = re.search(r"\d+\.\d+[A-Za-z0-9]*", text)
    if match:
        return match.group(0)
    return text


def _safe_version(version: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", version).strip("._") or "custom"


def mame_version_key(value: str | None) -> tuple:
    tokens = re.findall(r"\d+|[A-Za-z]+", (value or "").casefold())
    return tuple((0, int(token)) if token.isdigit() else (1, token) for token in tokens)


def progetto_snaps_package_url(version: str) -> str:
    """Derive the progetto-SNAPS package URL for one MAME version."""
    version = normalize_mame_version(version)
    match = re.fullmatch(r"0\.(\d+)(.*)", version)
    if match:
        token = f"{int(match.group(1)):03d}{match.group(2)}"
    else:
        token = re.sub(r"[^A-Za-z0-9._-]+", "", version)
    return PROGETTO_SNAPS_PACKAGE_URL.format(token=token)


def _clean_version_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _version_from_package_filename(filename: str) -> str:
    match = re.search(r"MAME_Dats_([0-9A-Za-z._-]+)\.7z$", filename, re.I)
    if not match:
        return ""
    token = match.group(1)
    digits = re.match(r"(\d+)(.*)", token)
    if not digits:
        return ""
    return f"0.{int(digits.group(1))}{digits.group(2)}"


def parse_progetto_snaps_versions(html: str) -> tuple[MameVersionInfo, ...]:
    """Parse version/date/download rows from the progetto-SNAPS MAME page."""
    soup = BeautifulSoup(html or "", "html.parser")
    by_version: dict[str, MameVersionInfo] = {}
    for row in soup.find_all("tr"):
        link = None
        for anchor in row.find_all("a", href=True):
            href = unquote(anchor["href"])
            if "MAME_Dats_" in href and href.casefold().endswith(".7z"):
                link = href
                break
        if not link:
            continue
        cells = row.find_all(["td", "th"])
        version = ""
        date = ""
        if cells:
            version = _clean_version_text(cells[0].get_text(" ", strip=True))
            if not re.fullmatch(r"\d+\.\d+[A-Za-z0-9]*", version):
                version = ""
        if not version:
            version = _version_from_package_filename(link)
        if not version:
            continue
        if len(cells) > 1:
            date = re.sub(r"\s+", "", cells[1].get_text(" ", strip=True))
        if version not in by_version:
            by_version[version] = MameVersionInfo(
                version=version,
                date=date,
                download_url=link,
            )
    return tuple(
        sorted(
            by_version.values(),
            key=lambda item: mame_version_key(item.version),
            reverse=True,
        )
    )


def _mame_root() -> Path:
    root = Path(settings.DATA_DIR) / "dats" / "mame"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _versions_cache_path() -> Path:
    return _mame_root() / "versions.json"


def mame_cache_dir(version: str) -> Path:
    directory = _mame_root() / _safe_version(version)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def mame_dat_cache_path(version: str) -> Path:
    version = normalize_mame_version(version) or "custom"
    return mame_cache_dir(version) / f"MAME {_safe_version(version)}.dat"


def mame_cache_meta_path(version: str) -> Path:
    return mame_cache_dir(version) / "meta.json"


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(path)


def _fetch_versions_html() -> str:
    request = Request(
        PROGETTO_SNAPS_MAME_PAGE_URL,
        headers={
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with open_url(
        request, timeout=settings.PRESERVARR_DAT_TIMEOUT
    ) as response:
        payload = read_limited(response, MAX_MAME_VERSIONS_HTML_BYTES)
    return payload.decode("utf-8", "replace")


def refresh_mame_versions() -> tuple[MameVersionInfo, ...]:
    """Fetch the progetto-SNAPS version list and persist it in the cache."""
    pages = _fetch_versions_html()
    versions = parse_progetto_snaps_versions(pages)
    if not versions:
        raise ValueError("No MAME versions were found on progetto-SNAPS.")
    _write_json(
        _versions_cache_path(),
        {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "versions": [item.as_dict() for item in versions],
        },
    )
    return versions


def cached_mame_versions() -> tuple[MameVersionInfo, ...]:
    payload = _read_json(_versions_cache_path())
    versions = []
    for item in payload.get("versions") or []:
        if not isinstance(item, dict) or not item.get("version"):
            continue
        versions.append(
            MameVersionInfo(
                version=str(item.get("version")),
                date=str(item.get("date") or ""),
                download_url=str(item.get("download_url") or ""),
            )
        )
    return tuple(
        sorted(
            versions,
            key=lambda item: mame_version_key(item.version),
            reverse=True,
        )
    )


def cached_mame_versions_checked_at() -> str:
    return str(_read_json(_versions_cache_path()).get("fetched_at") or "")


def latest_mame_version() -> MameVersionInfo | None:
    versions = cached_mame_versions()
    return versions[0] if versions else None


def mame_update_available(pinned_version: str | None) -> bool:
    latest = latest_mame_version()
    if latest is None or not pinned_version:
        return False
    return mame_version_key(latest.version) > mame_version_key(pinned_version)


def stream_url_to_file(
    url: str,
    destination: Path,
    *,
    max_bytes: int,
    etag: str = "",
    last_modified: str = "",
    timeout: int | float | None = None,
    accept: str = "*/*",
) -> dict:
    """Stream a URL to a file with a size limit and optional conditional GET."""
    validate_outbound_url(url)
    headers = {
        "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        "Accept": accept,
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = Request(url, headers=headers)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if timeout is None:
        timeout = settings.PRESERVARR_DAT_TIMEOUT
    try:
        with open_url(request, timeout=timeout) as response:
            total = 0
            digest = hashlib.sha256()
            with destination.open("wb") as handle:
                while True:
                    chunk = response.read(STREAM_CHUNK_SIZE)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise ResponseTooLargeError(
                            f"Response exceeds the {max_bytes} byte limit."
                        )
                    digest.update(chunk)
                    handle.write(chunk)
            response_headers = getattr(response, "headers", {})
            return {
                "not_modified": False,
                "path": destination,
                "bytes": total,
                "sha256": digest.hexdigest(),
                "etag": response_headers.get("ETag", ""),
                "last_modified": response_headers.get("Last-Modified", ""),
            }
    except HTTPError as exc:
        if exc.code == 304:
            return {
                "not_modified": True,
                "path": destination,
                "bytes": 0,
                "sha256": "",
                "etag": etag,
                "last_modified": last_modified,
            }
        destination.unlink(missing_ok=True)
        raise
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(STREAM_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _select_mame_dat_member(names: list[str], version: str) -> str:
    version = normalize_mame_version(version)
    exact = f"mame {version}.dat".casefold()
    candidates = []
    for name in names:
        if name.endswith("/"):
            continue
        path = PurePosixPath(name)
        if path.name.casefold() == exact:
            candidates.append(name)
    if not candidates:
        for name in names:
            path = PurePosixPath(name)
            lowered = path.name.casefold()
            if (
                lowered.startswith("mame ")
                and lowered.endswith(".dat")
                and version.casefold() in lowered
                and "(" not in lowered
                and "/" in name
            ):
                candidates.append(name)
    if not candidates:
        raise ValueError(
            f"The MAME package does not contain 'MAME {version}.dat'."
        )
    candidates.sort(key=lambda value: (value.count("/"), len(value), value))
    return candidates[0]


def extract_mame_dat_from_package(
    package_path: Path, version: str, destination: Path
) -> str:
    """Extract the full MAME DAT for ``version`` from a progetto-SNAPS 7z."""
    import py7zr

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="mame-extract-", dir=destination.parent
    ) as temporary:
        temporary_path = Path(temporary)
        with py7zr.SevenZipFile(package_path, mode="r") as archive:
            member = _select_mame_dat_member(archive.getnames(), version)
            archive.extract(path=temporary_path, targets=[member])
        extracted = temporary_path / member
        if not extracted.is_file():
            # Some archive writers normalise paths; find the extracted DAT.
            matches = [
                candidate
                for candidate in temporary_path.rglob("*")
                if candidate.is_file() and candidate.name.casefold().endswith(".dat")
            ]
            if len(matches) != 1:
                raise ValueError("Could not find the extracted MAME DAT.")
            extracted = matches[0]
        temporary_destination = destination.with_suffix(
            destination.suffix + ".tmp"
        )
        shutil.copyfile(extracted, temporary_destination)
        temporary_destination.replace(destination)
    return _sha256_file(destination)


def _cached_dat_entry(path: Path, meta: dict) -> tuple[Path, dict] | None:
    if not path.is_file() or not meta.get("dat_sha256"):
        return None
    return path, meta


def fetch_progetto_snaps_dat(
    version: str,
    *,
    force: bool = False,
    package_url: str = "",
) -> tuple[Path, dict]:
    """Download, extract and cache one MAME version from progetto-SNAPS.

    Existing versions stay in the cache so switching to another version never
    deletes the previous DAT.  Return ``(cached_dat_path, metadata)``.
    """
    version = normalize_mame_version(version)
    if not version:
        raise ValueError("Select a MAME version first.")
    cached_path = mame_dat_cache_path(version)
    meta_path = mame_cache_meta_path(version)
    cached_meta = _read_json(meta_path)
    if not package_url:
        for item in cached_mame_versions():
            if item.version == version and item.download_url:
                package_url = item.download_url
                break
    package_url = package_url or progetto_snaps_package_url(version)
    if not force:
        cached = _cached_dat_entry(cached_path, cached_meta)
        cached_url = cached_meta.get("package_url") or ""
        if cached and cached_url in {"", package_url}:
            return cached

    version_date = ""
    for item in cached_mame_versions():
        if item.version == version:
            version_date = item.date
            break

    directory = mame_cache_dir(version)
    temporary_package = directory / f"package-{_safe_version(version)}.7z.tmp"
    try:
        download = stream_url_to_file(
            package_url,
            temporary_package,
            max_bytes=MAX_MAME_PACKAGE_BYTES,
        )
        if download.get("not_modified"):
            cached = _cached_dat_entry(cached_path, cached_meta)
            if cached:
                return cached
            raise RuntimeError("The MAME package was not modified but is not cached.")
        dat_checksum = extract_mame_dat_from_package(
            temporary_package, version, cached_path
        )
    finally:
        temporary_package.unlink(missing_ok=True)

    meta = {
        "version": version,
        "date": version_date,
        "package_url": package_url,
        "package_sha256": download["sha256"],
        "dat_sha256": dat_checksum,
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(meta_path, meta)
    return cached_path, meta


def read_mame_cache_meta(version: str) -> dict:
    version = normalize_mame_version(version)
    if not version:
        return {}
    return _read_json(mame_cache_meta_path(version))


def cached_mame_dat_path(version: str) -> Path | None:
    version = normalize_mame_version(version)
    if not version:
        return None
    path = mame_dat_cache_path(version)
    return path if path.is_file() else None


def store_mame_dat_in_cache(
    version: str,
    source_path: Path,
    *,
    source_url: str = "",
    extra: dict | None = None,
) -> tuple[Path, dict]:
    """Copy a manually supplied/local MAME DAT into the per-version cache."""
    version = normalize_mame_version(version) or "custom"
    destination = mame_dat_cache_path(version)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    try:
        shutil.copyfile(source_path, temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    checksum = _sha256_file(destination)
    meta = {
        "version": version,
        "source_url": source_url,
        "dat_sha256": checksum,
        "stored_at": datetime.now(timezone.utc).isoformat(),
        **(extra or {}),
    }
    _write_json(mame_cache_meta_path(version), meta)
    return destination, meta
