"""Search built-in direct-download indexers (Myrient and Internet Archive)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.conf import settings

from apps.indexers.models import Indexer
from apps.library.services import normalize_title

USER_AGENT = "Preservarr/1.0 (self-hosted ROM manager)"
ARCHIVE_FILE_EXTENSIONS = {
    ".zip",
    ".7z",
    ".iso",
    ".bin",
    ".cue",
    ".chd",
    ".cso",
    ".zso",
    ".gdi",
    ".nes",
    ".sfc",
    ".smc",
    ".n64",
    ".z64",
    ".v64",
    ".gb",
    ".gbc",
    ".gba",
    ".nds",
    ".3ds",
    ".cia",
    ".md",
    ".gen",
    ".32x",
    ".sms",
    ".gg",
    ".pce",
    ".ws",
    ".wsc",
    ".ngp",
    ".ngc",
    ".a26",
    ".a52",
    ".a78",
    ".j64",
    ".lnx",
    ".vb",
    ".st",
    ".adf",
    ".dsk",
    ".tap",
    ".tzx",
    ".rom",
    ".rvz",
    ".wbfs",
}


class IndexerError(Exception):
    """The indexer could not be queried."""


@dataclass(frozen=True)
class Release:
    indexer_id: int
    indexer_name: str
    title: str
    url: str
    filename: str
    size: int | None = None
    protocol: str = Indexer.Protocol.DIRECT

    def as_dict(self) -> dict:
        return asdict(self)


def _request(url: str, *, method: str = "GET") -> Request:
    return Request(
        url,
        method=method,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
        },
    )


def _fetch_json(url: str, headers: dict[str, str] | None = None):
    request = _request(url)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urlopen(
            request, timeout=settings.PRESERVARR_INDEXER_TIMEOUT
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, OSError, ValueError) as exc:
        raise IndexerError(str(exc)) from exc


def _head(url: str) -> tuple[int, dict[str, str]]:
    try:
        with urlopen(
            _request(url, method="HEAD"),
            timeout=settings.PRESERVARR_INDEXER_TIMEOUT,
        ) as response:
            return response.status, dict(response.headers.items())
    except HTTPError as exc:
        return exc.code, {}
    except (URLError, OSError) as exc:
        raise IndexerError(str(exc)) from exc


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _allowed_extensions(game) -> set[str]:
    extensions = {
        extension.lower()
        for extension in (game.platform.extension_list or [])
        if extension.startswith(".")
    }
    return extensions | ARCHIVE_FILE_EXTENSIONS


def _game_titles(game) -> list[str]:
    """Equivalent DAT names first, then the plain game title."""
    titles: list[str] = []
    dat_file = getattr(game.platform, "dat_file", None)
    target = normalize_title(game.title)
    if dat_file is not None:
        entries = dat_file.entries.filter(
            name__istartswith=game.title
        ).values_list("name", "rom_name")[:50]
        for name, rom_name in entries:
            if normalize_title(name) != target:
                continue
            for candidate in (name, Path(rom_name).stem if rom_name else ""):
                if candidate and candidate not in titles:
                    titles.append(candidate)
    if game.title not in titles:
        titles.append(game.title)

    region = game.get_region_display()

    def rank(title: str) -> int:
        if title == game.title:
            return 2
        if region and f"({region}" in title:
            return 0
        return 1

    titles.sort(key=rank)
    return titles


def _match_score(filename: str, titles: list[str]) -> int:
    stem = normalize_title(Path(filename).stem)
    if not stem:
        return 0
    targets = {normalize_title(title) for title in titles}
    # Archive items are user uploads, so be strict: a fuzzy match can easily
    # pick a romhack or a sequel instead of the requested game.
    return 100 if stem in targets else 0


def _myrient_directory_names(game) -> list[str]:
    dat_file = getattr(game.platform, "dat_file", None)
    names = []
    if dat_file and dat_file.name:
        names.append(dat_file.name)
    names.append(game.platform.name)
    candidates = []
    for name in names:
        for suffix in ("", " (Headered)", " (Decrypted)", " (BigEndian)"):
            candidate = f"{name}{suffix}"
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def search_myrient(indexer: Indexer, game) -> list[Release]:
    dat_file = getattr(game.platform, "dat_file", None)
    if dat_file is None or not dat_file.name:
        raise IndexerError(
            "This platform has no DAT, so its Myrient folder is unknown."
        )
    collection = (
        "Redump" if dat_file.source == "redump" else "No-Intro"
    )
    base = (indexer.base_url or "https://myrient.erista.me").rstrip("/")
    base = base.removesuffix("/files")

    releases = []
    unavailable = False
    for directory in _myrient_directory_names(game):
        for title in _game_titles(game):
            filename = f"{title}.zip"
            url = (
                f"{base}/files/{collection}/{quote(directory)}/"
                f"{quote(filename)}"
            )
            status, headers = _head(url)
            content_type = headers.get("Content-Type", "")
            if status == 200 and "text/html" not in content_type.lower():
                releases.append(
                    Release(
                        indexer_id=indexer.pk,
                        indexer_name=indexer.name,
                        title=filename,
                        url=url,
                        filename=filename,
                        size=_int(headers.get("Content-Length")),
                    )
                )
                break
            if status == 200 and "text/html" in content_type.lower():
                unavailable = True
        if releases:
            break

    if not releases:
        if unavailable:
            raise IndexerError(
                "Myrient returned its shutdown page. It has been offline since "
                "31 March 2026; point this indexer at a working mirror or use "
                "Internet Archive."
            )
        raise IndexerError(
            f"No Myrient file was found for “{game.title}” in {collection}."
        )
    return releases


def _archive_queries(game) -> list[str]:
    queries = []
    for title in _game_titles(game):
        title = title.replace('"', " ").strip()
        if title and f'title:("{title}")' not in queries:
            queries.append(f'title:("{title}")')
    return queries


def search_archive_org(indexer: Indexer, game) -> list[Release]:
    base = (indexer.base_url or "https://archive.org").rstrip("/")
    allowed = _allowed_extensions(game)
    titles = _game_titles(game)
    candidates: list[tuple[int, Release]] = []
    seen_urls: set[str] = set()
    seen_identifiers: set[str] = set()

    for query in _archive_queries(game):
        params = [
            ("q", query),
            ("fl[]", "identifier"),
            ("rows", "10"),
            ("output", "json"),
        ]
        data = _fetch_json(f"{base}/advancedsearch.php?{urlencode(params)}")
        for doc in data.get("response", {}).get("docs", []):
            identifier = doc.get("identifier")
            if not identifier or identifier in seen_identifiers:
                continue
            seen_identifiers.add(identifier)
            metadata = _fetch_json(
                f"{base}/metadata/{quote(identifier, safe='')}"
            )
            for item in metadata.get("files", []):
                name = item.get("name", "")
                if not name or name.startswith("__"):
                    continue
                extension = Path(name).suffix.lower()
                if extension not in allowed:
                    continue
                score = _match_score(name, titles)
                if not score:
                    continue
                url = (
                    f"{base}/download/{quote(identifier, safe='')}/"
                    f"{quote(name, safe='/')}"
                )
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                candidates.append(
                    (
                        score,
                        Release(
                            indexer_id=indexer.pk,
                            indexer_name=indexer.name,
                            title=name,
                            url=url,
                            filename=Path(name).name,
                            size=_int(item.get("size")),
                        ),
                    )
                )
            if candidates:
                break
        if candidates:
            break

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    if not candidates:
        raise IndexerError(
            f"Internet Archive has no file matching “{game.title}”."
        )
    return [release for _score, release in candidates[:10]]


def search_minerva(indexer: Indexer, game) -> list[Release]:
    base = (indexer.base_url or "https://minerva-archive.org").rstrip("/")
    titles = _game_titles(game)
    query = titles[0]
    params = [("query", query), ("offset", "0")]
    data = _fetch_json(
        f"{base}/v1/api/rom/search?{urlencode(params)}"
    )
    if not isinstance(data, list):
        raise IndexerError("MiNERVA returned an unexpected response.")

    allowed = _allowed_extensions(game)
    releases: list[Release] = []
    seen: set[tuple[str, str]] = set()
    for item in data:
        full_path = str(item.get("full_path") or "")
        magnet = str(item.get("magnet") or "")
        if not full_path or not magnet:
            continue
        so_id = item.get("so_id")
        if so_id and "so=" not in magnet:
            magnet = f"{magnet}&so={so_id}"
        filename = Path(full_path.replace("\\", "/")).name
        extension = Path(filename).suffix.lower()
        if extension not in allowed:
            continue
        if not _match_score(filename, titles):
            continue
        key = (filename, magnet)
        if key in seen:
            continue
        seen.add(key)
        releases.append(
            Release(
                indexer_id=indexer.pk,
                indexer_name=indexer.name,
                title=filename,
                url=magnet,
                filename=filename,
                protocol=Indexer.Protocol.TORRENT,
            )
        )
        if len(releases) >= 20:
            break

    if not releases:
        raise IndexerError(
            f"MiNERVA has no torrent matching “{game.title}”."
        )
    return releases


def search_prowlarr(indexer: Indexer, game) -> list[Release]:
    if not indexer.prowlarr_indexer_id:
        raise IndexerError("This Prowlarr indexer has no remote ID.")
    if not indexer.api_key:
        raise IndexerError("The Prowlarr API key is missing.")
    base = (indexer.base_url or "").rstrip("/")
    params = [
        ("query", game.title),
        ("type", "search"),
        ("indexerIds", str(indexer.prowlarr_indexer_id)),
        ("limit", "50"),
    ]
    data = _fetch_json(
        f"{base}/api/v1/search?{urlencode(params)}",
        headers={"X-Api-Key": indexer.api_key},
    )
    if not isinstance(data, list):
        raise IndexerError("Prowlarr returned an unexpected response.")

    releases: list[Release] = []
    for result in data:
        if result.get("protocol") != "torrent":
            continue
        url = result.get("magnetUrl") or result.get("downloadUrl") or ""
        title = result.get("title") or result.get("guid") or ""
        if not url or not title:
            continue
        releases.append(
            Release(
                indexer_id=indexer.pk,
                indexer_name=indexer.name,
                title=title,
                url=url,
                filename=title,
                size=_int(result.get("size")),
                protocol=Indexer.Protocol.TORRENT,
            )
        )
    if not releases:
        raise IndexerError(
            f"Prowlarr returned no torrent releases for “{game.title}”."
        )
    return releases[:25]


def search_releases(game) -> tuple[list[Release], list[str]]:
    """Search every enabled direct indexer for ``game``."""
    releases: list[Release] = []
    errors: list[str] = []
    indexers = Indexer.objects.filter(enabled=True).order_by("priority", "name")
    for indexer in indexers:
        implementation = indexer.implementation
        try:
            if implementation == Indexer.Implementation.MYRIENT or (
                "myrient" in (indexer.base_url or "").lower()
            ):
                releases.extend(search_myrient(indexer, game))
            elif implementation == Indexer.Implementation.ARCHIVE_ORG or (
                "archive.org" in (indexer.base_url or "").lower()
            ):
                releases.extend(search_archive_org(indexer, game))
            elif implementation == Indexer.Implementation.MINERVA or (
                "minerva-archive.org" in (indexer.base_url or "").lower()
            ):
                releases.extend(search_minerva(indexer, game))
            elif implementation == Indexer.Implementation.PROWLARR:
                releases.extend(search_prowlarr(indexer, game))
            else:
                errors.append(
                    f"{indexer.name}: unsupported indexer implementation."
                )
        except IndexerError as exc:
            errors.append(f"{indexer.name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - one indexer must not break others
            errors.append(f"{indexer.name}: {exc}")
    return releases, errors


__all__ = [
    "IndexerError",
    "Release",
    "search_archive_org",
    "search_minerva",
    "search_myrient",
    "search_prowlarr",
    "search_releases",
]
