"""Game metadata lookup and storage.

ScreenScraper, IGDB and RomM are supported metadata sources. They provide
localised names, synopses, genres and release dates depending on the provider.
This module only reads text metadata; artwork keeps using the Libretro cover
pipeline.
"""

from __future__ import annotations

import html
import json
import logging
import re
import ssl
import time
from datetime import datetime
from datetime import timezone as dt_timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from django.conf import settings
from django.utils import timezone
from django.utils.html import strip_tags

from apps.core.outbound import open_url as urlopen
from apps.core.outbound import read_limited
from apps.games.models import Game
from apps.games.titles import TAG_RE, normalize_loose_title

logger = logging.getLogger(__name__)

API_ROOT = "https://api.screenscraper.fr/api2/"
IGDB_API_ROOT = "https://api.igdb.com/v4/"
IGDB_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_PLATFORMS_CACHE_HOURS = 24 * 7
IGDB_REQUEST_INTERVAL = 0.27
THEGAMESDB_API_ROOT = "https://api.thegamesdb.net/"
THEGAMESDB_CACHE_HOURS = 24 * 7
THEGAMESDB_REQUEST_INTERVAL = 0.25
MOBYGAMES_API_ROOT = "https://api.mobygames.com/v1/"
MOBYGAMES_CACHE_HOURS = 24 * 7
MOBYGAMES_REQUEST_INTERVAL = 1.05
SYSTEMS_CACHE_HOURS = 24 * 7
REQUEST_TIMEOUT = 20
MATCH_THRESHOLD = 0.75

_igdb_token: dict | None = None
_igdb_last_request = 0.0
_thegamesdb_last_request = 0.0
_thegamesdb_tables_cache: dict | None = None
_mobygames_last_request = 0.0
_mobygames_platforms_cache: list[dict] | None = None

# RomM slug -> names ScreenScraper uses for the same system.
SYSTEM_ALIASES = {
    "nes": ["nintendo entertainment system", "nes"],
    "fds": ["family computer disk system", "famicom disk system"],
    "snes": [
        "super nintendo entertainment system",
        "super nintendo",
        "snes",
        "super famicom",
    ],
    "n64": ["nintendo 64", "n64"],
    "ngc": ["gamecube", "nintendo gamecube"],
    "wii": ["wii"],
    "wiiu": ["wii u"],
    "gb": ["game boy", "nintendo game boy"],
    "gbc": ["game boy color", "nintendo game boy color"],
    "gba": ["game boy advance", "nintendo game boy advance"],
    "nds": ["nintendo ds", "nds"],
    "3ds": ["nintendo 3ds", "3ds"],
    "virtualboy": ["virtual boy"],
    "genesis": ["megadrive", "mega drive", "genesis", "sega mega drive"],
    "sega32": ["sega 32x", "32x"],
    "segacd": ["sega cd", "mega cd", "sega mega cd"],
    "saturn": ["saturn", "sega saturn"],
    "dc": ["dreamcast", "sega dreamcast"],
    "gamegear": ["game gear", "sega game gear"],
    "psx": ["playstation", "ps1"],
    "ps2": ["playstation 2", "ps2"],
    "psp": ["playstation portable", "psp"],
    "atari2600": ["atari 2600"],
    "atari7800": ["atari 7800"],
    "lynx": ["atari lynx"],
    "jaguar": ["atari jaguar"],
    "turbografx16": ["pc engine", "turbografx-16", "turbografx 16"],
    "pcengine": ["pc engine", "turbografx-16", "turbografx 16"],
    "neogeo": ["neo geo", "neogeo"],
    "neogeocd": ["neo geo cd", "neogeo cd"],
    "msx": ["msx"],
}

# ScreenScraper region code used to pick the release date of a game.
DATE_REGIONS = {
    Game.Region.USA: "us",
    Game.Region.EUROPE: "eu",
    Game.Region.JAPAN: "jp",
    Game.Region.WORLD: "wor",
    Game.Region.GERMANY: "de",
    Game.Region.FRANCE: "fr",
    Game.Region.SPAIN: "sp",
    Game.Region.ITALY: "it",
    Game.Region.BRAZIL: "br",
    Game.Region.KOREA: "kr",
    Game.Region.AUSTRALIA: "au",
}


class MetadataError(Exception):
    """Raised when a metadata provider cannot be reached or returns bad data."""


def _clean_text(value) -> str:
    if not value:
        return ""
    if isinstance(value, dict):
        value = value.get("text") or value.get("nom") or ""
    text = html.unescape(strip_tags(str(value)))
    return re.sub(r"\s+", " ", text).strip()


DEMO_TEXT = {
    "en": ("Demo synopsis for {title} on {platform}.", "Platformer"),
    "es": ("Sinopsis de demostración de {title} para {platform}.", "Plataformas"),
    "fr": ("Synopsis de démonstration de {title} sur {platform}.", "Plateforme"),
    "de": ("Demo-Synopsis für {title} auf {platform}.", "Plattform"),
    "it": ("Sinossi dimostrativa di {title} per {platform}.", "Piattaforme"),
    "pt": ("Sinopse de demonstração de {title} para {platform}.", "Plataformas"),
}


def metadata_provider() -> str:
    from apps.core.models import AppSetting

    provider = AppSetting.get_solo().metadata_provider or "screenscraper"
    if provider == "demo" and not settings.DEBUG:
        # Demo metadata is a development aid and must never run in production.
        return "screenscraper"
    return provider


def screen_scraper_configured() -> bool:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    devid = settings.SCREENSCRAPER_DEVID or app_settings.screenscraper_devid
    devpassword = (
        settings.SCREENSCRAPER_DEVPASSWORD
        or app_settings.screenscraper_devpassword
    )
    softname = (
        settings.SCREENSCRAPER_SOFTNAME
        or app_settings.screenscraper_softname
    )
    return bool(devid and devpassword and softname)


def romm_settings() -> tuple[str, str]:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    url = (app_settings.romm_url or "").strip().rstrip("/")
    if url.endswith("/api"):
        url = url[:-4].rstrip("/")
    return url, (app_settings.romm_api_key or "").strip()


def romm_configured() -> bool:
    url, api_key = romm_settings()
    return bool(url and api_key)


def romm_ignore_ssl() -> bool:
    from apps.core.models import AppSetting

    return bool(AppSetting.get_solo().romm_ignore_ssl)


def _ssl_context():
    if romm_ignore_ssl():
        return ssl._create_unverified_context()
    return None


def igdb_settings() -> tuple[str, str]:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    client_id = (
        settings.IGDB_CLIENT_ID or app_settings.igdb_client_id
    ).strip()
    client_secret = (
        settings.IGDB_CLIENT_SECRET or app_settings.igdb_client_secret
    ).strip()
    return client_id, client_secret


def igdb_configured() -> bool:
    client_id, client_secret = igdb_settings()
    return bool(client_id and client_secret)


def thegamesdb_settings() -> str:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    return (
        settings.THEGAMESDB_API_KEY or app_settings.thegamesdb_api_key
    ).strip()


def thegamesdb_configured() -> bool:
    return bool(thegamesdb_settings())


def mobygames_settings() -> str:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    return (
        settings.MOBYGAMES_API_KEY or app_settings.mobygames_api_key
    ).strip()


def mobygames_configured() -> bool:
    return bool(mobygames_settings())


def metadata_provider_configured() -> bool:
    provider = metadata_provider()
    if provider == "demo":
        return True
    if provider == "romm":
        return romm_configured()
    if provider == "igdb":
        return igdb_configured()
    if provider == "thegamesdb":
        return thegamesdb_configured()
    if provider == "mobygames":
        return mobygames_configured()
    return screen_scraper_configured()


def _auth_params() -> dict[str, str]:
    from apps.core.models import AppSetting

    app_settings = AppSetting.get_solo()
    params = {
        "devid": settings.SCREENSCRAPER_DEVID
        or app_settings.screenscraper_devid,
        "devpassword": settings.SCREENSCRAPER_DEVPASSWORD
        or app_settings.screenscraper_devpassword,
        "softname": settings.SCREENSCRAPER_SOFTNAME
        or app_settings.screenscraper_softname
        or "preservarr",
        "output": "json",
    }
    if app_settings.screenscraper_username:
        params["ssid"] = app_settings.screenscraper_username
    if app_settings.screenscraper_password:
        params["sspassword"] = app_settings.screenscraper_password
    return params


def _request_json(endpoint: str, extra: dict[str, str]) -> dict:
    params = _auth_params()
    params.update(extra)
    url = f"{API_ROOT}{endpoint}?{urlencode(params)}"
    request = Request(
        url,
        headers={"User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}"},
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = read_limited(response)
    except (HTTPError, URLError, TimeoutError) as exc:
        raise MetadataError(f"ScreenScraper request failed: {exc}") from exc

    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("ScreenScraper did not return JSON.") from exc

    if isinstance(data, dict) and data.get("erreur"):
        raise MetadataError(str(data["erreur"]))
    if not isinstance(data, dict) or "response" not in data:
        raise MetadataError("ScreenScraper returned an unexpected response.")
    return data["response"]


def _romm_request(path: str, params: dict | None = None):
    url, api_key = romm_settings()
    if not url:
        raise MetadataError("RomM URL is not configured.")
    if not api_key:
        raise MetadataError("RomM API key is not configured.")
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    request = Request(
        f"{url}/api/{path.lstrip('/')}{query}",
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        },
    )
    try:
        with urlopen(
            request,
            timeout=REQUEST_TIMEOUT,
            context=_ssl_context(),
        ) as response:
            payload = read_limited(response)
    except HTTPError as exc:
        raise MetadataError(
            f"RomM request failed: HTTP {exc.code}"
        ) from exc
    except (URLError, TimeoutError, ssl.SSLError) as exc:
        raise MetadataError(f"RomM request failed: {exc}") from exc
    try:
        return json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("RomM did not return JSON.") from exc


def _romm_platform_names(platform: dict) -> list[str]:
    names = []
    for key in (
        "slug",
        "fs_slug",
        "name",
        "display_name",
        "abbreviation",
    ):
        text = _clean_text(platform.get(key))
        if text:
            names.append(text)
    for value in platform.get("alternative_names") or []:
        text = _clean_text(value)
        if text:
            names.append(text)
    return names


def romm_platform_id(platform) -> str | None:
    """Find the RomM platform matching a Preservarr platform."""
    platforms = _romm_request("platforms")
    if isinstance(platforms, dict):
        platforms = platforms.get("items") or platforms.get("platforms") or []
    wanted = {normalize_loose_title(platform.slug), normalize_loose_title(platform.name)}
    for alias in SYSTEM_ALIASES.get(platform.slug, []):
        wanted.add(normalize_loose_title(alias))

    for item in platforms:
        if not isinstance(item, dict):
            continue
        names = {normalize_loose_title(name) for name in _romm_platform_names(item)}
        if wanted & names:
            return str(item.get("id") or "")
    for item in platforms:
        if not isinstance(item, dict):
            continue
        for name in _romm_platform_names(item):
            normalized = normalize_loose_title(name)
            if normalized and normalized in wanted:
                return str(item.get("id") or "")
    return None


def _fetch_romm_roms(platform, with_files: bool = False) -> list[dict]:
    platform_id = romm_platform_id(platform)
    if not platform_id:
        raise MetadataError("unsupported")
    roms: list[dict] = []
    offset = 0
    limit = 1000
    while True:
        params = {
            "platform_ids": [platform_id],
            "limit": limit,
            "offset": offset,
            "with_provider_metadata": "false",
            "with_char_index": "false",
            "with_filter_values": "false",
            "with_rom_id_index": "false",
        }
        if with_files:
            params["with_files"] = "true"
        payload = _romm_request("roms", params)
        items = payload.get("items") or []
        roms.extend(items)
        offset += len(items)
        total = payload.get("total")
        if (
            not items
            or len(items) < limit
            or (total is not None and offset >= int(total))
        ):
            break
    return roms


def _romm_names(rom: dict) -> list[str]:
    names = []
    for key in ("name", "fs_name", "fs_name_no_ext"):
        text = _clean_text(rom.get(key))
        if text:
            names.append(text)
    for value in rom.get("alternative_names") or []:
        text = _clean_text(value)
        if text:
            names.append(text)
    return names


def _romm_index(roms: list[dict]) -> dict[str, dict]:
    index = {}
    for rom in roms:
        for name in _romm_names(rom):
            index.setdefault(normalize_loose_title(name), rom)
    return index


def _match_romm_rom(
    game: Game, roms: list[dict], index: dict[str, dict]
) -> dict | None:
    title = TAG_RE.sub(" ", game.title)
    normalized = normalize_loose_title(title)
    found = index.get(normalized)
    if found is not None:
        return found
    best = None
    best_score = 0.0
    for rom in roms:
        names = _romm_names(rom) or [title]
        score = max(
            SequenceMatcher(None, normalized, normalize_loose_title(name)).ratio()
            for name in names
        )
        if score > best_score:
            best = rom
            best_score = score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best
    return None


def _romm_first(values) -> str:
    if isinstance(values, str):
        values = [values]
    for value in values or []:
        text = _clean_text(value)
        if text:
            return text
    return ""


def extract_romm_metadata(rom: dict, language: str = "en") -> dict:
    """Build a Preservarr metadata dict from one RomM ROM."""
    metadatum = rom.get("metadatum") or {}
    companies = metadatum.get("companies") or []
    developer = _romm_first(
        metadatum.get("developers") or companies
    )
    publisher = _romm_first(
        metadatum.get("publishers") or companies
    )
    genres = metadatum.get("genres") or []
    genre = ", ".join(
        text for text in (_clean_text(value) for value in genres) if text
    )
    release_year = None
    timestamp = metadatum.get("first_release_date")
    if isinstance(timestamp, (int, float)) and timestamp > 0:
        try:
            release_year = datetime.fromtimestamp(
                timestamp / 1000, tz=dt_timezone.utc
            ).year
        except (OverflowError, OSError, ValueError):
            release_year = None
    return {
        "description": _clean_text(rom.get("summary")),
        "developer": developer[:150],
        "publisher": publisher[:150],
        "genre": genre[:100],
        "release_year": release_year,
    }


def update_game_metadata_romm(
    game: Game, rom: dict, language: str = "en"
) -> bool:
    return _apply_metadata(
        game, extract_romm_metadata(rom, language)
    )


def _igdb_token_request() -> str:
    """Return a cached Twitch app token for the IGDB API."""
    global _igdb_token
    now = time.time()
    if _igdb_token and _igdb_token.get("expires_at", 0) > now + 60:
        return str(_igdb_token["token"])

    client_id, client_secret = igdb_settings()
    if not client_id or not client_secret:
        raise MetadataError(
            "IGDB client ID and client secret are not configured."
        )
    params = urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        }
    )
    request = Request(
        f"{IGDB_TOKEN_URL}?{params}",
        method="POST",
        headers={"User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}"},
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = read_limited(response)
    except HTTPError as exc:
        raise MetadataError(
            f"IGDB authentication failed: HTTP {exc.code}"
        ) from exc
    except (URLError, TimeoutError) as exc:
        raise MetadataError(f"IGDB authentication failed: {exc}") from exc
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("IGDB authentication did not return JSON.") from exc
    token = data.get("access_token")
    if not token:
        raise MetadataError("IGDB authentication returned no access token.")
    expires_in = int(data.get("expires_in") or 0)
    _igdb_token = {
        "token": token,
        "expires_at": now + max(expires_in, 60),
    }
    return token


def _igdb_request(endpoint: str, body: str, retry: bool = True):
    """POST an Apicalypse query to IGDB and return its JSON list."""
    global _igdb_last_request, _igdb_token
    token = _igdb_token_request()
    client_id, _client_secret = igdb_settings()

    wait = IGDB_REQUEST_INTERVAL - (time.monotonic() - _igdb_last_request)
    if wait > 0:
        time.sleep(wait)
    _igdb_last_request = time.monotonic()

    request = Request(
        f"{IGDB_API_ROOT}{endpoint}",
        data=body.encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/json",
            "Client-ID": client_id,
            "Authorization": f"Bearer {token}",
            "Content-Type": "text/plain",
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        },
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = read_limited(response)
    except HTTPError as exc:
        if exc.code == 401 and retry:
            _igdb_token = None
            return _igdb_request(endpoint, body, retry=False)
        detail = ""
        try:
            detail = exc.read(4096).decode("utf-8", "replace").strip()[:300]
        except (OSError, ValueError):
            detail = ""
        message = f"IGDB request failed: HTTP {exc.code}"
        if detail:
            message = f"{message} ({detail})"
        raise MetadataError(message) from exc
    except (URLError, TimeoutError) as exc:
        raise MetadataError(f"IGDB request failed: {exc}") from exc
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("IGDB did not return JSON.") from exc
    if not isinstance(data, list):
        raise MetadataError("IGDB returned an unexpected response.")
    return data


def _igdb_platforms_cache_path() -> Path:
    return Path(settings.DATA_DIR) / "igdb_platforms.json"


def _load_igdb_platforms() -> list[dict] | None:
    path = _igdb_platforms_cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - cached.get("saved_at", 0) > IGDB_PLATFORMS_CACHE_HOURS * 3600:
        return None
    platforms = cached.get("platforms")
    return platforms if isinstance(platforms, list) else None


def _save_igdb_platforms(platforms: list[dict]) -> None:
    path = _igdb_platforms_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"saved_at": time.time(), "platforms": platforms}),
            encoding="utf-8",
        )
    except OSError:
        logger.debug("Could not cache the IGDB platforms list")


def _igdb_platforms() -> list[dict]:
    platforms = _load_igdb_platforms()
    if platforms is not None:
        return platforms
    platforms = _igdb_request(
        "platforms",
        "fields id,name,alternative_name,abbreviation,slug; limit 500;",
    )
    if platforms:
        _save_igdb_platforms(platforms)
    return platforms


def _igdb_platform_names(platform: dict) -> list[str]:
    names = []
    for key in ("name", "alternative_name", "abbreviation", "slug"):
        text = _clean_text(platform.get(key))
        if text:
            names.append(text)
    return names


def _platform_wanted_names(platform) -> set[str]:
    wanted = {normalize_loose_title(platform.slug), normalize_loose_title(platform.name)}
    for dat_file in platform.dat_files.all():
        wanted.add(normalize_loose_title(dat_file.name))
    for alias in SYSTEM_ALIASES.get(platform.slug, []):
        wanted.add(normalize_loose_title(alias))
    try:
        from apps.platforms.catalog import load_catalog

        for entry in load_catalog():
            if entry.get("slug") != platform.slug:
                continue
            wanted.add(normalize_loose_title(entry.get("name") or ""))
            for alias in entry.get("aliases") or []:
                wanted.add(normalize_loose_title(alias))
            break
    except Exception:  # the catalogue is optional for metadata
        logger.debug("Could not read the platform catalogue aliases")
    wanted.discard("")
    return wanted


def igdb_platform_id(platform) -> str | None:
    """Find the IGDB platform id for a Preservarr Platform."""
    wanted = _platform_wanted_names(platform)
    platforms = _igdb_platforms()
    for item in platforms:
        names = {normalize_loose_title(name) for name in _igdb_platform_names(item)}
        if wanted & names:
            return str(item.get("id") or "")
    for item in platforms:
        for name in _igdb_platform_names(item):
            normalized = normalize_loose_title(name)
            if normalized and normalized in wanted:
                return str(item.get("id") or "")
    return None


def _igdb_game_names(payload: dict) -> list[str]:
    names = []
    text = _clean_text(payload.get("name"))
    if text:
        names.append(text)
    for item in payload.get("alternative_names") or []:
        text = _clean_text(item.get("name") if isinstance(item, dict) else item)
        if text:
            names.append(text)
    for item in payload.get("game_localizations") or []:
        text = _clean_text(item.get("name") if isinstance(item, dict) else item)
        if text:
            names.append(text)
    return names


def _pick_igdb_game(results: list[dict], title: str) -> dict | None:
    normalized_title = normalize_loose_title(title)
    best = None
    best_score = 0.0
    for result in results:
        if not isinstance(result, dict):
            continue
        names = _igdb_game_names(result) or [title]
        score = max(
            SequenceMatcher(None, normalized_title, normalize_loose_title(name)).ratio()
            for name in names
        )
        if score > best_score:
            best = result
            best_score = score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best
    return None


def _igdb_search_games(title: str, platform_id: str) -> list[dict]:
    clean_title = TAG_RE.sub(" ", title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    escaped = clean_title.replace("\\", "\\\\").replace('"', '\\"')
    body = (
        f'search "{escaped}"; '
        "fields name,summary,storyline,first_release_date,genres.name,"
        "involved_companies.company.name,involved_companies.developer,"
        "involved_companies.publisher,alternative_names.name,"
        "game_localizations.name,game_localizations.region,platforms.id; "
        f"where platforms = ({platform_id}); limit 20;"
    )
    return _igdb_request("games", body)


def extract_igdb_metadata(payload: dict, language: str = "en") -> dict:
    """Build a Preservarr metadata dict from an IGDB game."""
    companies = payload.get("involved_companies") or []
    developers = []
    publishers = []
    for item in companies:
        if not isinstance(item, dict):
            continue
        company = item.get("company") or {}
        name = _clean_text(company.get("name"))
        if not name:
            continue
        if item.get("developer"):
            developers.append(name)
        if item.get("publisher"):
            publishers.append(name)

    genres = payload.get("genres") or []
    genre = ", ".join(
        text
        for text in (
            _clean_text(item.get("name") if isinstance(item, dict) else item)
            for item in genres
        )
        if text
    )

    release_year = None
    timestamp = payload.get("first_release_date")
    if isinstance(timestamp, (int, float)) and timestamp > 0:
        try:
            release_year = datetime.fromtimestamp(
                timestamp, tz=dt_timezone.utc
            ).year
        except (OverflowError, OSError, ValueError):
            release_year = None

    return {
        "description": _clean_text(
            payload.get("summary") or payload.get("storyline")
        )[:2000],
        "developer": ", ".join(developers)[:150],
        "publisher": ", ".join(publishers)[:150],
        "genre": genre[:100],
        "release_year": release_year,
    }


def _igdb_game_by_id(game_id: int) -> dict | None:
    body = (
        "fields name,summary,storyline,first_release_date,genres.name,"
        "involved_companies.company.name,involved_companies.developer,"
        "involved_companies.publisher,alternative_names.name,"
        "game_localizations.name,platforms.id; "
        f"where id = {int(game_id)}; limit 1;"
    )
    results = _igdb_request("games", body)
    return results[0] if results and isinstance(results[0], dict) else None


def update_game_metadata_igdb(
    game: Game, platform_id: str, language: str = "en"
) -> bool:
    payload = (
        _igdb_game_by_id(game.igdb_id) if game.igdb_id else None
    )
    if payload is None:
        results = _igdb_search_games(game.title, platform_id)
        payload = _pick_igdb_game(results, game.title)
    if payload is None:
        return False
    return _apply_metadata(game, extract_igdb_metadata(payload, language))


def _thegamesdb_request(path: str, params: dict | None = None) -> dict:
    """GET a TheGamesDB endpoint with the API key and a small pause."""
    global _thegamesdb_last_request
    api_key = thegamesdb_settings()
    if not api_key:
        raise MetadataError("TheGamesDB API key is not configured.")

    wait = THEGAMESDB_REQUEST_INTERVAL - (
        time.monotonic() - _thegamesdb_last_request
    )
    if wait > 0:
        time.sleep(wait)
    _thegamesdb_last_request = time.monotonic()

    query = urlencode({"apikey": api_key, **(params or {})}, doseq=True)
    request = Request(
        f"{THEGAMESDB_API_ROOT}{path.lstrip('/')}?{query}",
        headers={
            "Accept": "application/json",
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        },
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = read_limited(response)
    except HTTPError as exc:
        raise MetadataError(
            f"TheGamesDB request failed: HTTP {exc.code}"
        ) from exc
    except (URLError, TimeoutError) as exc:
        raise MetadataError(f"TheGamesDB request failed: {exc}") from exc
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("TheGamesDB did not return JSON.") from exc
    if not isinstance(data, dict):
        raise MetadataError("TheGamesDB returned an unexpected response.")
    code = data.get("code")
    if code is not None and str(code).isdigit() and int(code) >= 400:
        raise MetadataError(f"TheGamesDB request failed: HTTP {code}")
    return data


def _thegamesdb_cache_path() -> Path:
    return Path(settings.DATA_DIR) / "thegamesdb_tables.json"


def _load_thegamesdb_tables() -> dict | None:
    path = _thegamesdb_cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - cached.get("saved_at", 0) > THEGAMESDB_CACHE_HOURS * 3600:
        return None
    tables = cached.get("tables")
    return tables if isinstance(tables, dict) else None


def _save_thegamesdb_tables(tables: dict) -> None:
    path = _thegamesdb_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"saved_at": time.time(), "tables": tables}),
            encoding="utf-8",
        )
    except OSError:
        logger.debug("Could not cache TheGamesDB tables")


def _thegamesdb_collection(payload: dict, key: str):
    data = payload.get("data") or {}
    if isinstance(data, dict) and data.get(key) is not None:
        return data.get(key)
    return payload.get(key) or {}


def _thegamesdb_items(value) -> dict[str, dict]:
    if isinstance(value, dict):
        values = value.values()
    elif isinstance(value, list):
        values = value
    else:
        values = []
    items = {}
    for item in values:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if item_id is None:
            continue
        items[str(item_id)] = item
    return items


def _thegamesdb_tables() -> dict:
    """Platform, genre, developer and publisher name tables."""
    global _thegamesdb_tables_cache
    if _thegamesdb_tables_cache is not None:
        return _thegamesdb_tables_cache
    cached = _load_thegamesdb_tables()
    if cached is not None:
        _thegamesdb_tables_cache = cached
        return cached
    tables = {
        "platforms": _thegamesdb_items(
            _thegamesdb_collection(
                _thegamesdb_request("v1/Platforms"), "platforms"
            )
        ),
        "genres": _thegamesdb_items(
            _thegamesdb_collection(
                _thegamesdb_request("v1/Genres"), "genres"
            )
        ),
        "developers": _thegamesdb_items(
            _thegamesdb_collection(
                _thegamesdb_request("v1/Developers"), "developers"
            )
        ),
        "publishers": _thegamesdb_items(
            _thegamesdb_collection(
                _thegamesdb_request("v1/Publishers"), "publishers"
            )
        ),
    }
    _thegamesdb_tables_cache = tables
    _save_thegamesdb_tables(tables)
    return tables


def thegamesdb_platform_id(platform) -> str | None:
    """Find the TheGamesDB platform id for a Preservarr Platform."""
    wanted = _platform_wanted_names(platform)
    platforms = _thegamesdb_tables().get("platforms") or {}
    for platform_id, item in platforms.items():
        if not isinstance(item, dict):
            continue
        names = {
            normalize_loose_title(item.get("name") or ""),
            normalize_loose_title(item.get("alias") or ""),
        }
        names.discard("")
        if wanted & names:
            return str(platform_id)
    return None


def _thegamesdb_game_names(payload: dict) -> list[str]:
    names = []
    title = _clean_text(payload.get("game_title"))
    if title:
        names.append(title)
    for item in payload.get("alternates") or []:
        text = _clean_text(item.get("name") if isinstance(item, dict) else item)
        if text:
            names.append(text)
    return names


def _pick_thegamesdb_game(results: list[dict], title: str) -> dict | None:
    normalized_title = normalize_loose_title(title)
    best = None
    best_score = 0.0
    for result in results:
        if not isinstance(result, dict):
            continue
        names = _thegamesdb_game_names(result) or [title]
        score = max(
            SequenceMatcher(None, normalized_title, normalize_loose_title(name)).ratio()
            for name in names
        )
        if score > best_score:
            best = result
            best_score = score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best
    return None


def _thegamesdb_search_games(title: str, platform_id: str) -> list[dict]:
    clean_title = TAG_RE.sub(" ", title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    data = _thegamesdb_request(
        "v1.1/Games/ByGameName",
        {
            "name": clean_title,
            "fields": (
                "overview,genres,publishers,platform,alternates"
            ),
            "filter[platform]": platform_id,
        },
    )
    games = _thegamesdb_collection(data, "games")
    if isinstance(games, dict):
        games = list(games.values())
    return [game for game in games or [] if isinstance(game, dict)]


def _thegamesdb_names(table: dict, ids) -> list[str]:
    names = []
    for item_id in ids or []:
        item = table.get(str(item_id))
        if isinstance(item, dict):
            name = _clean_text(item.get("name"))
        else:
            name = _clean_text(item)
        if name and name not in names:
            names.append(name)
    return names


def _thegamesdb_year(payload: dict) -> int | None:
    text = str(payload.get("release_date") or "")
    match = re.search(r"(19|20)\d{2}", text)
    return int(match.group(0)) if match else None


def extract_thegamesdb_metadata(payload: dict, tables: dict) -> dict:
    """Build a Preservarr metadata dict from a TheGamesDB game."""
    return {
        "description": _clean_text(payload.get("overview"))[:2000],
        "developer": ", ".join(
            _thegamesdb_names(
                tables.get("developers") or {}, payload.get("developers")
            )
        )[:150],
        "publisher": ", ".join(
            _thegamesdb_names(
                tables.get("publishers") or {}, payload.get("publishers")
            )
        )[:150],
        "genre": ", ".join(
            _thegamesdb_names(
                tables.get("genres") or {}, payload.get("genres")
            )
        )[:100],
        "release_year": _thegamesdb_year(payload),
    }


def _thegamesdb_game_by_id(game_id: int) -> dict | None:
    data = _thegamesdb_request(
        "v1/Games/ByGameID", {"id": str(int(game_id))}
    )
    games = _thegamesdb_collection(data, "games")
    if isinstance(games, dict):
        games = list(games.values())
    return games[0] if games and isinstance(games[0], dict) else None


def update_game_metadata_thegamesdb(
    game: Game, platform_id: str, language: str = "en"
) -> bool:
    payload = (
        _thegamesdb_game_by_id(game.thegamesdb_id)
        if game.thegamesdb_id
        else None
    )
    if payload is None:
        results = _thegamesdb_search_games(game.title, platform_id)
        payload = _pick_thegamesdb_game(results, game.title)
    if payload is None:
        return False
    return _apply_metadata(
        game,
        extract_thegamesdb_metadata(payload, _thegamesdb_tables()),
    )


def _mobygames_request(path: str, params: dict | None = None) -> dict:
    """GET a MobyGames endpoint, respecting its one-request-per-second limit."""
    global _mobygames_last_request
    api_key = mobygames_settings()
    if not api_key:
        raise MetadataError("The MobyGames API key is not configured.")

    wait = MOBYGAMES_REQUEST_INTERVAL - (
        time.monotonic() - _mobygames_last_request
    )
    if wait > 0:
        time.sleep(wait)
    _mobygames_last_request = time.monotonic()

    query = urlencode({"api_key": api_key, **(params or {})}, doseq=True)
    request = Request(
        f"{MOBYGAMES_API_ROOT}{path.lstrip('/')}?{query}",
        headers={
            "Accept": "application/json",
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        },
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = read_limited(response)
    except HTTPError as exc:
        raise MetadataError(
            f"MobyGames request failed: HTTP {exc.code}"
        ) from exc
    except (URLError, TimeoutError) as exc:
        raise MetadataError(f"MobyGames request failed: {exc}") from exc
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise MetadataError("MobyGames did not return JSON.") from exc
    if not isinstance(data, dict):
        raise MetadataError("MobyGames returned an unexpected response.")
    code = data.get("code")
    if code is not None and str(code).isdigit() and int(code) >= 400:
        raise MetadataError(
            str(data.get("message") or data.get("error") or f"HTTP {code}")
        )
    return data


def _mobygames_platforms_cache_path() -> Path:
    return Path(settings.DATA_DIR) / "mobygames_platforms.json"


def _load_mobygames_platforms() -> list[dict] | None:
    path = _mobygames_platforms_cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - cached.get("saved_at", 0) > MOBYGAMES_CACHE_HOURS * 3600:
        return None
    platforms = cached.get("platforms")
    return platforms if isinstance(platforms, list) else None


def _save_mobygames_platforms(platforms: list[dict]) -> None:
    path = _mobygames_platforms_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"saved_at": time.time(), "platforms": platforms}),
            encoding="utf-8",
        )
    except OSError:
        logger.debug("Could not cache the MobyGames platforms list")


def _mobygames_platforms() -> list[dict]:
    global _mobygames_platforms_cache
    if _mobygames_platforms_cache is not None:
        return _mobygames_platforms_cache
    cached = _load_mobygames_platforms()
    if cached is not None:
        _mobygames_platforms_cache = cached
        return cached
    data = _mobygames_request("platforms")
    platforms = [
        item
        for item in data.get("platforms") or []
        if isinstance(item, dict)
    ]
    _mobygames_platforms_cache = platforms
    if platforms:
        _save_mobygames_platforms(platforms)
    return platforms


def mobygames_platform_id(platform) -> str | None:
    """Find the MobyGames platform id for a Preservarr Platform."""
    wanted = _platform_wanted_names(platform)
    platforms = _mobygames_platforms()
    for item in platforms:
        name = normalize_loose_title(item.get("platform_name") or "")
        if name and name in wanted:
            return str(item.get("platform_id") or "")
    for item in platforms:
        name = normalize_loose_title(item.get("platform_name") or "")
        if not name:
            continue
        if any(
            len(candidate) >= 3
            and (name in candidate or candidate in name)
            for candidate in wanted
        ):
            return str(item.get("platform_id") or "")
    return None


def _mobygames_game_names(payload: dict) -> list[str]:
    names = []
    title = _clean_text(payload.get("title"))
    if title:
        names.append(title)
    for item in payload.get("alternate_titles") or []:
        text = _clean_text(item.get("title") if isinstance(item, dict) else item)
        if text:
            names.append(text)
    return names


def _pick_mobygames_game(results: list[dict], title: str) -> dict | None:
    normalized_title = normalize_loose_title(title)
    best = None
    best_score = 0.0
    for result in results:
        if not isinstance(result, dict):
            continue
        names = _mobygames_game_names(result) or [title]
        score = max(
            SequenceMatcher(None, normalized_title, normalize_loose_title(name)).ratio()
            for name in names
        )
        if score > best_score:
            best = result
            best_score = score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best
    return None


def _mobygames_search_games(title: str, platform_id: str) -> list[dict]:
    clean_title = TAG_RE.sub(" ", title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()
    data = _mobygames_request(
        "games",
        {
            "title": clean_title,
            "platform": platform_id,
            "format": "normal",
            "limit": 100,
        },
    )
    return [
        game for game in data.get("games") or [] if isinstance(game, dict)
    ]


def _mobygames_year(payload: dict, platform_id: str) -> int | None:
    platforms = [
        item for item in payload.get("platforms") or [] if isinstance(item, dict)
    ]
    preferred = [
        item
        for item in platforms
        if str(item.get("platform_id") or "") == str(platform_id)
    ]
    for item in preferred or platforms:
        match = re.search(
            r"(19|20)\d{2}", str(item.get("first_release_date") or "")
        )
        if match:
            return int(match.group(0))
    return None


def extract_mobygames_metadata(
    payload: dict, platform_id: str = ""
) -> dict:
    """Build a Preservarr metadata dict from a MobyGames game.

    The game endpoint does not expose companies, so developer and publisher
    are left untouched rather than overwritten with empty values.
    """
    genres = payload.get("genres") or []
    genre = ", ".join(
        text
        for text in (
            _clean_text(item.get("genre_name") if isinstance(item, dict) else item)
            for item in genres
        )
        if text
    )
    return {
        "description": _clean_text(payload.get("description"))[:2000],
        "genre": genre[:100],
        "release_year": _mobygames_year(payload, platform_id),
    }


def _mobygames_game_by_id(game_id: int) -> dict | None:
    data = _mobygames_request("games", {"id": str(int(game_id))})
    games = data.get("games") or []
    return games[0] if games and isinstance(games[0], dict) else None


def update_game_metadata_mobygames(
    game: Game, platform_id: str, language: str = "en"
) -> bool:
    payload = (
        _mobygames_game_by_id(game.mobygames_id)
        if game.mobygames_id
        else None
    )
    if payload is None:
        results = _mobygames_search_games(game.title, platform_id)
        payload = _pick_mobygames_game(results, game.title)
    if payload is None:
        return False
    return _apply_metadata(
        game, extract_mobygames_metadata(payload, platform_id)
    )


def _systems_cache_path() -> Path:
    return Path(settings.DATA_DIR) / "screenscraper_systems.json"


def _load_systems_cache() -> list[dict] | None:
    path = _systems_cache_path()
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if time.time() - cached.get("saved_at", 0) > SYSTEMS_CACHE_HOURS * 3600:
        return None
    systems = cached.get("systems")
    return systems if isinstance(systems, list) else None


def _save_systems_cache(systems: list[dict]) -> None:
    path = _systems_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"saved_at": time.time(), "systems": systems}),
            encoding="utf-8",
        )
    except OSError:
        logger.debug("Could not cache the ScreenScraper systems list")


def _system_names(system: dict) -> list[str]:
    names = []
    for item in system.get("noms") or []:
        text = _clean_text(item)
        if text:
            names.append(text)
    for key in ("nom", "name"):
        text = _clean_text(system.get(key))
        if text:
            names.append(text)
    return names


def _systems_list() -> list[dict]:
    systems = _load_systems_cache()
    if systems is not None:
        return systems
    response = _request_json("systemesListe.php", {})
    systems = response.get("systemes") or []
    if isinstance(systems, dict):
        systems = list(systems.values())
    if systems:
        _save_systems_cache(systems)
    return systems


def screen_scraper_system_id(platform) -> str | None:
    """Find the ScreenScraper system id for a Platform."""
    candidates = SYSTEM_ALIASES.get(platform.slug, [])
    wanted = {normalize_loose_title(name) for name in candidates}
    wanted.add(normalize_loose_title(platform.name))

    for system in _systems_list():
        names = {normalize_loose_title(name) for name in _system_names(system)}
        if wanted & names:
            return str(system.get("id") or system.get("systemeid") or "")

    # Fall back to substring matching for catalogue names with extra words.
    for system in _systems_list():
        for name in _system_names(system):
            normalized = normalize_loose_title(name)
            if normalized and normalized in wanted:
                return str(system.get("id") or system.get("systemeid") or "")
    return None


def _localized_values(entries, language: str, key: str = "text") -> list[tuple[str, str]]:
    values = []
    if isinstance(entries, dict):
        entries = [entries]
    for item in entries or []:
        if not isinstance(item, dict):
            continue
        lang = str(item.get("langue") or item.get("lang") or "").lower()
        value = _clean_text(item.get(key))
        if value:
            values.append((lang, value))
    return values


def _pick_localized(values: list[tuple[str, str]], language: str) -> str:
    by_language = {lang: value for lang, value in values}
    return (
        by_language.get(language)
        or by_language.get("en")
        or (values[0][1] if values else "")
    )


def _game_names(payload: dict) -> list[str]:
    names = []
    for item in payload.get("noms") or []:
        text = _clean_text(item)
        if text:
            names.append(text)
    for key in ("nom", "name"):
        text = _clean_text(payload.get(key))
        if text:
            names.append(text)
    return names


def _pick_game(results: list[dict], title: str) -> dict | None:
    normalized_title = normalize_loose_title(title)
    best = None
    best_score = 0.0
    for result in results:
        if not isinstance(result, dict):
            continue
        game = result.get("jeu") if isinstance(result.get("jeu"), dict) else result
        names = _game_names(game) or [title]
        score = max(
            SequenceMatcher(None, normalized_title, normalize_loose_title(name)).ratio()
            for name in names
        )
        if score > best_score:
            best = game
            best_score = score
    if best is not None and best_score >= MATCH_THRESHOLD:
        return best
    return None


def _release_year(payload: dict, game: Game) -> int | None:
    dates = payload.get("dates") or []
    if isinstance(dates, dict):
        dates = [dates]
    by_region = {}
    for item in dates:
        if not isinstance(item, dict):
            continue
        region = str(item.get("region") or "").lower()
        text = _clean_text(item)
        if text:
            by_region[region] = text
    preferred = DATE_REGIONS.get(game.region, "wor")
    value = by_region.get(preferred) or by_region.get("wor")
    if not value and by_region:
        value = next(iter(by_region.values()))
    match = re.search(r"(19|20)\d{2}", value or "")
    return int(match.group(0)) if match else None


def _genre(payload: dict, language: str) -> str:
    genres = payload.get("genres") or []
    if isinstance(genres, dict):
        genres = [genres]
    for genre in genres:
        if not isinstance(genre, dict):
            continue
        values = _localized_values(genre.get("noms"), language)
        if not values:
            values = _localized_values(genre, language)
        if values:
            return _pick_localized(values, language)
    return ""


def extract_metadata(game: Game, payload: dict, language: str) -> dict:
    """Build a metadata dict from a ScreenScraper game payload."""
    synopsis = _localized_values(payload.get("synopsis"), language)
    description = _pick_localized(synopsis, language)
    return {
        "description": description,
        "developer": _clean_text(payload.get("developpeur")),
        "publisher": _clean_text(payload.get("editeur")),
        "genre": _genre(payload, language),
        "release_year": _release_year(payload, game),
    }


def _fetch_payload(game: Game, system_id: str) -> dict | None:
    title = TAG_RE.sub(" ", game.title)
    title = re.sub(r"\s+", " ", title).strip()
    response = _request_json(
        "jeuRecherche.php",
        {"recherche": title, "plateforme": system_id},
    )
    results = response.get("jeux") or []
    if isinstance(results, dict):
        results = [results]
    return _pick_game(results, game.title)


def _apply_metadata(game: Game, metadata: dict) -> bool:
    changed = []
    for field in ("description", "developer", "publisher", "genre"):
        value = metadata.get(field) or ""
        if value and getattr(game, field) != value:
            setattr(game, field, value)
            changed.append(field)
    year = metadata.get("release_year")
    if year and game.release_year != year:
        game.release_year = year
        changed.append("release_year")

    if changed:
        game.updated_at = timezone.now()
        game.save(update_fields=changed + ["updated_at"])
        return True
    return False


def _fetch_screenscraper_game(game_id: int) -> dict | None:
    response = _request_json(
        "jeuInfos.php", {"gameid": str(int(game_id))}
    )
    game = response.get("jeu") if isinstance(response, dict) else None
    if isinstance(game, dict):
        return game
    return response if isinstance(response, dict) else None


def update_game_metadata(game: Game, system_id: str, language: str) -> bool:
    """Refresh one game from ScreenScraper."""
    payload = (
        _fetch_screenscraper_game(game.screenscraper_id)
        if game.screenscraper_id
        else None
    )
    if payload is None:
        payload = _fetch_payload(game, system_id)
    if payload is None:
        return False
    return _apply_metadata(game, extract_metadata(game, payload, language))


def _demo_metadata(game: Game, language: str) -> dict:
    template, genre = DEMO_TEXT.get(language, DEMO_TEXT["en"])
    return {
        "description": template.format(
            title=game.title, platform=game.platform.name
        ),
        "developer": "Demo Studio",
        "publisher": "Demo Publisher",
        "genre": genre,
        "release_year": 1985 + (game.pk % 25),
    }


def update_game_metadata_demo(game: Game, language: str) -> bool:
    """Update one game with deterministic local metadata (no network)."""
    return _apply_metadata(game, _demo_metadata(game, language))


def test_metadata_provider() -> str:
    """Check the configured metadata provider and return a summary."""
    provider = metadata_provider()
    if provider == "demo":
        return "Demo metadata provider is always available."
    if provider == "romm":
        if not romm_configured():
            raise MetadataError(
                "Set the RomM URL and API key before testing the connection."
            )
        platforms = _romm_request("platforms")
        if isinstance(platforms, dict):
            platforms = (
                platforms.get("items") or platforms.get("platforms") or []
            )
        return (
            f"Connected to RomM ({len(platforms or [])} platforms)."
        )
    if provider == "igdb":
        if not igdb_configured():
            raise MetadataError(
                "Set the IGDB client ID and client secret before testing "
                "the connection."
            )
        _igdb_token_request()
        platforms = _igdb_platforms()
        return f"Connected to IGDB ({len(platforms)} platforms)."
    if provider == "thegamesdb":
        if not thegamesdb_configured():
            raise MetadataError(
                "Set the TheGamesDB API key before testing the connection."
            )
        tables = _thegamesdb_tables()
        return (
            "Connected to TheGamesDB "
            f"({len(tables.get('platforms') or {})} platforms)."
        )
    if provider == "mobygames":
        if not mobygames_configured():
            raise MetadataError(
                "Set the MobyGames API key before testing the connection."
            )
        platforms = _mobygames_platforms()
        return f"Connected to MobyGames ({len(platforms)} platforms)."
    if not screen_scraper_configured():
        raise MetadataError(
            "ScreenScraper credentials are not configured."
        )
    response = _request_json("systemesListe.php", {})
    systems = response.get("systemes") or []
    if isinstance(systems, dict):
        systems = list(systems.values())
    return (
        f"Connected to ScreenScraper ({len(systems)} systems)."
    )


def update_platform_metadata(
    platform, progress=None, skip_ids: set[int] | None = None, on_game=None
) -> dict:
    """Refresh metadata for every game on a platform.

    ``skip_ids`` and ``on_game`` allow an interrupted job to resume without
    processing the games that already finished.
    """
    from apps.core.models import AppSetting

    result = {"checked": 0, "updated": 0, "failed": 0, "error": None}
    provider = metadata_provider()
    if not metadata_provider_configured():
        result["error"] = "not_configured"
        return result

    games = [
        game
        for game in Game.objects.filter(platform=platform).order_by("pk")
        if not skip_ids or game.pk not in skip_ids
    ]
    result["checked"] = len(games)
    if progress is not None:
        progress.set_total(len(games))
    if not games:
        return result

    language = AppSetting.get_solo().metadata_language or "en"

    if provider == "romm":
        try:
            roms = _fetch_romm_roms(platform)
        except MetadataError as exc:
            result["error"] = str(exc)
            return result
        index = _romm_index(roms)
        for game in games:
            try:
                rom = _match_romm_rom(game, roms, index)
                if rom is not None and update_game_metadata_romm(
                    game, rom, language
                ):
                    result["updated"] += 1
            except Exception:
                logger.exception(
                    "Could not update RomM metadata for game %s", game.pk
                )
                result["failed"] += 1
            if on_game is not None:
                on_game(game.pk)
            if progress is not None:
                progress.advance()
        return result

    if provider == "igdb":
        try:
            platform_id = igdb_platform_id(platform)
        except MetadataError as exc:
            result["error"] = str(exc)
            return result
        if not platform_id:
            result["error"] = "unsupported"
            return result
        for game in games:
            try:
                if update_game_metadata_igdb(game, platform_id, language):
                    result["updated"] += 1
            except MetadataError:
                result["failed"] += 1
            except Exception:
                logger.exception(
                    "Could not update IGDB metadata for game %s", game.pk
                )
                result["failed"] += 1
            if on_game is not None:
                on_game(game.pk)
            if progress is not None:
                progress.advance()
        return result

    if provider == "thegamesdb":
        try:
            platform_id = thegamesdb_platform_id(platform)
        except MetadataError as exc:
            result["error"] = str(exc)
            return result
        if not platform_id:
            result["error"] = "unsupported"
            return result
        for game in games:
            try:
                if update_game_metadata_thegamesdb(
                    game, platform_id, language
                ):
                    result["updated"] += 1
            except MetadataError:
                result["failed"] += 1
            except Exception:
                logger.exception(
                    "Could not update TheGamesDB metadata for game %s",
                    game.pk,
                )
                result["failed"] += 1
            if on_game is not None:
                on_game(game.pk)
            if progress is not None:
                progress.advance()
        return result

    if provider == "mobygames":
        try:
            platform_id = mobygames_platform_id(platform)
        except MetadataError as exc:
            result["error"] = str(exc)
            return result
        if not platform_id:
            result["error"] = "unsupported"
            return result
        for game in games:
            try:
                if update_game_metadata_mobygames(
                    game, platform_id, language
                ):
                    result["updated"] += 1
            except MetadataError:
                result["failed"] += 1
            except Exception:
                logger.exception(
                    "Could not update MobyGames metadata for game %s",
                    game.pk,
                )
                result["failed"] += 1
            if on_game is not None:
                on_game(game.pk)
            if progress is not None:
                progress.advance()
        return result

    system_id = None
    if provider != "demo":
        try:
            system_id = screen_scraper_system_id(platform)
        except MetadataError as exc:
            result["error"] = str(exc)
            return result
        if not system_id:
            result["error"] = "unsupported"
            return result

    for game in games:
        try:
            if provider == "demo":
                changed = update_game_metadata_demo(game, language)
            else:
                changed = update_game_metadata(game, system_id, language)
            if changed:
                result["updated"] += 1
        except MetadataError:
            result["failed"] += 1
        except Exception:
            logger.exception("Could not update metadata for game %s", game.pk)
            result["failed"] += 1
        if on_game is not None:
            on_game(game.pk)
        if progress is not None:
            progress.advance()
    return result
