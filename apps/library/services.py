"""Library scanning helpers.

The scanner is intentionally conservative: it indexes files, verifies the ROM
payload CRC32 against the platform DAT and tries to match each file to a tracked
game by title.  Archives are inspected without extracting them to disk.
"""

import shutil
import zlib
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.dats.mame_source import is_mame_platform
from apps.games.models import Game
from apps.games.titles import normalize_loose_title
from apps.history.models import HistoryEvent
from apps.library.matching import build_game_index
from apps.library.models import (
    GameFile,
    GameFileMember,
    LibraryScan,
    RootFolder,
)
from apps.library.verification import DatVerifier, sync_game_file_members

# Backwards-compatible alias used by the importer and indexer services.
normalize_title = normalize_loose_title


def _sync_member_result(game_file: GameFile, result) -> None:
    if result is not None:
        sync_game_file_members(game_file, result)


def _needs_arcade_members_refresh(platform, file_path: Path, existing) -> bool:
    """Backfill member rows for Arcade ZIPs indexed before full verification."""
    if (
        platform is None
        or existing is None
        or not is_mame_platform(platform)
        or file_path.suffix.lower() not in {".zip", ".chd"}
    ):
        return False
    return not GameFileMember.objects.filter(
        game_file_id=existing.pk
    ).exists()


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

    for platform in Platform.objects.managed().ordered():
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


def crc32_checksum(path: Path) -> str:
    checksum = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
    return f"{checksum & 0xFFFFFFFF:08x}"


def _expand_merged_family_ids(platform, game_ids: set[int]) -> set[int]:
    if not game_ids or platform is None:
        return game_ids
    from apps.dats.mame_source import is_mame_platform
    from apps.library.arcade import arcade_family_game_ids_for_platform

    if not is_mame_platform(platform) or getattr(
        platform, "set_layout", "non-merged"
    ) != "merged":
        return game_ids
    short_names = set(
        Game.objects.filter(pk__in=game_ids).values_list(
            "short_name", flat=True
        )
    )
    return game_ids | arcade_family_game_ids_for_platform(
        platform, short_names
    )


def scan_root(
    root: RootFolder,
    compute_hashes: bool = True,
    fetch_covers: bool = True,
    full: bool = False,
    progress=None,
    cancel_check=None,
) -> LibraryScan:
    """Walk ``root.path`` and keep the indexed ROM files in sync with disk.

    By default only new files, and files whose size changed, are verified.
    Already indexed files are left untouched because a ROM that did not change
    cannot produce a different CRC. Pass ``full=True`` to re-read and verify
    every file, for example after changing the platform DAT.
    """
    from apps.core.models import AppSetting
    from apps.games.covers import fetch_cover_for_game

    # A previous process may have died mid-scan and left a row "running"
    # forever. Close it before starting a new one so the UI reflects reality.
    LibraryScan.objects.filter(
        root=root, status=LibraryScan.Status.RUNNING
    ).update(
        status=LibraryScan.Status.FAILED,
        message="The scan was interrupted before it finished.",
        finished_at=timezone.now(),
    )
    scan = LibraryScan.objects.create(root=root, status=LibraryScan.Status.RUNNING)
    path = Path(root.path)
    files_found = 0
    files_imported = 0
    files_removed = 0
    cancelled = False
    # Only new files are worth fetching covers for. Existing games already had
    # their chance, and looking up the whole platform on every scan can take
    # hours on a large collection.
    cover_game_ids: set[int] = set()
    owned_game_ids: set[int] = set()
    search_file_ids: set[int] = set()
    search_token = None
    new_files: list[GameFile] = []
    updated_files: list[GameFile] = []
    removed_game_ids: set[int] = set()
    affected_game_ids: set[int] = set()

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

        game_index = build_game_index(root.platform)
        # Incremental scans reuse the stored CRC and validation of every file
        # that is still there and keeps the same size. A ROM does not change
        # on its own, so re-reading it on every scan only wastes hours.
        existing_files = {
            game_file.relative_path: game_file
            for game_file in GameFile.objects.filter(root=root).only(
                "pk",
                "relative_path",
                "file_name",
                "extension",
                "size_bytes",
                "crc32",
                "archive_member",
                "validation",
                "validation_note",
                "validated_at",
                "game_id",
            )
        }
        verifier = None

        def get_verifier():
            nonlocal verifier
            if verifier is None and compute_hashes:
                verifier = DatVerifier(root.platform)
            return verifier

        from apps.core.search import (
            begin_search_document_suspension,
            end_search_document_suspension,
            reindex_file_ids,
        )

        search_token = begin_search_document_suspension()
        new_files = []
        updated_files = []
        update_fields = [
            "file_name",
            "extension",
            "size_bytes",
            "crc32",
            "archive_member",
            "validation",
            "validation_note",
            "validated_at",
            "game",
        ]
        seen_ids = []
        for file_path in file_paths:
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            relative = file_path.relative_to(path)
            size_bytes = file_path.stat().st_size
            existing = existing_files.get(str(relative))
            if (
                not full
                and existing is not None
                and existing.size_bytes == size_bytes
                and (existing.validated_at is not None or not compute_hashes)
                and not (
                    compute_hashes
                    and _needs_arcade_members_refresh(
                        root.platform, file_path, existing
                    )
                )
            ):
                # Already indexed and unchanged: keep its CRC, validation and
                # game link. A full scan re-verifies these files on demand.
                file_verifier = get_verifier()
                if (
                    existing.game_id is None
                    and existing.crc32
                    and file_verifier is not None
                    and file_verifier.is_excluded(existing.crc32)
                ):
                    # Remove stale unmatched rows for entries excluded by the
                    # catalogue filters instead of keeping them as orphans.
                    existing.delete()
                    if progress is not None:
                        progress.advance()
                    continue
                seen_ids.append(existing.pk)
                files_found += 1
                if existing.game_id is None:
                    # A previous import may have left the file unlinked. A
                    # title match is cheap and does not need a new CRC.
                    game = game_index.match_loose_title(file_path.stem)
                    if game is not None:
                        GameFile.objects.filter(pk=existing.pk).update(
                            game_id=game.pk
                        )
                        search_file_ids.add(existing.pk)
                        if game.status != Game.Status.OWNED:
                            owned_game_ids.add(game.pk)
                if progress is not None:
                    progress.advance()
                continue

            verification = None
            file_verifier = get_verifier()
            if file_verifier is not None:
                verification = file_verifier.verify(
                    file_path, file_path.suffix
                )

            if verification is not None and getattr(
                verification, "catalogue_excluded", False
            ):
                if existing is not None:
                    existing.delete()
                if progress is not None:
                    progress.advance()
                continue

            dat_name = (
                verification.dat_entry_name if verification else ""
            )
            if dat_name:
                game = game_index.match_dat_entry(
                    dat_name, verification.dat_variant_group
                )
            else:
                game = game_index.match_loose_title(file_path.stem)

            defaults = {
                "file_name": file_path.name,
                "extension": file_path.suffix.lower(),
                "size_bytes": size_bytes,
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
            defaults["game_id"] = game.pk if game else None

            files_found += 1
            if existing is None:
                new_file = GameFile(
                    root=root,
                    relative_path=str(relative),
                    **defaults,
                )
                new_file._member_result = verification
                new_files.append(new_file)
                files_imported += 1
                if game:
                    cover_game_ids.add(game.pk)
                    if game.status != Game.Status.OWNED:
                        owned_game_ids.add(game.pk)
            else:
                previous_game_id = existing.game_id
                for name, value in defaults.items():
                    setattr(existing, name, value)
                existing._member_result = verification
                updated_files.append(existing)
                seen_ids.append(existing.pk)
                search_file_ids.add(existing.pk)
                if previous_game_id:
                    affected_game_ids.add(previous_game_id)
                if game:
                    affected_game_ids.add(game.pk)
                    if game.status != Game.Status.OWNED:
                        owned_game_ids.add(game.pk)
            if progress is not None:
                progress.advance()

        if new_files:
            GameFile.objects.bulk_create(new_files, batch_size=500)
            for game_file in new_files:
                seen_ids.append(game_file.pk)
                search_file_ids.add(game_file.pk)
                _sync_member_result(
                    game_file, getattr(game_file, "_member_result", None)
                )
        if updated_files:
            GameFile.objects.bulk_update(
                updated_files, update_fields, batch_size=500
            )
            for game_file in updated_files:
                _sync_member_result(
                    game_file, getattr(game_file, "_member_result", None)
                )

        if search_token is not None:
            end_search_document_suspension(search_token)
            search_token = None
        reindex_file_ids(search_file_ids)
        owned_game_ids = _expand_merged_family_ids(
            root.platform, owned_game_ids
        )
        for start in range(0, len(owned_game_ids), 500):
            chunk = list(owned_game_ids)[start : start + 500]
            Game.objects.filter(pk__in=chunk).exclude(
                status=Game.Status.OWNED
            ).update(status=Game.Status.OWNED)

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
                stale_owned = Game.objects.filter(
                    platform=root.platform,
                    status=Game.Status.OWNED,
                    files__isnull=True,
                )
                merged_family_ids = _expand_merged_family_ids(
                    root.platform,
                    set(
                        GameFile.objects.filter(
                            root__platform=root.platform,
                            game__isnull=False,
                        ).values_list("game_id", flat=True)
                    ),
                )
                if merged_family_ids:
                    stale_owned = stale_owned.exclude(
                        pk__in=merged_family_ids
                    )
                stale_owned.update(status=Game.Status.MISSING)

        if fetch_covers and not cancelled and cover_game_ids:
            cover_games = (
                Game.objects.filter(pk__in=cover_game_ids)
                .select_related("platform")
                .order_by("pk")
            )
            for game in cover_games:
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
        if compute_hashes:
            # Count the stored validations for the whole root, not only the
            # files verified in this run, so an incremental scan still reports
            # the real state of the library.
            validation_counts = Counter(
                GameFile.objects.filter(root=root).values_list(
                    "validation", flat=True
                )
            )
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
        if search_token is not None:
            end_search_document_suspension(search_token)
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
    if root.platform_id is not None:
        from apps.library.completion import refresh_platform_completion

        affected = (
            set(owned_game_ids)
            | set(removed_game_ids)
            | set(cover_game_ids)
            | affected_game_ids
        )
        for game_file in (*new_files, *updated_files):
            if game_file.game_id:
                affected.add(game_file.game_id)
        affected = _expand_merged_family_ids(root.platform, affected)
        refresh_platform_completion(root.platform, game_ids=affected)
    return scan


def index_library_files(
    root: RootFolder,
    paths,
    *,
    compute_hashes: bool = True,
    fetch_covers: bool = False,
    verifier=None,
    game_index=None,
    refresh_completion: bool = True,
    progress=None,
    on_auto_complete=None,
) -> int:
    """Index only ``paths`` inside ``root`` without walking the library.

    Imports know exactly which destination files they wrote, so they can avoid
    rescanning the whole platform after every download. Existing files that are
    not in ``paths`` are left untouched (including any unmatched rows).
    """
    from apps.core.search import (
        begin_search_document_suspension,
        end_search_document_suspension,
        reindex_file_ids,
    )
    from apps.games.covers import fetch_cover_for_game

    path_root = Path(root.path)
    extensions = {
        extension.lower()
        if extension.startswith(".")
        else f".{extension.lower()}"
        for extension in (root.platform.extension_list if root.platform else [])
    }
    candidates: list[tuple[Path, Path]] = []
    seen_paths: set[str] = set()
    for value in paths:
        file_path = Path(value)
        try:
            if not file_path.is_file():
                continue
            relative = file_path.relative_to(path_root)
        except (OSError, ValueError):
            continue
        if extensions and file_path.suffix.lower() not in extensions:
            continue
        key = str(relative)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        candidates.append((file_path, relative))
    if not candidates:
        return 0

    if game_index is None:
        game_index = build_game_index(root.platform)
    if verifier is None and compute_hashes:
        verifier = DatVerifier(root.platform)

    existing_files: dict[str, GameFile] = {}
    keys = list(seen_paths)
    for start in range(0, len(keys), 500):
        chunk = keys[start : start + 500]
        for game_file in GameFile.objects.filter(
            root=root, relative_path__in=chunk
        ).only(
            "pk",
            "relative_path",
            "file_name",
            "extension",
            "size_bytes",
            "crc32",
            "archive_member",
            "validation",
            "validation_note",
            "validated_at",
            "game_id",
        ):
            existing_files[game_file.relative_path] = game_file

    search_token = begin_search_document_suspension()
    new_files: list[GameFile] = []
    updated_files: list[GameFile] = []
    update_fields = [
        "file_name",
        "extension",
        "size_bytes",
        "crc32",
        "archive_member",
        "validation",
        "validation_note",
        "validated_at",
        "game",
    ]
    search_file_ids = set()
    cover_game_ids: set[int] = set()
    owned_game_ids: set[int] = set()
    affected_game_ids: set[int] = set()
    files_found = 0
    try:
        for file_path, relative in candidates:
            setter = getattr(progress, "set_message", None)
            if setter is not None:
                setter(_("Indexing %(file)s…") % {"file": relative})
            try:
                size_bytes = file_path.stat().st_size
            except OSError:
                continue
            existing = existing_files.get(str(relative))
            if (
                existing is not None
                and existing.size_bytes == size_bytes
                and (
                    existing.validated_at is not None or not compute_hashes
                )
                and not (
                    compute_hashes
                    and _needs_arcade_members_refresh(
                        root.platform, file_path, existing
                    )
                )
            ):
                if (
                    existing.game_id is None
                    and existing.crc32
                    and verifier is not None
                    and verifier.is_excluded(existing.crc32)
                ):
                    existing.delete()
                    continue
                files_found += 1
                if existing.game_id is None:
                    game = game_index.match_loose_title(file_path.stem)
                    if game is not None:
                        GameFile.objects.filter(pk=existing.pk).update(
                            game_id=game.pk
                        )
                        search_file_ids.add(existing.pk)
                        affected_game_ids.add(game.pk)
                        if game.status != Game.Status.OWNED:
                            owned_game_ids.add(game.pk)
                continue

            verification = None
            if compute_hashes and verifier is not None:
                verification = verifier.verify(
                    file_path, file_path.suffix
                )

            if verification is not None and getattr(
                verification, "catalogue_excluded", False
            ):
                if existing is not None:
                    existing.delete()
                continue

            dat_name = verification.dat_entry_name if verification else ""
            if dat_name:
                game = game_index.match_dat_entry(
                    dat_name, verification.dat_variant_group
                )
            else:
                game = game_index.match_loose_title(file_path.stem)

            defaults = {
                "file_name": file_path.name,
                "extension": file_path.suffix.lower(),
                "size_bytes": size_bytes,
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
            defaults["game_id"] = game.pk if game else None

            files_found += 1
            if existing is None:
                new_file = GameFile(
                    root=root,
                    relative_path=str(relative),
                    **defaults,
                )
                new_file._member_result = verification
                new_files.append(new_file)
                if game:
                    cover_game_ids.add(game.pk)
                    affected_game_ids.add(game.pk)
                    if game.status != Game.Status.OWNED:
                        owned_game_ids.add(game.pk)
            else:
                previous_game_id = existing.game_id
                for name, value in defaults.items():
                    setattr(existing, name, value)
                existing._member_result = verification
                updated_files.append(existing)
                search_file_ids.add(existing.pk)
                if previous_game_id:
                    affected_game_ids.add(previous_game_id)
                if game:
                    affected_game_ids.add(game.pk)
                    if game.status != Game.Status.OWNED:
                        owned_game_ids.add(game.pk)

        if new_files:
            GameFile.objects.bulk_create(new_files, batch_size=500)
            for game_file in new_files:
                search_file_ids.add(game_file.pk)
                _sync_member_result(
                    game_file, getattr(game_file, "_member_result", None)
                )
        if updated_files:
            GameFile.objects.bulk_update(
                updated_files, update_fields, batch_size=500
            )
            for game_file in updated_files:
                _sync_member_result(
                    game_file, getattr(game_file, "_member_result", None)
                )
    finally:
        end_search_document_suspension(search_token)

    reindex_file_ids(search_file_ids)
    owned_game_ids = _expand_merged_family_ids(
        root.platform, owned_game_ids
    )
    for start in range(0, len(owned_game_ids), 500):
        chunk = list(owned_game_ids)[start : start + 500]
        Game.objects.filter(pk__in=chunk).exclude(
            status=Game.Status.OWNED
        ).update(status=Game.Status.OWNED)

    if fetch_covers and cover_game_ids:
        cover_games = (
            Game.objects.filter(pk__in=cover_game_ids)
            .select_related("platform")
            .order_by("pk")
        )
        for game in cover_games:
            if not game.cover_url:
                fetch_cover_for_game(game)

    try:
        usage = shutil.disk_usage(path_root)
    except OSError:
        pass
    else:
        RootFolder.objects.filter(pk=root.pk).update(
            accessible=True,
            free_space=usage.free,
            total_space=usage.total,
        )
    if refresh_completion and root.platform_id is not None:
        setter = getattr(progress, "set_message", None)
        if setter is not None:
            setter(_("Refreshing set completeness…"))
        from apps.library.completion import refresh_platform_completion

        affected_game_ids.update(owned_game_ids)
        affected_game_ids = _expand_merged_family_ids(
            root.platform, affected_game_ids
        )
        if affected_game_ids:
            refresh_platform_completion(
                root.platform,
                game_ids=affected_game_ids,
                on_auto_complete=on_auto_complete,
            )
    return files_found


def scan_platform(
    platform,
    compute_hashes: bool = True,
    fetch_covers: bool = True,
    full: bool = False,
    progress=None,
    cancel_check=None,
    skip_root_ids: set[int] | None = None,
    on_root=None,
) -> dict:
    """Refresh every root folder of a platform.

    Incremental by default: only new or changed files are verified. Pass
    ``full=True`` to re-verify every indexed file. ``skip_root_ids`` and
    ``on_root`` let an interrupted scan resume from the next folder.
    """
    result = {
        "roots": 0,
        "files_found": 0,
        "files_imported": 0,
        "files_removed": 0,
        "failed": 0,
        "cancelled": False,
    }
    for root in RootFolder.objects.filter(platform=platform).order_by("pk"):
        if skip_root_ids and root.pk in skip_root_ids:
            continue
        scan = scan_root(
            root,
            compute_hashes=compute_hashes,
            fetch_covers=fetch_covers,
            full=full,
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
        if on_root is not None:
            on_root(root.pk)
    return result
