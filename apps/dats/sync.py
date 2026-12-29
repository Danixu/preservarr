"""Download, cache and parse DAT catalogues for managed platforms."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.outbound import open_url, read_limited, validate_outbound_url
from apps.dats.arcade_migration import (
    legacy_libretro_dat,
    plan_arcade_migration,
    prepare_legacy_arcade_games,
)
from apps.dats.game_sync import sync_games_from_dat
from apps.dats.index import invalidate_dat_index
from apps.dats.mame_sets import normalize_set_layout
from apps.dats.mame_source import (
    MAX_MAME_DAT_BYTES,
    cached_mame_dat_path,
    fetch_progetto_snaps_dat,
    is_mame_platform,
    normalize_mame_version,
    progetto_snaps_package_url,
    read_mame_cache_meta,
    store_mame_dat_in_cache,
    stream_url_to_file,
)
from apps.dats.models import DatFile, DatGame, DatMachine
from apps.dats.parsers import (
    ParsedDat,
    apply_variant_groups,
    parse_clone_list,
    parse_dat_file,
    resolve_variant_groups,
)
from apps.dats.sources import extra_sources_for, source_for
from apps.dats.tdc import filter_tdc_entries
from apps.platforms.models import Platform


def _dat_directory() -> Path:
    directory = Path(settings.DATA_DIR) / "dats"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def dat_storage_path(platform, dat_file=None) -> Path:
    if dat_file is None or dat_file.is_primary:
        return _dat_directory() / f"{platform.slug}.dat"
    return _dat_directory() / f"{platform.slug}.{dat_file.pk}.dat"


def clone_storage_path(platform, dat_file=None) -> Path:
    if dat_file is None or dat_file.is_primary:
        return _dat_directory() / f"{platform.slug}.clones.json"
    return _dat_directory() / f"{platform.slug}.{dat_file.pk}.clones.json"


def _request(url: str, etag: str = "", last_modified: str = ""):
    headers = {
        "User-Agent": f"Preservarr/{settings.PRESERVARR_VERSION}",
        "Accept": "application/json, text/plain, */*",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = Request(url, headers=headers)
    try:
        with open_url(
            request, timeout=settings.PRESERVARR_DAT_TIMEOUT
        ) as response:
            return {
                "content": read_limited(response, 256 * 1024 * 1024),
                "etag": response.headers.get("ETag", ""),
                "last_modified": response.headers.get("Last-Modified", ""),
            }
    except HTTPError as exc:
        if exc.code == 304:
            return {"content": None, "etag": etag, "last_modified": last_modified}
        raise


def _save_file(path: Path, content: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_file(source: Path, path: Path) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    shutil.copyfile(source, temporary)
    temporary.replace(path)


MAX_DAT_ARCHIVE_BYTES = 1024 * 1024 * 1024
_DAT_ARCHIVE_SUFFIXES = (".dat", ".xml", ".txt")


def _extract_dat_from_zip(
    archive_path: Path, target_path: Path, max_bytes: int = MAX_DAT_ARCHIVE_BYTES
) -> None:
    """Extract the text DAT member from a downloaded ZIP archive safely."""
    with zipfile.ZipFile(archive_path) as archive:
        candidates = [
            info
            for info in archive.infolist()
            if not info.is_dir()
            and Path(info.filename).suffix.lower() in _DAT_ARCHIVE_SUFFIXES
        ]
        if not candidates:
            raise ValueError("The DAT archive does not contain a DAT file.")
        order = {suffix: index for index, suffix in enumerate(_DAT_ARCHIVE_SUFFIXES)}
        member = min(
            candidates,
            key=lambda info: (
                order[Path(info.filename).suffix.lower()],
                info.filename.casefold(),
            ),
        )
        if member.file_size > max_bytes:
            raise ValueError("The DAT inside the archive is too large.")
        written = 0
        with archive.open(member) as source, target_path.open("wb") as target:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError("The DAT inside the archive is too large.")
                target.write(chunk)


def _parse_downloaded_dat(
    download_path: Path, parse_path: Path
) -> tuple[ParsedDat, Path]:
    """Parse a downloaded DAT, extracting the text member for ZIP sources."""
    if zipfile.is_zipfile(download_path):
        _extract_dat_from_zip(download_path, parse_path)
        return parse_dat_file(parse_path), parse_path
    return parse_dat_file(download_path), download_path


def _remove_dat_cache(platform, dat_file: DatFile) -> None:
    """Delete cached files belonging to a DAT row that is being discarded."""
    directory = _dat_directory().resolve()
    candidates: list[Path] = []
    if dat_file.local_path:
        candidates.append(Path(dat_file.local_path))
    if not dat_file.is_primary and dat_file.pk is not None:
        candidates.append(clone_storage_path(platform, dat_file))
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.parent != directory:
            continue
        try:
            resolved.unlink(missing_ok=True)
        except OSError:
            pass


def _replace_entries(dat_file: DatFile, parsed: ParsedDat) -> None:
    store_machines = bool(
        parsed.is_mame or dat_file.source == DatFile.Source.MAME
    )
    dat_file.entries.all().delete()
    dat_file.machines.all().delete()
    machine_ids: dict[str, int] = {}
    if store_machines and parsed.machines:
        for start in range(0, len(parsed.machines), 1000):
            DatMachine.objects.bulk_create(
                [
                    DatMachine(
                        dat=dat_file,
                        name=machine.name,
                        description=machine.description,
                        year=machine.year,
                        manufacturer=machine.manufacturer,
                        cloneof=machine.cloneof,
                        romof=machine.romof,
                        sampleof=machine.sampleof,
                        is_bios=machine.is_bios,
                        is_device=machine.is_device,
                        runnable=machine.runnable,
                        device_refs=list(machine.device_refs),
                        samples=list(
                            getattr(machine, "samples", ()) or ()
                        ),
                        sourcefile=machine.sourcefile,
                    )
                    for machine in parsed.machines[start : start + 1000]
                ],
                batch_size=1000,
            )
        machine_ids = dict(
            dat_file.machines.values_list("name", "pk").iterator()
        )
    for start in range(0, len(parsed.entries), 1000):
        DatGame.objects.bulk_create(
            [
                DatGame(
                    dat=dat_file,
                    machine_id=machine_ids.get(entry.name),
                    name=entry.name,
                    rom_name=entry.rom_name,
                    description=entry.description,
                    size=entry.size,
                    crc=entry.crc,
                    md5=entry.md5,
                    sha1=entry.sha1,
                    region=entry.region,
                    rom_region=entry.rom_region,
                    serial=entry.serial,
                    cloneof=entry.cloneof,
                    romof=entry.romof,
                    variant_group=entry.variant_group,
                    merge=entry.merge,
                    optional=entry.optional,
                    status=entry.status,
                    is_disk=entry.is_disk,
                )
                for entry in parsed.entries[start : start + 1000]
            ],
            batch_size=1000,
        )
    invalidate_dat_index(dat_file.platform_id)


def _load_clone_mapping(platform, dat_file=None) -> dict[str, str]:
    path = clone_storage_path(platform, dat_file)
    if not path.exists():
        return {}
    try:
        return parse_clone_list(path.read_bytes())
    except Exception:
        return {}


def _sync_clone_list(platform, dat_file, source, force: bool) -> bool:
    """Download the optional Retool clone list and save it locally.

    Returns ``True`` when the local clone list changed.
    """
    if not source.clone_list:
        return False
    try:
        response = _request(
            source.clone_list_url,
            "" if force else dat_file.clone_list_etag,
        )
        if response["content"] is None:
            return False
        checksum = hashlib.sha256(response["content"]).hexdigest()
        if checksum == dat_file.clone_list_checksum and clone_storage_path(
            platform, dat_file
        ).exists():
            dat_file.clone_list_etag = response["etag"] or dat_file.clone_list_etag
            return False
        parse_clone_list(response["content"])  # validate before accepting it
        _save_file(
            clone_storage_path(platform, dat_file), response["content"]
        )
        dat_file.clone_list_etag = response["etag"]
        dat_file.clone_list_checksum = checksum
        dat_file.clone_list_updated_at = timezone.now()
        return True
    except Exception:
        # Clone lists are optional; DAT syncing must keep working without them.
        return False


def _apply_clone_groups(dat_file: DatFile) -> None:
    mapping = _load_clone_mapping(dat_file.platform, dat_file)
    entries = list(
        dat_file.entries.only(
            "pk", "name", "variant_group", "cloneof"
        ).all()
    )
    if not mapping and not any(entry.cloneof for entry in entries):
        return
    groups = resolve_variant_groups(entries, mapping)
    updates = []
    for entry in entries:
        group = groups.get(entry.name)
        if group and entry.variant_group != group:
            entry.variant_group = group
            updates.append(entry)
    if updates:
        DatGame.objects.bulk_update(updates, ["variant_group"], batch_size=1000)
    invalidate_dat_index(dat_file.platform_id)


def _dat_file_for_source(platform, source) -> DatFile:
    if source.is_primary:
        dat_file = DatFile.objects.filter(
            platform=platform, is_primary=True
        ).first()
        if dat_file is None:
            dat_file = DatFile.objects.filter(
                platform=platform, role=DatFile.Role.PRIMARY
            ).first()
    else:
        dat_file = DatFile.objects.filter(
            platform=platform, source_url=source.dat_url
        ).first()
        if dat_file is None:
            dat_file = DatFile.objects.filter(
                platform=platform,
                role=source.role,
                label=source.label,
            ).first()
    if dat_file is None:
        dat_file = DatFile(platform=platform)
    dat_file.role = source.role or DatFile.Role.PRIMARY
    dat_file.label = source.label
    dat_file.is_primary = source.is_primary
    dat_file.save()
    return dat_file


def _sync_one_dat(
    platform,
    source,
    force: bool,
    include_clones: bool,
) -> dict:
    result = {
        "role": source.role,
        "label": source.label or source.role.title(),
        "status": "unsupported",
        "entries": 0,
        "error": None,
    }
    dat_file = _dat_file_for_source(platform, source)
    if (
        dat_file.source == DatFile.Source.MANUAL
        and source.is_primary
        and not force
    ):
        # Respect a manually imported primary DAT instead of replacing it.
        result.update(status="manual", entries=dat_file.entry_count)
        return result

    source_matches = (
        dat_file.source == source.source
        and dat_file.source_url == source.dat_url
    )
    try:
        response = _request(
            source.dat_url,
            "" if force or not source_matches else dat_file.etag,
            "" if force or not source_matches else dat_file.last_modified,
        )
    except Exception as exc:
        result.update(status="error", error=str(exc))
        return result

    now = timezone.now()
    storage = dat_storage_path(platform, dat_file)
    if response["content"] is None:
        if include_clones:
            _sync_clone_list(platform, dat_file, source, force)
            _apply_clone_groups(dat_file)
        dat_file.checked_at = now
        dat_file.save(update_fields=["checked_at", "updated_at"])
        result.update(status="unchanged", entries=dat_file.entry_count)
        return result

    content = response["content"]
    checksum = hashlib.sha256(content).hexdigest()
    if (
        not force
        and source_matches
        and checksum == dat_file.checksum
        and storage.exists()
    ):
        dat_file.checked_at = now
        dat_file.etag = response["etag"] or dat_file.etag
        dat_file.last_modified = (
            response["last_modified"] or dat_file.last_modified
        )
        if include_clones:
            _sync_clone_list(platform, dat_file, source, force)
            _apply_clone_groups(dat_file)
        dat_file.save()
        result.update(status="unchanged", entries=dat_file.entry_count)
        return result

    download_path = storage.with_name(storage.name + ".download.tmp")
    parse_path = storage.with_name(storage.name + ".parse.tmp")
    try:
        download_path.write_bytes(content)
        # Release the downloaded bytes before parsing the file incrementally.
        response["content"] = None
        del content
        parsed, parsed_path = _parse_downloaded_dat(download_path, parse_path)
    except Exception as exc:
        download_path.unlink(missing_ok=True)
        parse_path.unlink(missing_ok=True)
        result.update(status="error", error=f"Invalid DAT: {exc}")
        return result

    if source.source == "tdc":
        parsed.entries = filter_tdc_entries(
            parsed.entries,
            enabled=bool(
                getattr(platform, "dos_tdc_filter_noise", True)
            ),
        )

    try:
        if include_clones:
            _sync_clone_list(platform, dat_file, source, force)
        apply_variant_groups(
            parsed.entries,
            _load_clone_mapping(platform, dat_file) if include_clones else {},
        )
        parsed_path.replace(storage)
    finally:
        download_path.unlink(missing_ok=True)
        parse_path.unlink(missing_ok=True)

    with transaction.atomic():
        dat_file.name = parsed.name or dat_file.name
        dat_file.version = parsed.version or dat_file.version
        dat_file.source = source.source
        dat_file.source_url = source.dat_url
        dat_file.local_path = str(storage)
        dat_file.etag = response["etag"]
        dat_file.last_modified = response["last_modified"]
        dat_file.checksum = checksum
        dat_file.entry_count = len(parsed.entries)
        dat_file.checked_at = now
        dat_file.updated_at = now
        dat_file.save()
        _replace_entries(dat_file, parsed)

    result.update(status="updated", entries=len(parsed.entries))
    return result


def _mame_result(platform) -> dict:
    return {
        "platform": platform.name,
        "slug": platform.slug,
        "status": "unsupported",
        "entries": 0,
        "games_created": 0,
        "games_removed": 0,
        "error": None,
        "extras": [],
    }


def _primary_dat(platform) -> DatFile | None:
    return DatFile.objects.filter(
        platform=platform, is_primary=True
    ).first()


def _prune_stale_dat_files(platform, active_sources) -> None:
    """Discard supplemental DAT rows that no longer belong to the selection."""
    active_urls = {source.dat_url for source in active_sources}
    stale = list(
        DatFile.objects.filter(platform=platform, is_primary=False).exclude(
            source_url__in=active_urls
        )
    )
    for dat_file in stale:
        _remove_dat_cache(platform, dat_file)
        dat_file.delete()


def _mark_dat_checked(dat_file: DatFile, now) -> None:
    dat_file.checked_at = now
    dat_file.updated_at = now
    dat_file.save(update_fields=["checked_at", "updated_at"])


def sync_mame_platform_dat(platform, force: bool = False) -> dict:
    """Synchronise the versioned MAME DAT for the Arcade platform."""
    result = _mame_result(platform)
    now = timezone.now()
    source_mode = platform.mame_dat_source or "progetto-snaps"
    dat_file = _primary_dat(platform)

    if source_mode == "manual":
        if dat_file is not None and dat_file.source == DatFile.Source.MANUAL:
            _mark_dat_checked(dat_file, now)
            result.update(
                status="manual",
                entries=dat_file.entry_count,
                error=None,
            )
        else:
            result.update(
                status="error",
                error=(
                    "No manually imported MAME DAT is available. Upload a "
                    "ListXML/DAT from the platform page or choose another source."
                ),
            )
        return result

    if source_mode == "url":
        url = (platform.mame_dat_url or "").strip()
        if not url:
            result.update(
                status="error",
                error="Set a custom MAME DAT URL before syncing this platform.",
            )
            return result
        try:
            validate_outbound_url(url)
        except Exception as exc:
            result.update(status="error", error=str(exc))
            return result
        with tempfile.TemporaryDirectory(
            prefix="preservarr-mame-url-", dir=settings.DATA_DIR
        ) as directory:
            temp_path = Path(directory) / "MAME.dat"
            try:
                download = stream_url_to_file(
                    url,
                    temp_path,
                    max_bytes=MAX_MAME_DAT_BYTES,
                    etag="" if force or dat_file is None else dat_file.etag,
                    last_modified=(
                        "" if force or dat_file is None else dat_file.last_modified
                    ),
                )
            except Exception as exc:
                result.update(status="error", error=str(exc))
                return result
            if download.get("not_modified") and dat_file is not None:
                _mark_dat_checked(dat_file, now)
                result.update(status="unchanged", entries=dat_file.entry_count)
                return result
            if (
                dat_file is not None
                and dat_file.source == DatFile.Source.MAME
                and download.get("sha256") == dat_file.checksum
                and not force
            ):
                dat_file.etag = download.get("etag") or dat_file.etag
                dat_file.last_modified = (
                    download.get("last_modified") or dat_file.last_modified
                )
                _mark_dat_checked(dat_file, now)
                result.update(status="unchanged", entries=dat_file.entry_count)
                return result
            try:
                imported = import_dat_file(
                    platform,
                    temp_path,
                    source=DatFile.Source.MAME,
                    source_url=url,
                )
            except Exception as exc:
                result.update(status="error", error=f"Invalid MAME DAT: {exc}")
                return result
            version = normalize_mame_version(
                platform.mame_version or imported.get("version")
            )
            if version:
                store_mame_dat_in_cache(
                    version, temp_path, source_url=url, extra={"source": "url"}
                )
            platform.mame_dat_source = "url"
            platform.mame_dat_url = url
            platform.save(update_fields=["mame_dat_source", "mame_dat_url"])
            dat_file = _primary_dat(platform)
            if dat_file is not None:
                dat_file.etag = download.get("etag") or ""
                dat_file.last_modified = download.get("last_modified") or ""
                dat_file.save(
                    update_fields=["etag", "last_modified", "updated_at"]
                )
            result.update(
                status="updated",
                entries=imported["entries"],
                games_created=imported.get("games_created", 0),
                games_removed=imported.get("games_removed", 0),
                error=None,
            )
            return result

    version = normalize_mame_version(platform.mame_version)
    if not version:
        result.update(
            status="error",
            error=(
                "Select and pin a MAME version before syncing the Arcade DAT."
            ),
        )
        return result

    expected_url = progetto_snaps_package_url(version)
    cached_path = cached_mame_dat_path(version)
    cached_meta = read_mame_cache_meta(version)
    if (
        not force
        and dat_file is not None
        and dat_file.source == DatFile.Source.MAME
        and normalize_mame_version(dat_file.version) == version
        and cached_path is not None
        and cached_meta.get("dat_sha256") == dat_file.checksum
    ):
        _mark_dat_checked(dat_file, now)
        result.update(status="unchanged", entries=dat_file.entry_count)
        return result

    try:
        path, meta = fetch_progetto_snaps_dat(version, force=force)
    except Exception as exc:
        result.update(status="error", error=str(exc))
        return result
    source_url = meta.get("package_url") or expected_url
    checksum = meta.get("dat_sha256", "")
    if (
        not force
        and dat_file is not None
        and dat_file.source == DatFile.Source.MAME
        and checksum
        and dat_file.checksum == checksum
        and normalize_mame_version(dat_file.version) == version
    ):
        dat_file.source_url = source_url
        _mark_dat_checked(dat_file, now)
        result.update(status="unchanged", entries=dat_file.entry_count)
        return result
    try:
        imported = import_dat_file(
            platform,
            path,
            source=DatFile.Source.MAME,
            version=version,
            source_url=source_url,
        )
    except Exception as exc:
        result.update(status="error", error=f"Invalid MAME DAT: {exc}")
        return result
    update_fields = []
    if platform.mame_version != version:
        platform.mame_version = version
        update_fields.append("mame_version")
    if platform.mame_dat_source != "progetto-snaps":
        platform.mame_dat_source = "progetto-snaps"
        update_fields.append("mame_dat_source")
    if update_fields:
        platform.save(update_fields=update_fields)
    result.update(
        status="updated",
        entries=imported["entries"],
        games_created=imported.get("games_created", 0),
        games_removed=imported.get("games_removed", 0),
        error=None,
    )
    return result


def preview_mame_update(platform, version: str, layout: str) -> dict:
    """Prepare and describe the catalogue impact of a MAME version/layout change."""
    version = normalize_mame_version(version)
    if not version:
        raise ValueError("Select a MAME version first.")
    layout = normalize_set_layout(layout)
    path, meta = fetch_progetto_snaps_dat(version)
    parsed = parse_dat_file(path)
    current = _primary_dat(platform)

    current_machines: set[str] = set()
    if current is not None:
        current_machines = set(
            current.machines.values_list("name", flat=True)
        )
        if not current_machines:
            current_machines = set(
                current.entries.values_list("name", flat=True).distinct()
            )
    target_machines = {
        machine.name for machine in parsed.machines
    }
    if not target_machines:
        target_machines = {entry.name for entry in parsed.entries}
    added = sorted(target_machines - current_machines)
    removed = sorted(current_machines - target_machines)

    from apps.games.models import Game
    from apps.library.models import GameFile

    migration = (
        plan_arcade_migration(platform, parsed=parsed)
        if legacy_libretro_dat(platform) is not None
        else None
    )

    return {
        "platform": platform,
        "version": version,
        "layout": layout,
        "current_version": platform.mame_version
        or (current.version if current is not None else ""),
        "current_layout": platform.set_layout,
        "current_entries": current.entry_count if current is not None else 0,
        "target_entries": len(parsed.entries),
        "current_machines": len(current_machines),
        "target_machines": len(target_machines),
        "added_machines": added,
        "removed_machines": removed,
        "added_count": len(added),
        "removed_count": len(removed),
        "unchanged_count": len(target_machines & current_machines),
        "library_files": GameFile.objects.filter(
            game__platform=platform
        ).count(),
        "catalogue_games": Game.objects.filter(platform=platform).count(),
        "source_url": meta.get("package_url")
        or progetto_snaps_package_url(version),
        "date": meta.get("date", ""),
        "dat_checksum": meta.get("dat_sha256", ""),
        "cache_path": str(path),
        "version_changed": version
        != normalize_mame_version(platform.mame_version),
        "layout_changed": layout != platform.set_layout,
        "migration": migration,
    }


def apply_mame_version(platform, version: str, layout: str) -> dict:
    """Apply a previously previewed MAME version/layout without deleting files."""
    version = normalize_mame_version(version)
    if not version:
        raise ValueError("Select a MAME version first.")
    layout = normalize_set_layout(layout)
    path, meta = fetch_progetto_snaps_dat(version)
    source_url = meta.get("package_url") or progetto_snaps_package_url(version)
    checksum = meta.get("dat_sha256", "")
    current = _primary_dat(platform)
    if (
        current is not None
        and current.source == DatFile.Source.MAME
        and checksum
        and current.checksum == checksum
        and normalize_mame_version(current.version) == version
    ):
        imported = {
            "entries": current.entry_count,
            "games_created": 0,
            "games_removed": 0,
            "status": "unchanged",
        }
    else:
        imported = import_dat_file(
            platform,
            path,
            source=DatFile.Source.MAME,
            version=version,
            source_url=source_url,
        )
    platform.mame_version = version
    platform.set_layout = layout
    platform.mame_dat_source = "progetto-snaps"
    platform.mame_dat_url = ""
    platform.save(
        update_fields=[
            "mame_version",
            "set_layout",
            "mame_dat_source",
            "mame_dat_url",
        ]
    )
    from apps.library.completion import refresh_platform_completion

    refresh_platform_completion(platform)
    result = dict(imported)
    result.update(
        version=version,
        layout=layout,
        source_url=source_url,
        checksum=checksum,
    )
    return result


def import_dat_from_url(platform, url: str, source: str | None = None) -> dict:
    """Download and import a MAME ListXML/DAT (or other DAT) from a URL."""
    url = validate_outbound_url((url or "").strip())
    if source is None:
        source = (
            DatFile.Source.MAME
            if is_mame_platform(platform)
            else DatFile.Source.MANUAL
        )
    with tempfile.TemporaryDirectory(
        prefix="preservarr-dat-url-", dir=settings.DATA_DIR
    ) as directory:
        temp_path = Path(directory) / "download.dat"
        download = stream_url_to_file(
            url,
            temp_path,
            max_bytes=MAX_MAME_DAT_BYTES,
            accept="application/xml,text/xml,text/plain,*/*",
        )
        if download.get("not_modified"):
            raise ValueError("The URL returned no new DAT content.")
        result = import_dat_file(
            platform,
            temp_path,
            source=source,
            source_url=url,
        )
        if is_mame_platform(platform):
            version = normalize_mame_version(
                platform.mame_version or result.get("version")
            )
            if version:
                store_mame_dat_in_cache(
                    version, temp_path, source_url=url, extra={"source": "url"}
                )
            platform.mame_dat_source = "url"
            platform.mame_dat_url = url
            platform.save(update_fields=["mame_dat_source", "mame_dat_url"])
            dat_file = _primary_dat(platform)
            if dat_file is not None:
                dat_file.etag = download.get("etag") or ""
                dat_file.last_modified = download.get("last_modified") or ""
                dat_file.save(
                    update_fields=["etag", "last_modified", "updated_at"]
                )
        result["checksum"] = download.get("sha256", "")
        return result


def sync_platform_dat(
    platform,
    force: bool = False,
    include_clones: bool = True,
) -> dict:
    """Synchronise every configured DAT for one platform."""
    if is_mame_platform(platform):
        return sync_mame_platform_dat(platform, force=force)

    primary_source = source_for(platform.slug, platform)
    sources = []
    if primary_source is not None:
        sources.append(primary_source)
    sources.extend(extra_sources_for(platform.slug, platform))
    result = {
        "platform": platform.name,
        "slug": platform.slug,
        "status": "unsupported",
        "entries": 0,
        "games_created": 0,
        "games_removed": 0,
        "error": None,
        "extras": [],
    }
    if not sources:
        return result

    source_results = [
        _sync_one_dat(platform, source, force, include_clones)
        for source in sources
    ]
    primary_result = (
        source_results[0] if primary_source is not None else source_results[0]
    )
    extras = (
        source_results[1:] if primary_source is not None else source_results
    )
    result.update(primary_result)
    result["extras"] = extras

    if primary_source is not None and primary_result.get("status") in {
        "updated",
        "unchanged",
        "manual",
    }:
        _prune_stale_dat_files(platform, sources)

    dat_files = list(
        DatFile.objects.filter(platform=platform).order_by(
            "-is_primary", "pk"
        )
    )
    if dat_files:
        primary_dat = next(
            (item for item in dat_files if item.is_primary), dat_files[0]
        )
        extra_dats = [item for item in dat_files if item.pk != primary_dat.pk]
        game_result = sync_games_from_dat(
            platform, primary_dat, extra_dat_files=extra_dats
        )
        result.update(
            entries=primary_dat.entry_count,
            games_created=game_result.get("created", 0),
            games_removed=game_result.get("removed", 0),
        )
    return result


def import_dat_file(
    platform,
    path,
    source="manual",
    clone_list_path=None,
    *,
    version="",
    source_url="",
) -> dict:
    """Import a DAT downloaded manually (for example official P/C XML)."""
    path = Path(path)
    parsed = parse_dat_file(path)
    checksum = _sha256_file(path)

    dat_file = DatFile.objects.filter(
        platform=platform, is_primary=True
    ).first()
    if dat_file is None:
        dat_file = DatFile(
            platform=platform,
            role=DatFile.Role.PRIMARY,
            is_primary=True,
        )

    mapping = {}
    clone_content = None
    if clone_list_path:
        clone_content = Path(clone_list_path).read_bytes()
        mapping = parse_clone_list(clone_content)
    apply_variant_groups(parsed.entries, mapping)

    now = timezone.now()
    source_value = source.value if hasattr(source, "value") else str(source)
    with transaction.atomic():
        # Associate the previous legacy Libretro catalogue before the old
        # entries are replaced by the new MAME ListXML metadata.
        prepare_legacy_arcade_games(platform, parsed)
        dat_file.name = parsed.name or path.stem
        dat_file.version = parsed.version
        dat_file.source = source
        dat_file.source_url = source_url
        dat_file.local_path = str(dat_storage_path(platform, dat_file))
        dat_file.checksum = checksum
        dat_file.entry_count = len(parsed.entries)
        dat_file.checked_at = now
        dat_file.updated_at = now
        if clone_content is not None:
            dat_file.clone_list_checksum = hashlib.sha256(
                clone_content
            ).hexdigest()
            dat_file.clone_list_updated_at = now
        dat_file.save()
        _replace_entries(dat_file, parsed)
        game_result = sync_games_from_dat(platform, dat_file)

    _copy_file(path, dat_storage_path(platform, dat_file))
    if clone_content is not None:
        _save_file(
            clone_storage_path(platform, dat_file), clone_content
        )
        invalidate_dat_index(platform.pk)

    imported_mame_version = normalize_mame_version(version or parsed.version)
    if is_mame_platform(platform) and (
        parsed.is_mame or source_value == DatFile.Source.MAME
    ):
        update_fields = []
        if source_value == DatFile.Source.MANUAL:
            platform.mame_dat_source = "manual"
            platform.mame_dat_url = ""
            update_fields.extend(["mame_dat_source", "mame_dat_url"])
        if imported_mame_version and platform.mame_version != imported_mame_version:
            platform.mame_version = imported_mame_version
            update_fields.append("mame_version")
        if update_fields:
            platform.save(update_fields=update_fields)

    return {
        "platform": platform.name,
        "status": "imported",
        "entries": len(parsed.entries),
        "name": parsed.name,
        "version": parsed.version,
        "mame_version": normalize_mame_version(parsed.version),
        "games_created": game_result.get("created", 0),
        "games_removed": game_result.get("removed", 0),
    }


def platforms_due_for_sync():
    """Managed platforms whose DAT has not been checked recently."""
    cutoff = timezone.now() - timedelta(
        hours=settings.PRESERVARR_DAT_SYNC_INTERVAL_HOURS
    )
    platforms = Platform.objects.managed().ordered()
    due = []
    for platform in platforms:
        dat_file = platform.dat_file
        if dat_file is None or dat_file.checked_at is None:
            due.append(platform)
        elif dat_file.checked_at <= cutoff:
            due.append(platform)
    return due
