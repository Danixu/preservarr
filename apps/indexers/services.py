"""Search built-in direct-download indexers (Internet Archive)."""

from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from statistics import median
from urllib.error import HTTPError, URLError
from urllib.parse import (
    quote,
    quote_plus,
    unquote,
    urlencode,
    urljoin,
    urlsplit,
)
from urllib.request import Request

from bs4 import BeautifulSoup
from django.conf import settings

from apps.core.outbound import open_url as urlopen
from apps.core.outbound import read_limited
from apps.dats.index import DatIndex
from apps.dats.mame_catalogue import arcade_set_definition
from apps.dats.mame_source import is_mame_platform
from apps.games.titles import normalize_loose_title
from apps.indexers.models import Indexer
from apps.indexers.platforms import best_console, platform_match
from apps.library.arcade import arcade_missing_member_names

USER_AGENT = "Preservarr/1.0 (self-hosted ROM manager)"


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
    info_url: str = ""
    source_path: str = ""
    platform: str = ""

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


def _fetch_text(url: str) -> str:
    request = _request(url)
    request.add_header(
        "Accept",
        "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    )
    try:
        with urlopen(
            request, timeout=settings.PRESERVARR_INDEXER_TIMEOUT
        ) as response:
            return read_limited(response).decode("utf-8", "replace")
    except HTTPError as exc:
        raise IndexerError(f"HTTP {exc.code} on {url}") from exc
    except (URLError, OSError) as exc:
        raise IndexerError(str(exc)) from exc


def _xml_root(content: str):
    try:
        return ET.fromstring(content)
    except ET.ParseError as exc:
        raise IndexerError(f"Invalid XML feed: {exc}") from exc


def _torznab_attrs(item) -> dict[str, str]:
    attrs = {}
    for element in item.iter():
        if element.tag == "attr" or element.tag.endswith("}attr"):
            name = (element.attrib.get("name") or "").lower()
            if name:
                attrs[name] = element.attrib.get("value", "")
    return attrs


def _release_from_feed_item(item, indexer, protocol: str) -> Release | None:
    title = (item.findtext("title") or "").strip()
    if not title:
        return None
    enclosure = item.find("enclosure")
    attrs = _torznab_attrs(item)
    url = attrs.get("magneturl") or ""
    infohash = attrs.get("infohash") or ""
    if not url and infohash:
        url = f"magnet:?xt=urn:btih:{infohash}"
    if not url and enclosure is not None:
        url = enclosure.attrib.get("url", "")
    if not url:
        return None
    size = _int(attrs.get("size"))
    if size is None and enclosure is not None:
        size = _int(enclosure.attrib.get("length"))
    filename = Path(urlsplit(url).path).name or title
    return Release(
        indexer_id=indexer.pk,
        indexer_name=indexer.name,
        title=title,
        url=url,
        filename=filename,
        size=size,
        protocol=protocol,
        info_url=(
            item.findtext("comments")
            or item.findtext("link")
            or ""
        ),
    )


def _fetch_json(url: str, headers: dict[str, str] | None = None):
    request = _request(url)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urlopen(
            request, timeout=settings.PRESERVARR_INDEXER_TIMEOUT
        ) as response:
            return json.loads(read_limited(response).decode("utf-8"))
    except HTTPError as exc:
        raise IndexerError(
            f"HTTP {exc.code} on {url}"
        ) from exc
    except (URLError, OSError, ValueError) as exc:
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


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _allowed_extensions(game) -> set[str]:
    extensions = {
        extension.lower()
        for extension in (game.platform.extension_list or [])
        if extension.startswith(".")
    }
    if is_mame_platform(game.platform):
        definition = arcade_set_definition(game)
        if definition is not None:
            for member in (*definition.members, *definition.disks):
                suffix = Path(member.name).suffix.lower()
                if suffix:
                    extensions.add(suffix)
            extensions.add(".chd")
    # Platforms without configured extensions fall back to archives.
    return extensions or {".zip", ".7z"}


def expected_size(game, *, index=None) -> int | None:
    """Typical size of one dump of ``game`` according to its DAT.

    A game can have several regional entries (or discs) with the same title.
    The median avoids inflating the expected size by summing every region,
    which would make a correct file look suspiciously small.
    """
    if index is None:
        index = DatIndex.for_platform(game.platform)
    entries = index.entries_for_game(
        game.title,
        getattr(game, "variant_group", "") or "",
        short_name=getattr(game, "short_name", "") or "",
        region=getattr(game, "region", "") or "",
        selected=True,
    )
    if not entries and not is_mame_platform(game.platform):
        entries = index.entries_for_title(game.title)
    sizes = [entry.size for entry in entries if entry.size]
    if not sizes:
        return None
    return int(median(sizes))


def _max_release_size(
    game, expected: int | None = None, *, index=None
) -> int | None:
    """Upper bound inferred from the game's DAT entries."""
    if index is None:
        index = DatIndex.for_platform(game.platform)
    if not index.entries:
        return None
    raw_size = expected if expected is not None else expected_size(game, index=index)
    if not raw_size:
        raw_size = max((entry.size or 0 for entry in index.entries), default=0)
    if not raw_size:
        return None
    # Archives are normally smaller, so anything well above the dump size is
    # a pack or a release for another platform. Keep a generous margin for
    # multi-file or multi-disc releases.
    return int(raw_size * 2 + 10 * 1024 * 1024)


def size_is_plausible(
    game, release, expected: int | None = None, *, index=None
) -> bool:
    """Whether a known release size fits the DAT for this game.

    Unknown sizes are accepted: only a confident mismatch is rejected, so
    indexers that do not report a size keep working.
    """
    if is_mame_platform(game.platform):
        if not release.size:
            return True
        definition = arcade_set_definition(game)
        if definition is None:
            return True
        sizes = [member.size for member in definition.members if member.size]
        if not sizes:
            return True
        total = sum(sizes)
        limit = max(total * 2, max(sizes) * 3) + 10 * 1024 * 1024
        return release.size <= limit
    if expected is None:
        expected = expected_size(game, index=index)
    if not release.size or not expected:
        return True
    ratio = release.size / expected
    return 0.02 <= ratio <= 2.5


def _size_is_plausible(release: Release, limit: int | None) -> bool:
    if limit is None or not release.size:
        return True
    return release.size <= limit


def _game_titles(game, *, index=None) -> list[str]:
    """Equivalent DAT names first, then the plain game title."""
    if is_mame_platform(game.platform):
        titles: list[str] = []
        short_name = (game.short_name or "").strip()
        if short_name:
            titles.append(short_name)
        for name in arcade_missing_member_names(game)[:12]:
            if name not in titles:
                titles.append(name)
        if game.title and game.title not in titles:
            titles.append(game.title)
        return titles
    titles = []
    if index is None:
        index = DatIndex.for_platform(game.platform)
    target = normalize_loose_title(game.title)
    if index.entries:
        for entry in index.by_loose.get(target, []):
            if normalize_loose_title(entry.name) != target:
                continue
            for candidate in (
                entry.name,
                Path(entry.rom_name).stem if entry.rom_name else "",
            ):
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


def _stem_without_archive(name: str) -> str:
    stem = Path(name).stem
    while Path(stem).suffix.lower() in {".zip", ".7z"}:
        stem = Path(stem).stem
    return stem


def _match_score(
    filename: str, titles: list[str], rom_extensions: set[str]
) -> int:
    base_name = Path(str(filename).replace("\\", "/")).name
    raw_targets = {title.casefold() for title in titles if title}
    stem_raw = _stem_without_archive(base_name)
    if (
        base_name.casefold() in raw_targets
        or stem_raw.casefold() in raw_targets
    ):
        return 120
    stem = stem_raw
    suffix = Path(stem).suffix.lower()
    if suffix in rom_extensions:
        stem = Path(stem).stem
    stem = normalize_loose_title(stem)
    if not stem:
        return 0
    targets = {normalize_loose_title(title) for title in titles}
    # Archive items are user uploads, so be strict: a fuzzy match can easily
    # pick a romhack or a sequel instead of the requested game.
    return 100 if stem in targets else 0


def _search_queries(game) -> list[str]:
    if is_mame_platform(game.platform):
        return _game_titles(game) or [game.title]
    return [game.title]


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
                score = _match_score(name, titles, allowed)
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
                            info_url=(
                                f"{base}/details/"
                                f"{quote(identifier, safe='')}"
                            ),
                        ),
                    )
                )
            if candidates:
                break
        if candidates:
            break

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [release for _score, release in candidates[:10]]


@lru_cache(maxsize=8)
def _minerva_consoles(base: str) -> tuple[str, ...]:
    """Console names MiNERVA accepts as a server-side search filter."""
    try:
        data = _fetch_json(f"{base}/v1/api/rom/filters")
    except IndexerError:
        return ()
    if not isinstance(data, dict):
        return ()
    return tuple(
        str(name) for name in data.get("consoles") or [] if name
    )


_MINERVA_ROM_DATA_RE = re.compile(
    r'<script id="rom-data" type="application/json">(.*?)</script>',
    re.DOTALL,
)


@lru_cache(maxsize=2048)
def _minerva_details(base: str, rom_id: int) -> dict:
    """Size, console and hashes shown on a MiNERVA ROM detail page.

    The search endpoint only returns the path and magnet; the detail page
    embeds the rest as JSON. Fetching a few of these makes it possible to
    reject releases for another platform or with an impossible size.
    """
    try:
        with urlopen(
            _request(f"{base}/rom?id={rom_id}"),
            timeout=settings.PRESERVARR_INDEXER_TIMEOUT,
        ) as response:
            text = read_limited(response).decode("utf-8", "replace")
    except (HTTPError, URLError, OSError):
        return {}
    match = _MINERVA_ROM_DATA_RE.search(text)
    if match is None:
        return {}
    try:
        data = json.loads(html.unescape(match.group(1)))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def search_minerva(indexer: Indexer, game) -> list[Release]:
    base = (indexer.base_url or "https://minerva-archive.org").rstrip("/")
    dat_index = DatIndex.for_platform(game.platform)
    titles = _game_titles(game, index=dat_index)
    queries: list[str] = []
    candidates_for_query = (*titles, game.title, normalize_loose_title(game.title))
    for candidate in candidates_for_query:
        if candidate and candidate not in queries:
            queries.append(candidate)

    console = best_console(game.platform, _minerva_consoles(base))
    max_size = _max_release_size(game, index=dat_index)

    data: list = []
    last_error: IndexerError | None = None
    for query in queries:
        params = [("query", query), ("offset", "0")]
        if console:
            params.append(("console", console))
        if max_size:
            params.append(("max_size", str(max_size)))
        try:
            found = _fetch_json(
                f"{base}/v1/api/rom/search?{urlencode(params)}"
            )
        except IndexerError as exc:
            last_error = exc
            # Some titles make the API return 404; retry with a simpler one.
            if "HTTP 404" in str(exc):
                continue
            raise
        if isinstance(found, list) and found:
            data.extend(found)
            if not is_mame_platform(game.platform):
                break

    if last_error is not None and not data:
        raise last_error
    if not isinstance(data, list):
        raise IndexerError("MiNERVA returned an unexpected response.")

    allowed = _allowed_extensions(game)
    candidates: list[tuple[int, Release, int | None]] = []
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
        if not _match_score(filename, titles, allowed):
            continue
        key = (filename, magnet)
        if key in seen:
            continue
        seen.add(key)
        release = Release(
            indexer_id=indexer.pk,
            indexer_name=indexer.name,
            title=filename,
            url=magnet,
            filename=filename,
            size=_int(
                item.get("size")
                or item.get("size_bytes")
                or item.get("file_size")
            ),
            protocol=Indexer.Protocol.TORRENT,
            info_url=(
                f"{base}/rom?id={item.get('id')}"
                if item.get("id") is not None
                else ""
            ),
            source_path=full_path.removeprefix("./"),
        )
        # Prefer candidates whose path already names the right platform, then
        # unknown ones. Detail pages are only fetched for the top candidates.
        match = platform_match(game, release)
        priority = 0 if match > 0 else (1 if match == 0 else 2)
        candidates.append((priority, release, item.get("id")))
        if len(candidates) >= 40:
            break

    if not candidates:
        return []

    candidates.sort(key=lambda value: value[0])
    selected = candidates[:8]

    def enrich(entry):
        priority, release, rom_id = entry
        if rom_id is None:
            return priority, release
        details = _minerva_details(base, int(rom_id))
        if not details:
            return priority, release
        return priority, replace(
            release,
            size=_int(details.get("size")) or release.size,
            platform=str(
                details.get("console") or details.get("platform") or ""
            ),
        )

    with ThreadPoolExecutor(max_workers=min(4, len(selected))) as executor:
        enriched = list(executor.map(enrich, selected))

    releases: list[Release] = []
    for priority, release in sorted(enriched, key=lambda value: value[0]):
        if platform_match(game, release) < 0:
            continue
        if not size_is_plausible(game, release, index=dat_index):
            continue
        releases.append(release)
        if len(releases) >= 20:
            break
    return releases


def search_prowlarr(indexer: Indexer, game) -> list[Release]:
    if not indexer.prowlarr_indexer_id:
        raise IndexerError("This Prowlarr indexer has no remote ID.")
    if not indexer.api_key:
        raise IndexerError("The Prowlarr API key is missing.")
    base = (indexer.base_url or "").rstrip("/")
    queries = _search_queries(game)
    releases: list[Release] = []
    seen: set[tuple[str, str]] = set()
    for query in queries:
        params = [
            ("query", query),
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
        for result in data:
            if result.get("protocol") != "torrent":
                continue
            url = result.get("magnetUrl") or result.get("downloadUrl") or ""
            title = result.get("title") or result.get("guid") or ""
            if not url or not title:
                continue
            key = (url, title)
            if key in seen:
                continue
            seen.add(key)
            releases.append(
                Release(
                    indexer_id=indexer.pk,
                    indexer_name=indexer.name,
                    title=title,
                    url=url,
                    filename=title,
                    size=_int(result.get("size")),
                    protocol=Indexer.Protocol.TORRENT,
                    info_url=(
                        result.get("infoUrl")
                        or (
                            result.get("guid")
                            if str(result.get("guid") or "").startswith("http")
                            else ""
                        )
                    ),
                )
            )
    return releases[:25]


def search_torznab(indexer: Indexer, game) -> list[Release]:
    base = (indexer.base_url or "").rstrip("/")
    if not base:
        raise IndexerError("The Torznab URL is empty.")
    endpoint = (
        base
        if base.endswith(("/api", "/torznab"))
        else f"{base}/api"
    )
    releases: list[Release] = []
    seen: set[tuple[str, str]] = set()
    for query in _search_queries(game):
        params = [
            ("t", "search"),
            ("q", query),
            ("limit", "100"),
        ]
        if indexer.api_key:
            params.append(("apikey", indexer.api_key))
        categories = [
            str(value)
            for value in (indexer.categories or [])
            if value is not None
        ]
        if categories:
            params.append(("cat", ",".join(categories)))
        root = _xml_root(_fetch_text(f"{endpoint}?{urlencode(params)}"))
        for item in root.iter("item"):
            release = _release_from_feed_item(
                item, indexer, Indexer.Protocol.TORRENT
            )
            if release is None:
                continue
            key = (release.url, release.title)
            if key in seen:
                continue
            seen.add(key)
            releases.append(release)
    return releases[:50]


def search_rss(indexer: Indexer, game) -> list[Release]:
    if not indexer.base_url:
        raise IndexerError("The RSS URL is empty.")
    root = _xml_root(_fetch_text(indexer.base_url))
    titles = _game_titles(game)
    targets = {normalize_loose_title(title) for title in titles}
    protocol = (
        Indexer.Protocol.TORRENT
        if indexer.protocol == Indexer.Protocol.TORRENT
        else Indexer.Protocol.DIRECT
    )
    releases = []
    for item in root.iter("item"):
        release = _release_from_feed_item(item, indexer, protocol)
        if release is None:
            continue
        normalized = normalize_loose_title(release.title)
        if not any(target and target in normalized for target in targets):
            continue
        releases.append(release)
    return releases[:50]


SIZE_UNITS = {
    "b": 1,
    "byte": 1,
    "bytes": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}


def _parse_size(text: str) -> int | None:
    match = re.search(
        r"([\d.,]+)\s*(bytes?|[kmgt]i?b)\b", text or "", re.IGNORECASE
    )
    if not match:
        return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = match.group(2).casefold()
    return int(value * SIZE_UNITS.get(unit, 1))


def _html_text(node) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def search_html(indexer: Indexer, game) -> list[Release]:
    """Search one user-configured HTML page using CSS selectors."""
    template = (indexer.html_search_url or "").strip()
    if not template:
        raise IndexerError("The HTML search URL is empty.")
    if "{query}" not in template:
        raise IndexerError(
            "The HTML search URL must contain a {query} placeholder."
        )
    result_selector = (indexer.html_result_selector or "").strip()
    if not result_selector:
        raise IndexerError("The HTML result selector is empty.")
    title_selector = (indexer.html_title_selector or "").strip()
    link_selector = (indexer.html_link_selector or "").strip()
    size_selector = (indexer.html_size_selector or "").strip()
    filename_selector = (indexer.html_filename_selector or "").strip()
    releases: list[Release] = []
    seen: set[tuple[str, str]] = set()
    for query in _search_queries(game):
        search_url = urljoin(
            indexer.base_url or "",
            template.replace("{query}", quote_plus(query)),
        )
        html_text = _fetch_text(search_url)
        try:
            soup = BeautifulSoup(html_text, "html.parser")
            rows = soup.select(result_selector)
        except Exception as exc:
            raise IndexerError(
                f"Could not parse the HTML page: {exc}"
            ) from exc
        for row in rows[:100]:
            title_node = (
                row.select_one(title_selector) if title_selector else None
            )
            title = _html_text(title_node) or _html_text(row)
            if not title:
                continue
            if link_selector:
                link_node = row.select_one(link_selector)
            elif getattr(row, "name", "") == "a" and row.get("href"):
                link_node = row
            else:
                link_node = row.select_one("a[href]")
            href = (link_node.get("href") or "").strip() if link_node else ""
            if not href:
                continue
            link = urljoin(search_url, href)
            filename = ""
            if filename_selector:
                filename = _html_text(row.select_one(filename_selector))
            if not filename:
                path_name = unquote(urlsplit(link).path.rsplit("/", 1)[-1])
                filename = path_name or title
            size = None
            if size_selector:
                size = _parse_size(_html_text(row.select_one(size_selector)))
            protocol = (
                Indexer.Protocol.TORRENT
                if link.startswith("magnet:")
                or indexer.protocol == Indexer.Protocol.TORRENT
                else Indexer.Protocol.DIRECT
            )
            key = (link, title)
            if key in seen:
                continue
            seen.add(key)
            releases.append(
                Release(
                    indexer_id=indexer.pk,
                    indexer_name=indexer.name,
                    title=title,
                    url=link,
                    filename=filename,
                    size=size,
                    protocol=protocol,
                    info_url=link if not link.startswith("magnet:") else "",
                )
            )
    return releases[:100]


def is_headerless_release(release: Release) -> bool:
    """Headerless dumps need headers before emulators can use them."""
    haystack = (
        f"{release.source_path} {release.title} {release.filename}"
    ).casefold()
    return "headerless" in haystack


def search_indexer(indexer: Indexer, game) -> list[Release]:
    """Search one indexer using the provider selected for it."""
    implementation = indexer.implementation
    host = _host(indexer.base_url or "")
    if implementation == Indexer.Implementation.ARCHIVE_ORG or (
        host == "archive.org" or host.endswith(".archive.org")
    ):
        releases = search_archive_org(indexer, game)
    elif implementation == Indexer.Implementation.MINERVA or (
        host == "minerva-archive.org"
        or host.endswith(".minerva-archive.org")
    ):
        releases = search_minerva(indexer, game)
    elif implementation == Indexer.Implementation.PROWLARR:
        releases = search_prowlarr(indexer, game)
    elif implementation == Indexer.Implementation.TORZNAB:
        releases = search_torznab(indexer, game)
    elif implementation == Indexer.Implementation.RSS:
        releases = search_rss(indexer, game)
    elif implementation == Indexer.Implementation.HTML:
        releases = search_html(indexer, game)
    else:
        raise IndexerError("Unsupported indexer implementation.")

    dat_index = DatIndex.for_platform(game.platform)
    expected = expected_size(game, index=dat_index)
    limit = _max_release_size(game, expected, index=dat_index)
    return [
        release
        for release in releases
        if platform_match(game, release) >= 0
        and _size_is_plausible(release, limit)
        and size_is_plausible(game, release, expected, index=dat_index)
        and not is_headerless_release(release)
    ]


def search_releases(game) -> tuple[list[Release], list[str]]:
    """Search every enabled direct indexer for ``game``."""
    releases: list[Release] = []
    errors: list[str] = []
    indexers = Indexer.objects.filter(enabled=True).order_by("priority", "name")
    for indexer in indexers:
        try:
            releases.extend(search_indexer(indexer, game))
        except IndexerError as exc:
            errors.append(f"{indexer.name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - one indexer must not break others
            errors.append(f"{indexer.name}: {exc}")
    return releases, errors


__all__ = [
    "IndexerError",
    "Release",
    "is_headerless_release",
    "search_archive_org",
    "search_html",
    "search_indexer",
    "search_minerva",
    "search_prowlarr",
    "search_releases",
    "search_rss",
    "search_torznab",
]
