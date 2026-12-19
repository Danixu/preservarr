"""Download, cache and parse DAT catalogues for managed platforms."""

from __future__ import annotations

import hashlib
import shutil
from datetime import timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.outbound import open_url, read_limited
from apps.dats.game_sync import sync_games_from_dat
from apps.dats.index import invalidate_dat_index
from apps.dats.models import DatFile, DatGame, DatMachine
from apps.dats.parsers import (
    ParsedDat,
    apply_variant_groups,
    parse_clone_list,
    parse_dat_file,
    resolve_variant_groups,
)
from apps.dats.sources import extra_sources_for, source_for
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


def _replace_entries(dat_file: DatFile, parsed: ParsedDat) -> None:
    store_machines = bool(
        parsed.is_mame or dat_file.source == DatFile.Source.MAME
    )
    dat_file.entries.all().delete()
    dat_file.machines.all().delete()
    machine_map: dict[str, DatMachine] = {}
    if store_machines and parsed.machines:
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
                    sourcefile=machine.sourcefile,
                )
                for machine in parsed.machines
            ],
            batch_size=1000,
        )
        machine_map = {
            machine.name: machine
            for machine in dat_file.machines.all()
        }
    entries = [
        DatGame(
            dat=dat_file,
            machine=machine_map.get(entry.name),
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
        for entry in parsed.entries
    ]
    DatGame.objects.bulk_create(entries, batch_size=1000)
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
    entries = list(dat_file.entries.all())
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

    try:
        response = _request(
            source.dat_url,
            "" if force else dat_file.etag,
            "" if force else dat_file.last_modified,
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
    if checksum == dat_file.checksum and storage.exists():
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

    temp_path = storage.with_suffix(".dat.tmp")
    try:
        temp_path.write_bytes(content)
        # Release the downloaded bytes before parsing the file incrementally.
        response["content"] = None
        del content
        parsed = parse_dat_file(temp_path)
    except Exception as exc:
        temp_path.unlink(missing_ok=True)
        result.update(status="error", error=f"Invalid DAT: {exc}")
        return result

    if include_clones:
        _sync_clone_list(platform, dat_file, source, force)
    apply_variant_groups(
        parsed.entries,
        _load_clone_mapping(platform, dat_file) if include_clones else {},
    )

    temp_path.replace(storage)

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


def sync_platform_dat(
    platform,
    force: bool = False,
    include_clones: bool = True,
) -> dict:
    """Synchronise every configured DAT for one platform."""
    primary_source = source_for(platform.slug)
    sources = []
    if primary_source is not None:
        sources.append(primary_source)
    sources.extend(extra_sources_for(platform.slug))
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

    with transaction.atomic():
        dat_file.name = parsed.name or path.stem
        dat_file.version = parsed.version
        dat_file.source = source
        dat_file.local_path = str(dat_storage_path(platform, dat_file))
        dat_file.checksum = checksum
        dat_file.entry_count = len(parsed.entries)
        dat_file.checked_at = timezone.now()
        dat_file.updated_at = timezone.now()
        if clone_content is not None:
            dat_file.clone_list_checksum = hashlib.sha256(
                clone_content
            ).hexdigest()
            dat_file.clone_list_updated_at = timezone.now()
        dat_file.save()
        _replace_entries(dat_file, parsed)
        sync_games_from_dat(platform, dat_file)

    _copy_file(path, dat_storage_path(platform, dat_file))
    if clone_content is not None:
        _save_file(
            clone_storage_path(platform, dat_file), clone_content
        )
        invalidate_dat_index(platform.pk)

    return {
        "platform": platform.name,
        "status": "imported",
        "entries": len(parsed.entries),
        "name": parsed.name,
        "version": parsed.version,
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
