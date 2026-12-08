"""Common cover-art lookup used by web views, imports and the scanner.

Covers come from the Libretro thumbnails collection, which mirrors the same
No-Intro naming that RomM uses.  The module keeps a small in-process cache of
the file lists so filling a whole platform only downloads the index once.

Network failures are never fatal: callers get ``None``/``False`` and the game
simply keeps its initials placeholder.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone

from apps.games.models import Game

GITHUB_ROOT_URL = "https://api.github.com/repos/libretro-thumbnails/{repo}/contents/"
GITHUB_TREE_URL = (
    "https://api.github.com/repos/libretro-thumbnails/{repo}/git/trees/{sha}"
)
RAW_BOXART_URL = (
    "https://raw.githubusercontent.com/libretro-thumbnails/"
    "{repo}/master/Named_Boxarts/{name}"
)

# RomM platform slug -> Libretro thumbnails repository.
LIBRETRO_REPOS = {
    "nes": "Nintendo_-_Nintendo_Entertainment_System",
    "fds": "Nintendo_-_Family_Computer_Disk_System",
    "snes": "Nintendo_-_Super_Nintendo_Entertainment_System",
    "n64": "Nintendo_-_Nintendo_64",
    "ngc": "Nintendo_-_GameCube",
    "wii": "Nintendo_-_Wii",
    "wiiu": "Nintendo_-_Wii_U",
    "gb": "Nintendo_-_Game_Boy",
    "gbc": "Nintendo_-_Game_Boy_Color",
    "gba": "Nintendo_-_Game_Boy_Advance",
    "nds": "Nintendo_-_Nintendo_DS",
    "3ds": "Nintendo_-_Nintendo_3DS",
    "virtualboy": "Nintendo_-_Virtual_Boy",
    "genesis": "Sega_-_Mega_Drive_-_Genesis",
    "sega32": "Sega_-_32X",
    "segacd": "Sega_-_Mega-CD_-_Sega_CD",
    "saturn": "Sega_-_Saturn",
    "dc": "Sega_-_Dreamcast",
    "gamegear": "Sega_-_Game_Gear",
    "sms": "Sega_-_Master_System_-_Mark_III",
    "sg1000": "Sega_-_SG-1000",
    "psx": "Sony_-_PlayStation",
    "ps2": "Sony_-_PlayStation_2",
    "ps3": "Sony_-_PlayStation_3",
    "ps4": "Sony_-_PlayStation_4",
    "psp": "Sony_-_PlayStation_Portable",
    "psvita": "Sony_-_PlayStation_Vita",
    "xbox": "Microsoft_-_Xbox",
    "xbox360": "Microsoft_-_Xbox_360",
    "atari2600": "Atari_-_2600",
    "atari5200": "Atari_-_5200",
    "atari7800": "Atari_-_7800",
    "jaguar": "Atari_-_Jaguar",
    "lynx": "Atari_-_Lynx",
    "atari-st": "Atari_-_ST",
    "atari8bit": "Atari_-_8-bit",
    "amiga": "Commodore_-_Amiga",
    "c64": "Commodore_-_64",
    "vic-20": "Commodore_-_VIC-20",
    "acpc": "Amstrad_-_CPC",
    "zxs": "Sinclair_-_ZX_Spectrum",
    "msx": "Microsoft_-_MSX",
    "tg16": "NEC_-_PC_Engine_-_TurboGrafx_16",
    "turbografx-cd": "NEC_-_PC_Engine_CD_-_TurboGrafx-CD",
    "neogeoaes": "SNK_-_Neo_Geo",
    "arcade": "MAME",
    "dos": "DOS",
    "3do": "The_3DO_Company_-_3DO",
    "philips-cd-i": "Philips_-_CD-i",
    "intellivision": "Mattel_-_Intellivision",
    "colecovision": "Coleco_-_ColecoVision",
    "wonderswan": "Bandai_-_WonderSwan",
    "wonderswan-color": "Bandai_-_WonderSwan_Color",
    "neo-geo-pocket": "SNK_-_Neo_Geo_Pocket",
    "neo-geo-pocket-color": "SNK_-_Neo_Geo_Pocket_Color",
}

INDEX_TTL_SECONDS = 60 * 60
_index_cache: dict[str, tuple[float, tuple[str, ...]]] = {}
_TAG_RE = re.compile(r"[\(\[].*?[\)\]]")


def normalize_cover_title(value: str) -> str:
    """Normalise a title for matching against No-Intro filenames."""
    value = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode()
        .casefold()
    )
    value = _TAG_RE.sub(" ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def _region_bonus(filename: str, region: str) -> int:
    lowered = filename.casefold()
    region = region.casefold()
    if region and region in lowered:
        return 8
    if "world" in lowered:
        return 4
    if "usa" in lowered:
        return 3
    if "europe" in lowered:
        return 2
    return 0


SUSPICIOUS_RE = re.compile(
    r"(demo|beta|proto|prototype|sample|kiosk|promo|unl|unlicensed|"
    r"hack|translation|alternate|aftermarket|bootleg|\[tr\b|\[h\b)",
    re.IGNORECASE,
)
STOPWORDS = {"the", "a", "an", "of", "and"}


def _token_set(value: str) -> set[str]:
    return {token for token in value.split() if token not in STOPWORDS}


def _rank_candidates(title: str, region: str, filenames, limit: int = 4):
    """Return the best boxart filenames for a title/region pair."""
    title_norm = normalize_cover_title(title)
    if not title_norm:
        return []
    title_tokens = _token_set(title_norm)

    ranked: list[tuple[float, str]] = []
    for filename in filenames:
        stem = filename.rsplit(".", 1)[0]
        candidate = normalize_cover_title(stem)
        if not candidate:
            continue
        if candidate == title_norm:
            score = 100.0
        elif candidate.startswith(f"{title_norm} "):
            score = 80.0
        elif title_norm in candidate:
            score = 60.0
        elif title_tokens and title_tokens <= _token_set(candidate):
            extra = _token_set(candidate) - title_tokens
            if len(extra) > 4:
                continue
            score = 50.0
        else:
            continue
        score += _region_bonus(stem, region)
        # Prefer retail releases over demos, hacks, translations, etc.
        if SUSPICIOUS_RE.search(stem):
            score -= 25.0
        if re.search(r"\(rev\s*\d+\)", stem, re.IGNORECASE):
            score -= 2.0
        # Prefer the simplest release when several variants match.
        score -= max(len(candidate) - len(title_norm), 0) * 0.05
        score -= stem.count("(") * 1.5
        score -= len(stem) * 0.01
        ranked.append((score, filename))

    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [filename for _, filename in ranked[:limit]]


def _match_filename(title: str, region: str, filenames) -> str | None:
    candidates = _rank_candidates(title, region, filenames, limit=1)
    return candidates[0] if candidates else None


def _request_json(url: str):
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        },
    )
    with urlopen(request, timeout=settings.PRESERVARR_COVER_TIMEOUT) as response:
        return json.load(response)


def _fetch_index(repo: str) -> tuple[str, ...]:
    """List boxarts by fetching only the ``Named_Boxarts`` tree.

    Using the repository root to find the directory SHA avoids the huge
    recursive tree that GitHub rejects for platforms like PlayStation or DS.
    """
    root = _request_json(GITHUB_ROOT_URL.format(repo=repo))
    directory = next(
        (
            item
            for item in root
            if item.get("name") == "Named_Boxarts" and item.get("type") == "dir"
        ),
        None,
    )
    if not directory:
        return ()

    payload = _request_json(
        GITHUB_TREE_URL.format(repo=repo, sha=directory["sha"])
    )
    names = []
    for item in payload.get("tree", []):
        path = item.get("path", "")
        if (
            item.get("type") == "blob"
            and item.get("mode") != "120000"  # skip git symlink pointers
            and path.lower().endswith((".png", ".jpg", ".jpeg"))
        ):
            names.append(path)
    return tuple(names)


def _cached_index(repo: str) -> tuple[str, ...]:
    now = time.monotonic()
    cached = _index_cache.get(repo)
    if cached and now - cached[0] < INDEX_TTL_SECONDS:
        return cached[1]
    names = _fetch_index(repo)
    _index_cache[repo] = (now, names)
    return names


def _cover_url(repo: str, filename: str) -> str:
    return RAW_BOXART_URL.format(repo=repo, name=quote(filename))


def probe_cover_url(url: str) -> bool | None:
    """Check whether a cover URL serves a real image.

    Returns ``True`` for a valid image, ``False`` for a broken/symlink pointer
    and ``None`` when the network cannot be reached (unknown, keep the URL).
    """
    if not url:
        return False
    request = Request(
        url,
        method="HEAD",
        headers={"User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}"},
    )
    try:
        with urlopen(request, timeout=settings.PRESERVARR_COVER_TIMEOUT) as response:
            content_type = response.headers.get_content_type()
            length = response.headers.get("Content-Length")
            if content_type.startswith("image/"):
                return True if not length or int(length) > 1024 else False
            if content_type in {"text/plain", "text/html"}:
                return False
            return None
    except HTTPError as exc:
        if exc.code in {404, 410}:
            return False
        return None
    except Exception:
        return None


def _valid_cover_url(repo: str, filename: str) -> str | None:
    url = _cover_url(repo, filename)
    status = probe_cover_url(url) if settings.PRESERVARR_VALIDATE_COVERS else True
    return url if status is not False else None


def resolve_cover_url(game: Game, index=None, validate: bool = False) -> str | None:
    """Return the cover URL for a game without touching the database."""
    repo = LIBRETRO_REPOS.get(game.platform.slug)
    if not repo:
        return None
    filenames = index if index is not None else _cached_index(repo)
    candidates = _rank_candidates(
        game.title, game.get_region_display(), filenames
    )
    if not candidates:
        return None
    if not validate:
        return _cover_url(repo, candidates[0])
    for filename in candidates:
        url = _valid_cover_url(repo, filename)
        if url:
            return url
    return None


def fetch_cover_for_game(game: Game, force: bool = False) -> bool:
    """Fill ``game.cover_url`` when missing. Safe to call anywhere."""
    if not settings.PRESERVARR_FETCH_COVERS:
        return False
    original = game.cover_url
    if original and not force:
        return False

    cleared = False
    if force and original and settings.PRESERVARR_VALIDATE_COVERS:
        if probe_cover_url(original) is False:
            game.cover_url = ""
            cleared = True

    try:
        url = resolve_cover_url(game, validate=settings.PRESERVARR_VALIDATE_COVERS)
    except Exception:
        url = None
    if not url:
        if cleared:
            game.save(update_fields=["cover_url", "updated_at"])
        return False
    game.cover_url = url
    game.save(update_fields=["cover_url", "updated_at"])
    return True


def update_platform_covers(
    platform,
    only_missing: bool = True,
    verify_existing: bool = True,
    game_ids=None,
) -> dict:
    """Fill missing covers and repair broken ones for a single platform.

    The Libretro index is downloaded only once. Existing URLs are probed in
    parallel; broken ones are cleared and matched again.
    """
    result = {
        "checked": 0,
        "updated": 0,
        "repaired": 0,
        "broken": 0,
        "error": None,
    }
    if not settings.PRESERVARR_FETCH_COVERS:
        result["error"] = "disabled"
        return result

    repo = LIBRETRO_REPOS.get(platform.slug)
    if not repo:
        result["error"] = "unsupported"
        return result

    queryset = Game.objects.filter(platform=platform)
    if game_ids is not None:
        queryset = queryset.filter(pk__in=game_ids)
        only_missing = False
    games = list(queryset)
    if only_missing:
        games = [game for game in games if not game.cover_url]
        verify_existing = False
    result["checked"] = len(games)
    if not games:
        return result

    try:
        index = _cached_index(repo)
    except Exception as exc:
        result["error"] = str(exc)
        return result

    broken_games = []
    if verify_existing and settings.PRESERVARR_VALIDATE_COVERS:
        with ThreadPoolExecutor(max_workers=8) as executor:
            statuses = dict(
                zip(
                    [game.pk for game in games if game.cover_url],
                    executor.map(
                        probe_cover_url,
                        [game.cover_url for game in games if game.cover_url],
                    ),
                )
            )
        for game in games:
            if game.cover_url and statuses.get(game.pk) is False:
                game.cover_url = ""
                broken_games.append(game)

    targets = [game for game in games if not game.cover_url]

    def choose_cover(game):
        candidates = _rank_candidates(
            game.title, game.get_region_display(), index
        )
        for filename in candidates:
            url = _valid_cover_url(repo, filename)
            if url:
                return game, url
        return game, None

    with ThreadPoolExecutor(max_workers=8) as executor:
        selected = list(executor.map(choose_cover, targets))

    changed = []
    now = timezone.now()
    broken_ids = {game.pk for game in broken_games}
    for game, url in selected:
        if url:
            game.cover_url = url
            game.updated_at = now
            changed.append(game)
            if game.pk in broken_ids:
                result["repaired"] += 1
        elif game.pk in broken_ids:
            game.updated_at = now
            changed.append(game)
            result["broken"] += 1

    if changed:
        Game.objects.bulk_update(changed, ["cover_url", "updated_at"])
    result["updated"] = sum(1 for _, url in selected if url)
    return result
