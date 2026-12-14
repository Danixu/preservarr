"""Cover-art lookup and local storage.

Covers come from the Libretro thumbnails collection, which mirrors the same
No-Intro naming that RomM uses.  Preservarr downloads each image into
``MEDIA_ROOT/covers`` and never renders the remote URL: the database stores a
relative path and the UI links to the local media file.

The module keeps a small in-process cache of the file lists so filling a whole
platform only downloads the index once.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request

from django.conf import settings
from django.db import OperationalError
from django.utils import timezone
from PIL import Image

from apps.core.outbound import open_url as urlopen
from apps.core.outbound import read_limited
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
COVERS_SUBDIR = "covers"
MIN_COVER_BYTES = 1024
_index_cache: dict[str, tuple[float, tuple[str, ...]]] = {}
_TAG_RE = re.compile(r"[\(\[].*?[\)\]]")

COVER_QUALITY = 82
MAX_COVER_WORKERS = 8

logger = logging.getLogger(__name__)
IMAGE_SIGNATURES = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
)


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
        payload = read_limited(response)
    return json.loads(payload.decode("utf-8", "replace"))


def _fetch_index(repo: str) -> tuple[str, ...]:
    """List boxarts by fetching only the ``Named_Boxarts`` tree."""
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
            and path.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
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


def _platform_folder(platform_slug: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", (platform_slug or "platform").lower())
    return slug.strip("-") or "platform"


def _relative_cover_path(
    platform_slug: str, game_pk: int, filename: str
) -> str:
    digest = hashlib.sha1(
        f"{platform_slug}:{filename}".encode("utf-8")
    ).hexdigest()[:12]
    folder = _platform_folder(platform_slug)
    return f"{COVERS_SUBDIR}/{folder}/{game_pk}-{digest}.webp"


def _media_path(relative: str) -> Path:
    root = Path(settings.MEDIA_ROOT).resolve()
    path = (root / relative).resolve()
    if path != root and root not in path.parents:
        raise ValueError("Cover path escapes the media directory.")
    return path


def local_cover_is_valid(relative: str) -> bool:
    """Return whether a stored cover exists and is a usable image."""
    if not relative:
        return False
    try:
        path = _media_path(relative)
        return path.is_file() and path.stat().st_size >= MIN_COVER_BYTES
    except (OSError, ValueError):
        return False


def delete_cover_file(relative: str) -> None:
    if not relative:
        return
    try:
        _media_path(relative).unlink()
    except (OSError, ValueError):
        pass


def _save_game_fields(game: Game, fields: list[str]) -> bool:
    """Save one game right away, retrying briefly if SQLite is busy.

    Persisting each cover as soon as it is written means an interrupted run
    keeps everything it had already downloaded.
    """
    for attempt in range(4):
        try:
            game.save(update_fields=fields)
            return True
        except OperationalError:
            time.sleep(0.2 * (attempt + 1))
    logger.warning("Could not save cover for game %s", game.pk)
    return False


def _looks_like_image(data: bytes) -> bool:
    return data.startswith(IMAGE_SIGNATURES) or (
        data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    )


def _download_bytes(url: str) -> tuple[bytes, str]:
    """Download a cover and reject HTML errors or Git LFS pointers."""
    request = Request(
        url,
        headers={"User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}"},
    )
    max_bytes = int(
        getattr(settings, "PRESERVARR_MAX_COVER_BYTES", 10 * 1024 * 1024)
    )
    with urlopen(request, timeout=settings.PRESERVARR_COVER_TIMEOUT) as response:
        content_type = response.headers.get_content_type()
        data = read_limited(response, max_bytes)
    if len(data) < MIN_COVER_BYTES:
        raise ValueError("Cover image is empty or too small.")
    if not _looks_like_image(data):
        raise ValueError("Cover source did not return a supported image.")
    if (
        content_type
        and not content_type.startswith("image/")
        and content_type not in {"application/octet-stream", "binary/octet-stream"}
        and settings.PRESERVARR_VALIDATE_COVERS
    ):
        raise ValueError("Cover source did not return an image.")
    return data, content_type


def _to_webp(data: bytes) -> bytes:
    """Convert any supported image to a compact WebP file."""
    max_pixels = int(
        getattr(settings, "PRESERVARR_MAX_COVER_PIXELS", 25_000_000)
    )
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > max_pixels:
                raise ValueError(
                    "Cover image dimensions exceed the configured limit."
                )
            image.load()
            if getattr(image, "is_animated", False):
                image.seek(0)
            if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
                image = image.convert("RGBA")
            else:
                image = image.convert("RGB")
            output = io.BytesIO()
            image.save(output, format="WEBP", quality=COVER_QUALITY, method=6)
            return output.getvalue()
    except Exception as exc:
        raise ValueError("Could not convert cover to WebP.") from exc


def _write_cover(
    platform_slug: str,
    game_pk: int,
    filename: str,
    data: bytes,
) -> str:
    relative = _relative_cover_path(platform_slug, game_pk, filename)
    target = _media_path(relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.tmp")
    temporary.write_bytes(_to_webp(data))
    temporary.replace(target)
    return relative


def store_cover_from_url(
    platform_slug: str,
    game_pk: int,
    url: str,
    *,
    filename: str = "",
) -> str:
    """Download a remote cover into the media directory and return its path."""
    data, _content_type = _download_bytes(url)
    name = filename or Path(unquote(urlparse(url).path)).name
    return _write_cover(platform_slug, game_pk, name, data)


def fetch_cover_for_game(game: Game, force: bool = False) -> bool:
    """Download a local cover for one game, when missing or forced."""
    if not settings.PRESERVARR_FETCH_COVERS:
        return False

    platform_slug = game.platform.slug
    original = game.cover_path
    original_valid = local_cover_is_valid(original)
    if original and not force:
        if original_valid:
            return False
        delete_cover_file(original)
        game.cover_path = ""
    if force and original and not original_valid:
        delete_cover_file(original)
        game.cover_path = ""
        original = ""

    new_path = ""
    if game.cover_remote_url:
        try:
            new_path = store_cover_from_url(
                platform_slug, game.pk, game.cover_remote_url
            )
        except Exception:
            new_path = ""

    if not new_path:
        repo = LIBRETRO_REPOS.get(platform_slug)
        if repo:
            try:
                index = _cached_index(repo)
            except Exception:
                index = ()
            candidates = _rank_candidates(
                game.title, game.get_region_display(), index
            )
            for filename in candidates:
                try:
                    new_path = store_cover_from_url(
                        platform_slug,
                        game.pk,
                        _cover_url(repo, filename),
                        filename=filename,
                    )
                    break
                except Exception:
                    continue

    if new_path:
        game.cover_path = new_path
        game.cover_remote_url = ""
        game.updated_at = timezone.now()
        game.save(
            update_fields=[
                "cover_path",
                "cover_remote_url",
                "updated_at",
            ]
        )
        if original and original != new_path:
            delete_cover_file(original)
        return True

    # The old file was broken and no replacement was found.
    if original != game.cover_path:
        game.updated_at = timezone.now()
        game.save(update_fields=["cover_path", "updated_at"])
    return False



def convert_covers_to_webp(games, progress=None) -> dict:
    """Re-encode existing local covers as WebP and update their paths."""
    result = {"checked": 0, "converted": 0, "skipped": 0, "failed": 0}
    game_list = [game for game in games if game.cover_path]
    result["checked"] = len(game_list)
    if progress is not None:
        progress.set_total(len(game_list))
    if not game_list:
        return result

    def convert(game):
        old_relative = game.cover_path
        if PurePosixPath(old_relative).suffix.lower() == ".webp":
            return game, old_relative, True
        try:
            source = _media_path(old_relative)
            data = source.read_bytes()
            relative = str(PurePosixPath(old_relative).with_suffix(".webp"))
            target = _media_path(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f"{target.name}.tmp")
            temporary.write_bytes(_to_webp(data))
            temporary.replace(target)
        except Exception:
            return game, "", False
        return game, relative, False

    with ThreadPoolExecutor(max_workers=MAX_COVER_WORKERS) as executor:
        futures = {
            executor.submit(convert, game): game for game in game_list
        }
        for future in as_completed(futures):
            game, relative, skipped = future.result()
            if skipped:
                result["skipped"] += 1
                if progress is not None:
                    progress.advance()
                continue
            if not relative:
                result["failed"] += 1
                if progress is not None:
                    progress.advance()
                continue
            old_relative = game.cover_path
            game.cover_path = relative
            game.updated_at = timezone.now()
            if _save_game_fields(game, ["cover_path", "updated_at"]):
                if PurePosixPath(old_relative).suffix.lower() != ".webp":
                    delete_cover_file(old_relative)
                result["converted"] += 1
            else:
                delete_cover_file(relative)
                result["failed"] += 1
            if progress is not None:
                progress.advance()
    return result


def localize_external_covers(games, progress=None) -> dict:
    """Download games that still point at external cover URLs.

    Every cover is written to disk and saved to the database as soon as it
    arrives, so a failure halfway through never loses earlier work.
    """
    result = {"checked": 0, "updated": 0, "failed": 0}
    game_list = [game for game in games if game.cover_remote_url]
    result["checked"] = len(game_list)
    if progress is not None:
        progress.set_total(len(game_list))
    if not game_list:
        return result

    def choose(game):
        try:
            return store_cover_from_url(
                game.platform.slug, game.pk, game.cover_remote_url
            )
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=MAX_COVER_WORKERS) as executor:
        futures = {
            executor.submit(choose, game): game for game in game_list
        }
        for future in as_completed(futures):
            game = futures[future]
            relative = future.result()
            if relative:
                old_path = game.cover_path
                game.cover_path = relative
                game.cover_remote_url = ""
                game.updated_at = timezone.now()
                if _save_game_fields(
                    game, ["cover_path", "cover_remote_url", "updated_at"]
                ):
                    if old_path and old_path != relative:
                        delete_cover_file(old_path)
                    result["updated"] += 1
                else:
                    delete_cover_file(relative)
                    result["failed"] += 1
            else:
                result["failed"] += 1
            if progress is not None:
                progress.advance()
    return result


def update_platform_covers(
    platform,
    only_missing: bool = True,
    verify_existing: bool = True,
    progress=None,
    cancel_check=None,
    skip_ids: set[int] | None = None,
    on_game=None,
) -> dict:
    """Download local covers for every game on a platform.

    Existing local files are validated on disk. External URLs from older
    versions are downloaded and converted to local files. ``progress`` may
    implement ``set_total``/``advance`` to report live status. ``skip_ids``
    and ``on_game`` let a resumed job continue where it stopped.
    """
    result = {
        "checked": 0,
        "updated": 0,
        "repaired": 0,
        "broken": 0,
        "failed": 0,
        "error": None,
    }
    if not settings.PRESERVARR_FETCH_COVERS:
        result["error"] = "disabled"
        return result

    repo = LIBRETRO_REPOS.get(platform.slug)
    if not repo:
        result["error"] = "unsupported"
        return result

    games = [
        game
        for game in Game.objects.filter(platform=platform)
        if not skip_ids or game.pk not in skip_ids
    ]
    if only_missing:
        games = [game for game in games if not game.cover_path]
        verify_existing = False
    result["checked"] = len(games)
    if not games:
        if progress is not None:
            progress.set_total(0)
        return result

    broken_games: list[Game] = []
    valid_existing = 0
    if verify_existing:
        for game in games:
            if not game.cover_path:
                continue
            if local_cover_is_valid(game.cover_path):
                valid_existing += 1
                if on_game is not None:
                    on_game(game.pk)
            else:
                delete_cover_file(game.cover_path)
                game.cover_path = ""
                broken_games.append(game)

    targets = [game for game in games if not game.cover_path]
    total = valid_existing + len(targets)
    if progress is not None:
        progress.set_total(total)
        if valid_existing:
            progress.advance(valid_existing)

    try:
        index = _cached_index(repo)
    except Exception as exc:
        result["error"] = str(exc)
        return result

    def choose_cover(game):
        if cancel_check is not None and cancel_check():
            return game, ""
        platform_slug = platform.slug
        if game.cover_remote_url:
            try:
                return game, store_cover_from_url(
                    platform_slug, game.pk, game.cover_remote_url
                )
            except Exception:
                pass
        candidates = _rank_candidates(
            game.title, game.get_region_display(), index
        )
        for filename in candidates:
            try:
                return game, store_cover_from_url(
                    platform_slug,
                    game.pk,
                    _cover_url(repo, filename),
                    filename=filename,
                )
            except Exception:
                continue
        return game, ""

    broken_ids = {game.pk for game in broken_games}
    with ThreadPoolExecutor(max_workers=MAX_COVER_WORKERS) as executor:
        futures = {}
        for game in targets:
            if cancel_check is not None and cancel_check():
                result["error"] = "cancelled"
                break
            futures[executor.submit(choose_cover, game)] = game
        if result["error"] != "cancelled":
            for future in as_completed(futures):
                if cancel_check is not None and cancel_check():
                    result["error"] = "cancelled"
                    break
                game = futures[future]
                _game, relative = future.result()
                if relative:
                    old_path = game.cover_path
                    game.cover_path = relative
                    game.cover_remote_url = ""
                    game.updated_at = timezone.now()
                    if _save_game_fields(
                        game,
                        ["cover_path", "cover_remote_url", "updated_at"],
                    ):
                        if old_path and old_path != relative:
                            delete_cover_file(old_path)
                        result["updated"] += 1
                        if game.pk in broken_ids:
                            result["repaired"] += 1
                    else:
                        delete_cover_file(relative)
                        result["failed"] += 1
                elif game.pk in broken_ids:
                    game.cover_path = ""
                    game.updated_at = timezone.now()
                    if _save_game_fields(game, ["cover_path", "updated_at"]):
                        result["broken"] += 1
                    else:
                        result["failed"] += 1
                else:
                    result["failed"] += 1
                if on_game is not None:
                    on_game(game.pk)
                if progress is not None:
                    progress.advance()
    return result
