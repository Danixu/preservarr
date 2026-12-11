"""Library scanning helpers.

The scanner is intentionally conservative: it indexes files, verifies the ROM
payload CRC32 against the platform DAT and tries to match each file to a tracked
game by title.  Archives are inspected without extracting them to disk.
"""

import re
import shutil
import zlib
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.games.models import Game
from apps.games.titles import normalize_dat_title, normalize_variant_title
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.library.verification import DatVerifier

TAG_RE = re.compile(r"[\(\[].*?[\)\]]")


def library_base_path() -> Path:
    """Destination folder configured in Settings or the environment."""
    from apps.core.models import AppSetting

    value = settings.PRESERVARR_LIBRARY_PATH
    if not value:
        value = AppSetting.get_solo().library_path
    if not value:
        value = str(Path(settings.DATA_DIR) / "library")
    return Path(value).expanduser()


def platform_library_path(platform, base: Path | None = None) -> Path:
    """Full destination for a platform: <library path>/<RomM folder>."""
    return (base or library_base_path()) / platform.folder_name


def _ensure_directory(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        # The scanner will surface inaccessible destinations later.
        pass


def sync_platform_roots() -> int:
    """Create or move root folders for every managed platform.

    Root folders are an internal detail: the user only configures the
    destination folder in Settings and the per-platform subfolder in the
    platform editor.  Returns the number of folders created.
    """
    from apps.platforms.models import Platform

    base = library_base_path()
    created = 0

    for platform in Platform.objects.filter(managed=True).order_by("sort_order"):
        target = str(platform_library_path(platform, base))
        root = RootFolder.objects.filter(platform=platform).order_by("pk").first()
        if root is None:
            existing = RootFolder.objects.filter(path=target).first()
            if existing and existing.platform_id is None:
                existing.platform = platform
                existing.save(update_fields=["platform"])
            elif existing is None:
                RootFolder.objects.create(
                    path=target, platform=platform, accessible=True
                )
                created += 1
            _ensure_directory(Path(target))
            continue
        if root.path != target:
            conflict = RootFolder.objects.filter(path=target).exclude(pk=root.pk)
            if not conflict.exists():
                root.path = target
                root.save(update_fields=["path"])
        _ensure_directory(Path(target))
    return created


def ensure_platform_root(platform) -> RootFolder:
    """Make sure an enabled platform has its destination root folder."""
    target = str(platform_library_path(platform))
    root = RootFolder.objects.filter(platform=platform).order_by("pk").first()
    if root is None:
        root, _ = RootFolder.objects.get_or_create(
            path=target, defaults={"platform": platform, "accessible": True}
        )
    elif root.path != target:
        conflict = RootFolder.objects.filter(path=target).exclude(pk=root.pk)
        if not conflict.exists():
            root.path = target
            root.save(update_fields=["path"])
    _ensure_directory(Path(target))
    return root


def normalize_title(value: str) -> str:
    value = TAG_RE.sub(" ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value.casefold())
    return " ".join(value.split())


def crc32_checksum(path: Path) -> str:
    checksum = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
    return f"{checksum & 0xFFFFFFFF:08x}"


def build_game_index(platform) -> tuple[dict, dict, dict, dict]:
    """Return exact-title, normalised-title, variant-group and loose indexes.

    Exact titles are checked first so distinct releases such as
    ``(USA) (Retro-Bit Generations)`` and ``(USA, Europe)`` are never assigned
    to the same game. The normalised fallback ignores region, language and
    revision tags but keeps edition qualifiers; both fallbacks are only used
    when they point to a single unambiguous game.
    """
    exact: dict[str, Game] = {}
    normalized: dict[str, list[Game]] = {}
    variants: dict[str, Game] = {}
    loose: dict[str, list[Game]] = {}
    if not platform:
        return exact, normalized, variants, loose
    for game in Game.objects.filter(platform=platform):
        exact.setdefault(game.title, game)
        normalized.setdefault(normalize_variant_title(game.title), []).append(
            game
        )
        loose.setdefault(normalize_title(game.title), []).append(game)
        if game.variant_group:
            variants.setdefault(game.variant_group, game)
    return exact, normalized, variants, loose


def scan_root(
    root: RootFolder,
    compute_hashes: bool = True,
    fetch_covers: bool = True,
    progress=None,
    cancel_check=None,
) -> LibraryScan:
    """Walk ``root.path`` and keep the indexed ROM files in sync with disk."""
    from apps.core.models import AppSetting
    from apps.games.covers import fetch_cover_for_game

    scan = LibraryScan.objects.create(root=root, status=LibraryScan.Status.RUNNING)
    path = Path(root.path)
    files_found = 0
    files_imported = 0
    files_removed = 0
    cancelled = False
    # Only new files are worth fetching covers for. Existing games already had
    # their chance, and looking up the whole platform on every scan can take
    # hours on a large collection.
    cover_games: dict[int, Game] = {}
    validation_counts = {
        "valid": 0,
        "invalid": 0,
        "unverified": 0,
        "unsupported": 0,
    }

    try:
        if not path.is_dir():
            raise FileNotFoundError(f"Root folder does not exist: {path}")

        extensions = {
            extension.lower() if extension.startswith(".") else f".{extension.lower()}"
            for extension in (root.platform.extension_list if root.platform else [])
        }
        file_paths = [
            file_path
            for file_path in sorted(path.rglob("*"))
            if file_path.is_file()
            and (
                not extensions
                or file_path.suffix.lower() in extensions
            )
        ]
        if progress is not None:
            progress.set_total(len(file_paths))

        exact_index, normalized_index, variant_index, loose_index = (
            build_game_index(root.platform)
        )
        verifier = DatVerifier(root.platform) if compute_hashes else None
        seen_ids = []
        for file_path in file_paths:
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            relative = file_path.relative_to(path)
            verification = None
            if verifier is not None:
                verification = verifier.verify(
                    file_path, file_path.suffix
                )
                validation_counts[verification.validation] += 1

            dat_name = (
                verification.dat_entry_name if verification else ""
            )
            if dat_name:
                # The DAT identifies the release. Prefer the exact game so
                # distinct editions are not merged, then fall back to the
                # selected variant of the same clone group.
                game = exact_index.get(dat_name)
                if game is None and verification.dat_variant_group:
                    candidate = variant_index.get(
                        verification.dat_variant_group
                    )
                    if candidate is not None and normalize_title(
                        candidate.title
                    ) == normalize_title(dat_name):
                        game = candidate
                if game is None:
                    candidates = normalized_index.get(
                        normalize_dat_title(dat_name), []
                    )
                    if len(candidates) == 1:
                        game = candidates[0]
            else:
                game = exact_index.get(file_path.stem)
                if game is None:
                    candidates = loose_index.get(
                        normalize_title(file_path.stem), []
                    )
                    if len(candidates) == 1:
                        game = candidates[0]

            defaults = {
                "file_name": file_path.name,
                "extension": file_path.suffix.lower(),
                "size_bytes": file_path.stat().st_size,
            }
            if verification is not None:
                defaults.update(
                    {
                        "crc32": verification.crc32,
                        "archive_member": verification.archive_member,
                        "validation": verification.validation,
                        "validation_note": verification.note,
                        "validated_at": timezone.now(),
                    }
                )
            defaults["game"] = game

            game_file, created = GameFile.objects.update_or_create(
                root=root, relative_path=str(relative), defaults=defaults
            )
            seen_ids.append(game_file.pk)
            files_found += 1
            if created:
                files_imported += 1
            if game:
                if created:
                    cover_games[game.pk] = game
                if game.status != Game.Status.OWNED:
                    Game.objects.filter(pk=game.pk).update(
                        status=Game.Status.OWNED
                    )
            if progress is not None:
                progress.advance()

        if not cancelled:
            removable = GameFile.objects.filter(root=root)
            if seen_ids:
                removable = removable.exclude(pk__in=seen_ids)
            removed_game_ids = set(
                removable.exclude(game__isnull=True).values_list(
                    "game_id", flat=True
                )
            )
            files_removed = removable.count()
            removable.delete()

            unmonitor = AppSetting.get_solo().unmonitor_deleted
            for game_id in removed_game_ids:
                game = Game.objects.filter(pk=game_id).first()
                if game is None or game.files.exists():
                    continue
                fields = {"status": Game.Status.MISSING}
                if unmonitor:
                    fields["monitored"] = False
                Game.objects.filter(pk=game_id).update(**fields)

            # A file can move from one catalogue entry to another when the DAT
            # matching is corrected. Reset entries that kept an "owned" status
            # but no longer have any file linked to them.
            if root.platform is not None:
                Game.objects.filter(
                    platform=root.platform,
                    status=Game.Status.OWNED,
                    files__isnull=True,
                ).update(status=Game.Status.MISSING)

        if fetch_covers and not cancelled:
            for game in cover_games.values():
                if cancel_check is not None and cancel_check():
                    cancelled = True
                    break
                if not game.cover_url:
                    fetch_cover_for_game(game)

        usage = shutil.disk_usage(path)
        RootFolder.objects.filter(pk=root.pk).update(
            accessible=True,
            free_space=usage.free,
            total_space=usage.total,
        )
        validation_message = ""
        if verifier is not None:
            parts = [
                f"{validation_counts['valid']} valid",
                f"{validation_counts['invalid']} invalid",
            ]
            if validation_counts["unsupported"]:
                parts.append(
                    f"{validation_counts['unsupported']} can't verify"
                )
            if validation_counts["unverified"]:
                parts.append(f"{validation_counts['unverified']} unverified")
            validation_message = ", " + ", ".join(parts)
        if cancelled:
            scan.status = LibraryScan.Status.CANCELLED
            scan.message = (
                f"Cancelled after {files_found} files "
                f"({files_imported} new)."
            )
        else:
            scan.status = LibraryScan.Status.COMPLETED
            scan.message = (
                f"Indexed {files_found} files "
                f"({files_imported} new, {files_removed} removed"
                f"{validation_message})."
            )
    except Exception as exc:
        scan.status = LibraryScan.Status.FAILED
        scan.message = str(exc)
        RootFolder.objects.filter(pk=root.pk).update(accessible=False)
    finally:
        scan.files_found = files_found
        scan.files_imported = files_imported
        scan.files_removed = files_removed
        scan.finished_at = timezone.now()
        scan.save()

    HistoryEvent.objects.create(
        event_type=(
            HistoryEvent.EventType.SCANNED
            if scan.status == LibraryScan.Status.COMPLETED
            else (
                HistoryEvent.EventType.OTHER
                if scan.status == LibraryScan.Status.CANCELLED
                else HistoryEvent.EventType.FAILED
            )
        ),
        source="library",
        message=f"Scan of {root.path}: {scan.message}",
        data={"scan_id": scan.pk, "root_id": root.pk},
    )
    return scan


def scan_platform(
    platform,
    compute_hashes: bool = True,
    fetch_covers: bool = True,
    progress=None,
    cancel_check=None,
) -> dict:
    """Refresh every root folder of a platform."""
    result = {
        "roots": 0,
        "files_found": 0,
        "files_imported": 0,
        "files_removed": 0,
        "failed": 0,
        "cancelled": False,
    }
    for root in RootFolder.objects.filter(platform=platform).order_by("pk"):
        scan = scan_root(
            root,
            compute_hashes=compute_hashes,
            fetch_covers=fetch_covers,
            progress=progress,
            cancel_check=cancel_check,
        )
        result["roots"] += 1
        result["files_found"] += scan.files_found
        result["files_imported"] += scan.files_imported
        result["files_removed"] += scan.files_removed
        if scan.status == LibraryScan.Status.CANCELLED:
            result["cancelled"] = True
            break
        if scan.status != LibraryScan.Status.COMPLETED:
            result["failed"] += 1
    return result
