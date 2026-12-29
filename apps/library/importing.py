"""Import downloaded files into the library using the platform format."""

from __future__ import annotations

import errno
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.utils.translation import gettext as _

from apps.dats.index import DatIndex
from apps.dats.mame_catalogue import arcade_set_definition
from apps.dats.mame_source import is_mame_platform
from apps.library.arcade import arcade_sample_set, arcade_short_name
from apps.library.discimages import CsoReader, DiscImageError
from apps.library.matching import TargetedGameMatcher, game_is_allowed
from apps.library.models import GameFile
from apps.library.naming import (
    destination_names,
)
from apps.library.naming import (
    safe_name as _safe_name,
)
from apps.library.packing import (
    PackingError,
    pack_7z,
    pack_chd,
    pack_cso,
    pack_zip,
    pack_zso,
)
from apps.library.services import (
    ensure_platform_root,
    index_library_files,
    platform_library_path,
)
from apps.library.streaming import (
    CHUNK_SIZE,
    IteratorReader,
    SevenZipMemberPayload,
    StreamingError,
    StreamPayload,
    ZipMemberPayload,
    open_payload_stream,
)
from apps.library.verification import DatVerifier, VerificationResult
from apps.platforms.formats import is_disc_image

ARCHIVES = {".zip", ".7z"}
DISC_SOURCE = {".cso", ".zso", ".chd"}


class ImportFailed(ValueError):
    """An import attempt produced no usable output."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = bool(retryable)


class ImportResult:
    def __init__(self):
        self.written: list[Path] = []
        self.skipped: list[Path] = []
        self.skipped_reasons: dict[Path, str] = {}
        self.errors: list[str] = []
        self.retryable = False
        self.warnings: list[str] = []
        self.playlists: list[Path] = []

    def add_error(self, message: str, *, retryable: bool = False) -> None:
        self.errors.append(message)
        if retryable:
            self.retryable = True

    def add_skipped(self, target: Path, reason: str = "") -> None:
        self.skipped.append(target)
        if reason:
            self.skipped_reasons[target] = reason

    def skip_reason(self, target: Path) -> str:
        return self.skipped_reasons.get(target, "")

    def as_dict(self) -> dict:
        return {
            "written": [str(path) for path in self.written],
            "skipped": [str(path) for path in self.skipped],
            "errors": self.errors,
            "warnings": self.warnings,
            "playlists": [str(path) for path in self.playlists],
        }


# Errors caused by configuration, limits or a file that is simply the wrong
# content will not heal on a later attempt. Everything else (missing files,
# truncated/corrupt archives, I/O errors) is treated as retryable.
_PERMANENT_IMPORT_ERROR_HINTS = (
    "exceeds the configured import size limit",
    "contains too many files for the import limit",
    "expands beyond the configured import size limit",
    "unsafe file path",
    "is not installed",
    "unsupported import format",
    "requires iso or cue sources",
    "supports iso and cue sources only",
    "unknown chd compression codec",
    "only work with cue",
    "31-bit offset limit",
    "not a cso/zso image",
    "requires the lz4 package",
    "has no track metadata",
)


def is_retryable_import_error(exc) -> bool:
    message = str(exc).casefold()
    return not any(
        hint in message for hint in _PERMANENT_IMPORT_ERROR_HINTS
    )


def _record_import_error(result: ImportResult, message: str, exc) -> None:
    result.add_error(
        message, retryable=is_retryable_import_error(exc)
    )


@dataclass(frozen=True, slots=True)
class _PlatformLookup:
    dat_index: DatIndex
    game_index: object
    verifier: object


class _DiscIsoPayload(StreamPayload):
    """An ISO generated block by block from a CSO/ZSO source."""

    def __init__(
        self, source: Path, name: str, size: int, *, max_bytes: int = 0
    ):
        super().__init__(name, size, max_bytes=max_bytes)
        self.source = source

    @contextmanager
    def open(self):
        with CsoReader(self.source) as reader:
            yield IteratorReader(reader.chunks(), self.max_bytes)


class ImportCache:
    """Per-batch cache of DAT and catalogue lookups keyed by platform.

    Folder imports already resolved the DAT entry and game by CRC, so they use
    the database-backed verifier and targeted matcher, which keep only a small
    bounded cache per platform. Standalone downloads also use the
    database-backed DAT index and targeted catalogue matcher instead of loading
    full platform tables.
    """

    def __init__(self, *, cache_size: int = 256):
        self._platforms: dict[int, _PlatformLookup] = {}
        self._verifiers: dict[int, DatVerifier] = {}
        self._matchers: dict[int, TargetedGameMatcher] = {}
        self._cache_size = cache_size

    def verifier(self, platform) -> DatVerifier:
        verifier = self._verifiers.get(platform.pk)
        if verifier is None:
            verifier = DatVerifier(
                platform, cache_size=self._cache_size
            )
            self._verifiers[platform.pk] = verifier
        return verifier

    def matcher(self, platform) -> TargetedGameMatcher:
        matcher = self._matchers.get(platform.pk)
        if matcher is None:
            matcher = TargetedGameMatcher(platform)
            self._matchers[platform.pk] = matcher
        return matcher

    def for_platform(self, platform) -> _PlatformLookup:
        cached = self._platforms.get(platform.pk)
        if cached is None:
            cached = _PlatformLookup(
                dat_index=DatIndex.for_platform(platform),
                game_index=self.matcher(platform),
                verifier=self.verifier(platform),
            )
            self._platforms[platform.pk] = cached
        return cached

    def game_index(self, platform):
        return self.for_platform(platform).game_index


def _match_index_payload(payload, dat_index: DatIndex, known_crc: str = ""):
    entry = dat_index.match_payload(payload.stem, known_crc)
    if entry is not None or known_crc:
        return entry
    checksum = 0
    with open_payload_stream(payload) as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            checksum = zlib.crc32(chunk, checksum)
    return dat_index.lookup_crc(f"{checksum & 0xFFFFFFFF:08X}")


def _import_limits() -> tuple[int, int]:
    return (
        int(getattr(settings, "PRESERVARR_MAX_IMPORT_BYTES", 0) or 0),
        int(getattr(settings, "PRESERVARR_MAX_ARCHIVE_MEMBERS", 5000)),
    )


def _allowed_payload(platform, path: Path) -> bool:
    extension = path.suffix.lower()
    allowed = {e.lower() for e in platform.extension_list}
    if not allowed:
        allowed = {".zip", ".7z"}
    return extension in allowed or extension in DISC_SOURCE


def _iter_zip_payloads(source: Path, platform, *, target: str | None = None):
    max_bytes, max_members = _import_limits()
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            non_dir = [info for info in infos if not info.is_dir()]
            single = len(non_dir) == 1
            members = []
            total_size = 0
            for info in infos:
                if info.is_dir() or not info.file_size:
                    continue
                if target is not None and info.filename != target:
                    continue
                name = Path(info.filename).name
                candidate = Path(name)
                if not _allowed_payload(platform, candidate):
                    continue
                members.append((info, name))
                total_size += info.file_size
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackingError(f"Could not inspect the ZIP archive: {exc}") from exc
    if max_members and len(members) > max_members:
        raise PackingError(
            "The archive contains too many files for the import limit."
        )
    if max_bytes and total_size > max_bytes:
        raise PackingError(
            "The archive expands beyond the configured import size limit."
        )
    for info, name in members:
        # Keep the original basename: it is used to match the ROM against
        # the DAT and the game. A prefix here would break that matching.
        yield ZipMemberPayload(
            source,
            info,
            _safe_name(name),
            max_bytes=max_bytes,
            single_member=single and info.filename == non_dir[0].filename,
        )


def _unsafe_archive_name(name: str) -> bool:
    normalized = str(name or "").replace("\\", "/")
    if not normalized:
        return True
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return True
    return any(part == ".." for part in Path(normalized).parts)


def _iter_7z_payloads(source: Path, platform, *, target: str | None = None):
    try:
        import py7zr
    except ImportError as exc:  # pragma: no cover
        raise PackingError("py7zr is not installed.") from exc
    max_bytes, max_members = _import_limits()
    try:
        with py7zr.SevenZipFile(source) as archive:
            names = archive.getnames()
            if any(_unsafe_archive_name(name) for name in names):
                raise PackingError(
                    "The 7z archive contains an unsafe file path and was "
                    "rejected."
                )
            infos = list(archive.list())
    except PackingError:
        raise
    except Exception as exc:  # noqa: BLE001 - py7zr raises several types
        raise PackingError(f"Could not inspect the 7z archive: {exc}") from exc
    non_dir = [entry for entry in infos if not entry.is_directory]
    single = len(non_dir) == 1
    entries = [
        entry
        for entry in infos
        if not entry.is_directory
        and not entry.is_symlink
        and _allowed_payload(
            platform, Path(entry.filename.replace("\\", "/"))
        )
        and (target is None or entry.filename == target)
    ]
    if max_members and len(entries) > max_members:
        raise PackingError(
            "The archive contains too many files for the import limit."
        )
    if max_bytes and sum(
        int(entry.uncompressed or 0) for entry in entries
    ) > max_bytes:
        raise PackingError(
            "The archive expands beyond the configured import size limit."
        )
    for entry in entries:
        name = _safe_name(
            Path(entry.filename.replace("\\", "/")).name
        )
        crc = (
            f"{entry.crc32 & 0xFFFFFFFF:08X}"
            if entry.crc32 is not None
            else ""
        )
        yield SevenZipMemberPayload(
            source,
            entry.filename,
            name,
            int(entry.uncompressed or 0),
            crc32=crc,
            max_bytes=max_bytes,
            single_member=(
                single and entry.filename == non_dir[0].filename
            ),
        )


ACTIVITY_HEARTBEAT_SECONDS = 10.0


def _chd_timeout() -> int:
    return max(
        60, int(getattr(settings, "PRESERVARR_CHD_TIMEOUT", 14400))
    )


@contextmanager
def _import_activity_heartbeat(activity):
    """Keep the import stall watchdog informed during long packing work."""
    if activity is None:
        yield
        return
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(ACTIVITY_HEARTBEAT_SECONDS):
            try:
                activity()
            except Exception:  # pragma: no cover - heartbeat must stay quiet
                pass

    thread = threading.Thread(
        target=beat,
        name="preservarr-import-activity",
        daemon=True,
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)


def _disc_payloads(source: Path, workspace, platform):
    max_bytes, _max_members = _import_limits()
    extension = source.suffix.lower()
    if extension in {".cso", ".zso"}:
        if extension == f".{platform.import_format_for(disc_image=True)}":
            yield source
            return
        with CsoReader(source) as reader:
            total_size = reader.total_size
        if max_bytes and total_size > max_bytes:
            raise PackingError(
                "The disc image exceeds the configured import size limit."
            )
        yield _DiscIsoPayload(
            source,
            f"{_safe_name(source.stem)}.iso",
            total_size,
            max_bytes=max_bytes,
        )
        return
    if extension == ".chd":
        if platform.import_format_for(disc_image=True) == "chd":
            yield source
            return
        executable = shutil.which("chdman")
        if not executable:
            raise PackingError("chdman is not installed to unpack CHD.")
        target = (
            _workspace_path(workspace)
            / f"{_safe_name(source.stem)}.iso"
        )
        import subprocess

        try:
            result = subprocess.run(
                [
                    executable,
                    "extractdvd",
                    "-i",
                    str(source),
                    "-o",
                    str(target),
                    "-f",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=_chd_timeout(),
            )
        except subprocess.TimeoutExpired as exc:
            raise PackingError(
                "chdman timed out while extracting the CHD."
            ) from exc
        except OSError as exc:
            raise PackingError(f"Could not run chdman: {exc}") from exc
        if result.returncode != 0 or not target.exists():
            message = (result.stderr or result.stdout).strip()
            raise PackingError(f"Could not extract CHD: {message}")
        if max_bytes and target.stat().st_size > max_bytes:
            raise PackingError(
                "The disc image exceeds the configured import size limit."
            )
        yield target


def _workspace_path(workspace):
    return workspace() if callable(workspace) else workspace


def _stream_to_path(payload, target: Path) -> None:
    with open_payload_stream(payload) as reader, target.open("wb") as writer:
        while True:
            chunk = reader.read(CHUNK_SIZE)
            if not chunk:
                break
            writer.write(chunk)


def _materialize_payload(payload, workspace: Path) -> Path:
    member_dir = Path(
        tempfile.mkdtemp(prefix="nested-", dir=workspace)
    )
    target = member_dir / _safe_name(payload.name)
    _stream_to_path(payload, target)
    return target


def _stage_payload(payload, workspace: Path) -> Path:
    member_dir = Path(tempfile.mkdtemp(prefix="stage-", dir=workspace))
    target = member_dir / _safe_name(payload.name)
    _stream_to_path(payload, target)
    return target


def _copy_payload(payload, target: Path) -> None:
    if isinstance(payload, Path):
        shutil.copy2(payload, target)
        return
    temp = target.with_name(f"{target.name}.part")
    try:
        _stream_to_path(payload, temp)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    os.replace(temp, target)


def _iter_payloads(
    source: Path,
    workspace,
    platform,
    *,
    target: str | None = None,
):
    if source.is_dir():
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            if path.name.startswith(".") or path.suffix.lower() == ".parts":
                continue
            yield from _iter_payloads(path, workspace, platform)
        return

    extension = source.suffix.lower()
    if extension == ".zip":
        nested = _iter_zip_payloads(source, platform, target=target)
    elif extension == ".7z":
        nested = _iter_7z_payloads(source, platform, target=target)
    elif extension in DISC_SOURCE:
        yield from _disc_payloads(source, workspace, platform)
        return
    elif _allowed_payload(platform, source):
        yield source
        return
    else:
        return

    if target is not None:
        yield from nested
        return

    for payload in nested:
        if payload.suffix.lower() in ARCHIVES:
            # A torrent may contain a ZIP/7z inside another archive. Only
            # nested containers need a temporary workspace file.
            materialized = _materialize_payload(
                payload, _workspace_path(workspace)
            )
            yield from _iter_payloads(materialized, workspace, platform)
        else:
            yield payload


def _destination(platform, payload: Path, entry, game=None):
    return destination_names(platform, payload, entry, game)


def _write_payload(
    payload,
    platform,
    destination_dir: Path,
    entry,
    result: ImportResult,
    mode: str = "copy",
    game=None,
    workspace=None,
    activity=None,
) -> None:
    max_bytes, _max_members = _import_limits()
    try:
        payload_size = payload.stat().st_size
    except OSError:
        payload_size = 0
    if max_bytes and payload_size > max_bytes:
        raise PackingError(
            "The file exceeds the configured import size limit."
        )
    stem, member = _destination(platform, payload, entry, game)
    disc_image = is_disc_image(payload.suffix)
    is_path = isinstance(payload, Path)

    # Hardlinks and moves keep the original file, so they cannot also apply
    # the platform's compression or disc conversion. They are only used for
    # plain files; disc descriptors and images keep the normal import path.
    if mode in {"hardlink", "move"} and not disc_image:
        target = destination_dir / f"{stem}{payload.suffix.lower()}"
        if target.exists():
            result.add_skipped(
                target, _("The destination file already exists.")
            )
            return
        if not is_path:
            # Archive members have no standalone source file to link or move;
            # stream the uncompressed member directly to the destination.
            _copy_payload(payload, target)
            result.written.append(target)
            return
        if mode == "hardlink":
            try:
                os.link(payload, target)
            except OSError as exc:
                reason = (
                    "different filesystem"
                    if exc.errno == errno.EXDEV
                    else str(exc)
                )
                shutil.copy2(payload, target)
                result.warnings.append(
                    _(
                        "%(file)s: hardlink not possible (%(reason)s); "
                        "copied instead."
                    )
                    % {"file": payload.name, "reason": reason}
                )
        else:
            shutil.move(str(payload), target)
        result.written.append(target)
        return
    if mode in {"hardlink", "move"} and disc_image:
        result.warnings.append(
            _(
                "%(file)s: %(mode)s is not supported for disc images; "
                "stored with the platform format instead."
            )
            % {"file": payload.name, "mode": mode}
        )

    level = (
        platform.disc_compression_level
        if disc_image
        else platform.compression_level
    )
    target = destination_dir / f"{stem}{platform.import_suffix_for(disc_image)}"
    if target.exists():
        result.add_skipped(
            target, _("The destination file already exists.")
        )
        return

    fmt = platform.import_format_for(disc_image)
    container = getattr(payload, "container_path", None)
    if (
        fmt in {"zip", "7z"}
        and container is not None
        and container.suffix.lower() == f".{fmt}"
        and payload.container_single_member
        and payload.member_name == member
        and container.name == target.name
    ):
        # The source archive already has the destination format, name and
        # single member; copying it avoids decompressing and recompressing.
        _copy_payload(container, target)
        result.written.append(target)
        return
    if fmt == "zip":
        with _import_activity_heartbeat(activity):
            result.written.append(pack_zip(payload, target, member, level))
    elif fmt == "7z":
        with _import_activity_heartbeat(activity):
            result.written.append(pack_7z(payload, target, member, level))
    elif fmt in {"cso", "zso"}:
        suffix = payload.suffix.lower()
        if suffix == f".{fmt}" and is_path:
            _copy_payload(payload, target)
            result.written.append(target)
        elif suffix == ".iso":
            packer = pack_cso if fmt == "cso" else pack_zso
            with _import_activity_heartbeat(activity):
                result.written.append(packer(payload, target, level))
        else:
            raise PackingError(
                f"{fmt.upper()} import requires an ISO source."
            )
    elif fmt == "chd":
        if payload.suffix.lower() == ".chd":
            _copy_payload(payload, target)
            result.written.append(target)
        elif payload.suffix.lower() in {".iso", ".cue"}:
            if is_path:
                with _import_activity_heartbeat(activity):
                    result.written.append(
                        pack_chd(
                            payload,
                            target,
                            platform.chd_codecs,
                            timeout=_chd_timeout(),
                        )
                    )
            else:
                # chdman requires a seekable input file, so only the CHD
                # conversion stages the streamed ISO inside the workspace.
                if workspace is None:
                    raise PackingError(
                        "A temporary workspace is required to create CHD."
                    )
                staged = _stage_payload(
                    payload, _workspace_path(workspace)
                )
                with _import_activity_heartbeat(activity):
                    result.written.append(
                        pack_chd(
                            staged,
                            target,
                            platform.chd_codecs,
                            timeout=_chd_timeout(),
                        )
                    )
        else:
            raise PackingError("CHD import requires ISO or CUE sources.")
    else:
        raise PackingError(f"Unsupported import format: {fmt}")


def _payload_belongs_to_game(
    payload: Path, entry, game, game_index
) -> bool:
    if entry is not None:
        if not getattr(entry, "selected", True):
            return False
        candidate = game_index.match_dat_entry(
            entry.name,
            getattr(entry, "variant_group", ""),
            selected=bool(getattr(entry, "selected", True)),
        )
        return candidate is not None and candidate.pk == game.pk
    candidate = game_index.match_loose_title(payload.stem)
    return candidate is not None and candidate.pk == game.pk


def _verify_payload(verifier, payload, extension: str):
    if isinstance(payload, StreamPayload):
        if hasattr(verifier, "verify_payload"):
            return verifier.verify_payload(payload, extension)
        crc = payload.crc32
        if not crc:
            checksum = 0
            with open_payload_stream(payload) as handle:
                for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
                    checksum = zlib.crc32(chunk, checksum)
            crc = f"{checksum & 0xFFFFFFFF:08X}"
        return VerificationResult(
            validation=GameFile.Validation.UNVERIFIED,
            crc32=crc.lower(),
            note="",
        )
    return verifier.verify(payload, extension)


def _arcade_expected_members(game) -> dict:
    definition = arcade_set_definition(game)
    if definition is None:
        return {}
    return {
        member.name: member
        for member in definition.members
        if not member.is_disk and not member.known_missing
    }


def _arcade_entry_for_member(
    platform, game, crc: str, filename: str, resolved_entry=None
):
    if resolved_entry is not None and (
        not getattr(resolved_entry, "name", "")
        or resolved_entry.name == game.short_name
    ):
        return resolved_entry
    from apps.dats.models import DatGame

    rows = DatGame.objects.filter(
        dat__platform=platform,
        name=game.short_name,
        is_disk=False,
    )
    if crc:
        crc_key = (crc or "").strip().upper()
        matches = list(rows.filter(crc=crc_key)[:20])
        if not matches and crc_key:
            matches = list(rows.filter(crc__iexact=crc_key)[:20])
        if matches:
            if filename:
                wanted = Path(filename).name.casefold()
                for match in matches:
                    if (match.rom_name or "").casefold() == wanted:
                        return match
            return matches[0]
    if filename:
        rom_name = Path(filename).name
        entry = rows.filter(rom_name=rom_name).first()
        if entry is not None:
            return entry
        return rows.filter(rom_name__iexact=rom_name).first()
    return None


@contextmanager
def _open_arcade_payload(payload):
    if isinstance(payload, Path):
        with payload.open("rb") as handle:
            yield handle
    else:
        with payload.open() as handle:
            yield handle


def _arcade_zip_selected_payload(source: Path, target_name: str):
    """Open one selected member of an Arcade wrapper ZIP as a stream."""
    if not target_name:
        return []
    max_bytes, _max_members = _import_limits()
    try:
        with zipfile.ZipFile(source) as archive:
            infos = [
                info
                for info in archive.infolist()
                if not info.is_dir()
                and (
                    info.filename == target_name
                    or Path(info.filename).name == Path(target_name).name
                )
            ]
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackingError(f"Could not inspect the ZIP archive: {exc}") from exc
    if not infos:
        return []
    info = infos[0]
    return [
        ZipMemberPayload(
            source,
            info,
            Path(info.filename).name,
            max_bytes=max_bytes,
            single_member=len(infos) == 1,
        )
    ]


def _arcade_valid_zip_members(source: Path, expected_members: dict):
    """Yield readable members of a partial ZIP that match expected hashes."""
    max_bytes, _max_members = _import_limits()
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackingError(f"Could not inspect the ZIP archive: {exc}") from exc
    seen: set[str] = set()
    for info in infos:
        if info.is_dir() or not info.file_size:
            continue
        expected = expected_members.get(info.filename)
        if expected is None or info.filename in seen:
            continue
        if expected.size is not None and info.file_size != expected.size:
            continue
        crc = f"{info.CRC & 0xFFFFFFFF:08X}"
        if expected.crc and crc.upper() != expected.crc.upper():
            continue
        seen.add(info.filename)
        yield ZipMemberPayload(
            source,
            info,
            expected.name,
            max_bytes=max_bytes,
            single_member=False,
        )


def _arcade_member_is_present(archive, expected, member_name: str) -> bool:
    try:
        info = archive.getinfo(member_name)
    except KeyError:
        return False
    if info.is_dir():
        return False
    if expected is not None:
        if expected.size is not None and info.file_size != expected.size:
            return False
        crc = f"{info.CRC & 0xFFFFFFFF:08X}"
        if expected.crc and crc.upper() != expected.crc.upper():
            return False
    return True


def _write_arcade_member(output, member_name: str, payload) -> None:
    new_info = zipfile.ZipInfo(
        member_name, date_time=time.localtime()[:6]
    )
    new_info.compress_type = zipfile.ZIP_DEFLATED
    new_info.external_attr = 0o600 << 16
    with _open_arcade_payload(payload) as reader, output.open(
        new_info, "w"
    ) as writer:
        shutil.copyfileobj(reader, writer, length=CHUNK_SIZE)


def _arcade_merge_members(
    destination: Path,
    members,
    level: int,
) -> set[str]:
    """Insert/replace members in ``destination`` in one archive update."""
    unique = {}
    for member_name, payload, expected in members:
        unique[member_name] = (payload, expected)
    if not unique:
        return set()
    from apps.core.models import AppSetting

    temp = destination.with_name(f"{destination.name}.part")
    written: set[str] = set()
    compresslevel = max(0, min(9, level))
    try:
        if not destination.exists():
            with zipfile.ZipFile(
                temp,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=compresslevel,
            ) as output:
                for member_name, (payload, _expected) in unique.items():
                    _write_arcade_member(output, member_name, payload)
                    written.add(member_name)
            os.replace(temp, destination)
            return written
        with zipfile.ZipFile(destination) as current:
            candidates = [
                (member_name, payload, expected)
                for member_name, (payload, expected) in unique.items()
                if not _arcade_member_is_present(
                    current, expected, member_name
                )
            ]
            if not candidates:
                return set()
            existing_names = {
                info.filename for info in current.infolist()
            }
            has_replacement = any(
                member_name in existing_names
                for member_name, _payload, _expected in candidates
            )
            recompress = AppSetting.get_solo().recompress_zip_on_add
            if not has_replacement and not recompress:
                shutil.copy2(destination, temp)
                with zipfile.ZipFile(
                    temp,
                    "a",
                    compression=zipfile.ZIP_DEFLATED,
                    compresslevel=compresslevel,
                ) as output:
                    for member_name, payload, _expected in candidates:
                        _write_arcade_member(output, member_name, payload)
                        written.add(member_name)
            else:
                replaced_names = {
                    member_name
                    for member_name, _payload, _expected in candidates
                }
                with zipfile.ZipFile(
                    temp,
                    "w",
                    compression=zipfile.ZIP_DEFLATED,
                    compresslevel=compresslevel,
                ) as output:
                    for info in current.infolist():
                        if info.is_dir() or info.filename in replaced_names:
                            continue
                        copied = zipfile.ZipInfo(
                            info.filename, date_time=info.date_time
                        )
                        copied.compress_type = info.compress_type
                        copied.external_attr = info.external_attr
                        copied.extra = info.extra
                        copied.comment = info.comment
                        with current.open(info) as reader, output.open(
                            copied, "w"
                        ) as writer:
                            shutil.copyfileobj(
                                reader, writer, length=CHUNK_SIZE
                            )
                    for member_name, payload, _expected in candidates:
                        _write_arcade_member(output, member_name, payload)
                        written.add(member_name)
        os.replace(temp, destination)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        if isinstance(exc, PackingError):
            raise
        raise PackingError(str(exc)) from exc
    return written


def _arcade_merge_member(
    destination: Path,
    member_name: str,
    payload,
    level: int,
    expected=None,
) -> bool:
    """Insert/replace one member in ``destination``."""
    return bool(
        _arcade_merge_members(
            destination,
            [(member_name, payload, expected)],
            level,
        )
    )


def _arcade_archive_is_valid(verifier, destination: Path, short_name: str) -> bool:
    try:
        result = verifier.verify(
            destination, ".zip", short_name=short_name
        )
    except TypeError:
        result = verifier.verify(destination, ".zip")
    return result.validation == GameFile.Validation.VALID


def _install_arcade_archive(
    source: Path,
    destination: Path,
    verifier,
    short_name: str,
    mode: str,
    result: ImportResult,
) -> None:
    """Install a complete set archive under ``<short_name>.zip`` unchanged."""
    try:
        same_file = (
            destination.exists()
            and os.path.samefile(source, destination)
        )
    except OSError:
        same_file = False
    if same_file:
        result.add_skipped(
            destination, _("The destination file already exists.")
        )
        return
    if destination.exists() and _arcade_archive_is_valid(
        verifier, destination, short_name
    ):
        result.add_skipped(
            destination, _("The destination file already exists.")
        )
        return
    temp = destination.with_name(f"{destination.name}.part")
    try:
        if mode == "move":
            shutil.move(str(source), str(temp))
        elif mode == "hardlink":
            try:
                os.link(source, temp)
            except OSError as exc:
                reason = (
                    "different filesystem"
                    if exc.errno == errno.EXDEV
                    else str(exc)
                )
                shutil.copy2(source, temp)
                result.warnings.append(
                    _(
                        "%(file)s: hardlink not possible (%(reason)s); "
                        "copied instead."
                    )
                    % {"file": source.name, "reason": reason}
                )
        else:
            shutil.copy2(source, temp)
        os.replace(temp, destination)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    result.written.append(destination)


def _arcade_payload_crc_size(payload, fallback_crc: str = ""):
    crc = (getattr(payload, "crc32", "") or fallback_crc or "").strip().upper()
    try:
        size = int(payload.size)
    except (AttributeError, TypeError, ValueError):
        size = int(payload.stat().st_size)
    return crc, size


def _arcade_member_for_payload(
    payload,
    expected_members: dict,
    platform,
    game,
    *,
    fallback_crc: str = "",
    resolved_entry=None,
):
    payload_name = Path(
        str(getattr(payload, "name", "")).replace("\\", "/")
    ).name
    crc, size = _arcade_payload_crc_size(payload, fallback_crc)
    expected = expected_members.get(payload_name)
    if expected is not None:
        size_matches = expected.size is None or expected.size == size
        crc_matches = not expected.crc or expected.crc.upper() == crc
        if size_matches and crc_matches:
            return payload_name, None, expected

    entry = _arcade_entry_for_member(
        platform,
        game,
        crc,
        payload_name,
        resolved_entry=resolved_entry,
    )
    if entry is not None:
        entry_name = (getattr(entry, "name", "") or "").strip()
        if entry_name and entry_name != game.short_name:
            entry = None
    if entry is None:
        return None
    member_name = (
        (getattr(entry, "rom_name", "") or "").strip() or payload_name
    )
    expected = expected_members.get(member_name)
    if expected is None:
        return None
    return member_name, entry, expected


def _install_arcade_chd(
    source: Path,
    destination: Path,
    verifier,
    short_name: str,
    mode: str,
    result: ImportResult,
) -> None:
    """Install one verified MAME CHD at ``<short_name>/<disk>.chd``."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        same_file = (
            destination.exists()
            and os.path.samefile(source, destination)
        )
    except OSError:
        same_file = False
    if same_file:
        result.add_skipped(
            destination, _("The destination file already exists.")
        )
        return
    if destination.exists():
        try:
            existing = verifier.verify(
                destination, ".chd", short_name=short_name
            )
        except TypeError:
            existing = verifier.verify(destination, ".chd")
        if existing.validation == GameFile.Validation.VALID:
            result.add_skipped(
                destination, _("The destination file already exists.")
            )
            return
    temp = destination.with_name(f"{destination.name}.part")
    try:
        if mode == "move":
            shutil.move(str(source), str(temp))
        elif mode == "hardlink":
            try:
                os.link(source, temp)
            except OSError as exc:
                reason = (
                    "different filesystem"
                    if exc.errno == errno.EXDEV
                    else str(exc)
                )
                shutil.copy2(source, temp)
                result.warnings.append(
                    _(
                        "%(file)s: hardlink not possible (%(reason)s); "
                        "copied instead."
                    )
                    % {"file": source.name, "reason": reason}
                )
        else:
            shutil.copy2(source, temp)
        os.replace(temp, destination)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    result.written.append(destination)


def _install_arcade_sample_pack(
    source: Path,
    destination: Path,
    verifier,
    sample_set: str,
    mode: str,
    result: ImportResult,
) -> None:
    """Install a verified MAME sample ZIP at ``samples/<sample_set>.zip``."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        same_file = (
            destination.exists()
            and os.path.samefile(source, destination)
        )
    except OSError:
        same_file = False
    if same_file:
        result.add_skipped(
            destination, _("The destination file already exists.")
        )
        return
    if destination.exists():
        existing = verifier.inspect_arcade_sample(
            destination, sample_set=sample_set
        )
        if existing.validation == GameFile.Validation.VALID:
            result.add_skipped(
                destination, _("The destination file already exists.")
            )
            return
    temp = destination.with_name(f"{destination.name}.part")
    try:
        if mode == "move":
            shutil.move(str(source), str(temp))
        elif mode == "hardlink":
            try:
                os.link(source, temp)
            except OSError as exc:
                reason = (
                    "different filesystem"
                    if exc.errno == errno.EXDEV
                    else str(exc)
                )
                shutil.copy2(source, temp)
                result.warnings.append(
                    _(
                        "%(file)s: hardlink not possible (%(reason)s); "
                        "copied instead."
                    )
                    % {"file": source.name, "reason": reason}
                )
        else:
            shutil.copy2(source, temp)
        os.replace(temp, destination)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    result.written.append(destination)


def _import_arcade_member(
    payload,
    *,
    platform,
    game,
    destination: Path,
    expected_members: dict,
    verifier,
    lookup,
    resolved_entry,
    mode: str,
    result: ImportResult,
) -> None:
    verification = _verify_payload(verifier, payload, payload.suffix)
    if verification.validation == GameFile.Validation.INVALID:
        result.add_error(
            f"{payload.name}: "
            f"{verification.note or 'CRC does not match the DAT.'}"
        )
        return
    resolved = _arcade_member_for_payload(
        payload,
        expected_members,
        platform,
        game,
        fallback_crc=verification.crc32,
        resolved_entry=resolved_entry,
    )
    if resolved is None:
        result.add_error(
            f"{payload.name}: the ROM is not part of the {game.short_name} "
            "set definition."
        )
        return
    member_name, _entry, expected = resolved
    changed = _arcade_merge_member(
        destination,
        member_name,
        payload,
        platform.compression_level,
        expected=expected,
    )
    if changed:
        result.written.append(destination)
        if mode == "move" and isinstance(payload, Path):
            payload.unlink(missing_ok=True)
    else:
        result.add_skipped(
            destination, _("The ROM member already exists in the set.")
        )


def _import_arcade_source(
    source: Path,
    game,
    *,
    platform,
    mode: str,
    cache: ImportCache,
    resolved_entry,
    selected_payload,
    result: ImportResult,
) -> None:
    destination_dir = platform_library_path(platform)
    destination_dir.mkdir(parents=True, exist_ok=True)
    short_name = arcade_short_name(game)
    if not short_name:
        result.add_error(
            f"{source.name}: the Arcade game has no short name."
        )
        return
    definition = arcade_set_definition(game)
    archive_short = (
        (definition.archive_machine or short_name).strip()
        if definition is not None and definition.layout == "merged"
        else short_name
    )
    destination = destination_dir / f"{archive_short}.zip"
    verifier = cache.verifier(platform)
    suffix = source.suffix.lower()
    if suffix == ".zip" and selected_payload is None:
        sample_set, sample_names = arcade_sample_set(game)
        if sample_names:
            sample_verification = verifier.inspect_arcade_sample(
                source, sample_set=sample_set
            )
            if sample_verification.validation == GameFile.Validation.VALID:
                sample_destination = (
                    destination_dir / "samples" / f"{sample_set}.zip"
                )
                try:
                    _install_arcade_sample_pack(
                        source,
                        sample_destination,
                        verifier,
                        sample_set,
                        mode,
                        result,
                    )
                except (
                    PackingError,
                    StreamingError,
                    OSError,
                    ValueError,
                ) as exc:
                    _record_import_error(
                        result, f"{source.name}: {exc}", exc
                    )
                return
    if suffix == ".chd":
        try:
            verification = verifier.verify(
                source, ".chd", short_name=short_name
            )
            if not getattr(verification, "arcade_set", False):
                result.add_error(
                    f"{source.name}: no MAME disk definition was found."
                )
                return
            if verification.validation != GameFile.Validation.VALID:
                result.add_error(
                    f"{source.name}: "
                    f"{verification.note or 'CHD does not match the pinned MAME DAT.'}"
                )
                return
            member = (
                verification.members[0]
                if verification.members
                else None
            )
            disk_name = (
                (member.name if member is not None else "").strip()
                or source.stem
            )
            disk_destination = (
                destination_dir / archive_short / f"{disk_name}.chd"
            )
            _install_arcade_chd(
                source,
                disk_destination,
                verifier,
                archive_short,
                mode,
                result,
            )
        except (
            PackingError,
            DiscImageError,
            StreamingError,
            OSError,
            ValueError,
        ) as exc:
            _record_import_error(result, f"{source.name}: {exc}", exc)
        return
    expected_members = _arcade_expected_members(game)
    if not expected_members:
        result.add_error(
            f"{source.name}: no MAME set definition is available for "
            f"{archive_short}."
        )
        return
    lookup = None if resolved_entry is not None else cache.for_platform(platform)
    try:
        if selected_payload is not None:
            target_name = getattr(selected_payload, "name", "")
            if suffix == ".zip":
                payloads = _arcade_zip_selected_payload(source, target_name)
            elif source.is_file() and suffix not in ARCHIVES:
                payloads = [source]
            else:
                payloads = []
            for payload in payloads:
                _import_arcade_member(
                    payload,
                    platform=platform,
                    game=game,
                    destination=destination,
                    expected_members=expected_members,
                    verifier=verifier,
                    lookup=lookup,
                    resolved_entry=resolved_entry,
                    mode=mode,
                    result=result,
                )
            return
        if suffix == ".zip":
            verification, _payloads = verifier.inspect(
                source, ".zip", short_name=short_name
            )
            if (
                getattr(verification, "arcade_set", False)
                and verification.validation == GameFile.Validation.VALID
            ):
                _install_arcade_archive(
                    source,
                    destination,
                    verifier,
                    archive_short,
                    mode,
                    result,
                )
                return
            members = []
            for payload in _arcade_valid_zip_members(
                source, expected_members
            ):
                resolved = _arcade_member_for_payload(
                    payload,
                    expected_members,
                    platform,
                    game,
                    fallback_crc=payload.crc32,
                )
                if resolved is None:
                    continue
                member_name, _entry, expected = resolved
                members.append((member_name, payload, expected))
            changed = bool(
                _arcade_merge_members(
                    destination, members, platform.compression_level
                )
            )
            if changed:
                result.written.append(destination)
                if mode == "move" and source != destination:
                    source.unlink(missing_ok=True)
            else:
                result.add_error(
                    f"{source.name}: "
                    f"{verification.note or 'No valid MAME set members found.'}"
                )
            return
        if source.is_file():
            _import_arcade_member(
                source,
                platform=platform,
                game=game,
                destination=destination,
                expected_members=expected_members,
                verifier=verifier,
                lookup=lookup,
                resolved_entry=resolved_entry,
                mode=mode,
                result=result,
            )
            return
        result.add_error(
            f"{source.name}: Arcade sets must be imported from a ZIP "
            "archive or loose ROM files."
        )
    except (
        PackingError,
        DiscImageError,
        StreamingError,
        OSError,
        ValueError,
        zipfile.BadZipFile,
    ) as exc:
        _record_import_error(result, f"{source.name}: {exc}", exc)


def _normalize_zip_member(name: str) -> str:
    normalized = str(name or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.strip("/").casefold()


def _package_expected_entries(platform, entry):
    from apps.dats.models import DatGame

    if entry is None or not getattr(entry, "name", ""):
        return []
    queryset = DatGame.objects.filter(
        dat__platform=platform,
        name=entry.name,
        selected=True,
    )
    dat_id = getattr(entry, "dat_id", None)
    if dat_id:
        queryset = queryset.filter(dat_id=dat_id)
    return list(queryset.values_list("rom_name", "size", "crc"))


def _zip_has_multiple_files(source: Path) -> bool:
    try:
        with zipfile.ZipFile(source) as archive:
            count = 0
            for info in archive.infolist():
                if info.is_dir():
                    continue
                count += 1
                if count > 1:
                    return True
    except (OSError, zipfile.BadZipFile):
        return False
    return False


def _first_zipped_game_entry(
    source,
    game,
    platform,
    verifier,
    game_index,
    lookup,
    restrict_to_game,
    get_workspace,
):
    for candidate in _iter_payloads(
        source, get_workspace, platform
    ):
        if not candidate.exists():
            continue
        verification = _verify_payload(
            verifier, candidate, candidate.suffix
        )
        if verification.validation == GameFile.Validation.INVALID:
            continue
        if getattr(verification, "catalogue_excluded", False):
            continue
        entry = _match_index_payload(
            candidate, lookup.dat_index, known_crc=verification.crc32
        )
        if restrict_to_game and not _payload_belongs_to_game(
            candidate, entry, game, game_index
        ):
            continue
        if entry is not None:
            return entry
    return None


def _import_zipped_package(
    source: Path,
    game,
    platform,
    entry,
    destination_dir: Path,
    result: ImportResult,
    *,
    mode: str = "copy",
    activity=None,
) -> bool:
    """Import all expected files of a multi-file ZIP package in one batch."""
    if source.suffix.lower() != ".zip":
        return False
    if platform.import_format_for(False) != "zip":
        return False
    expected_rows = _package_expected_entries(platform, entry)
    if len(expected_rows) <= 1:
        return False

    package_entry = SimpleNamespace(
        name=entry.name, rom_name=entry.name
    )
    stem, _member = _destination(
        platform, source, package_entry, game
    )
    target = destination_dir / f"{stem}{platform.import_suffix_for(False)}"
    if target.exists():
        result.add_skipped(
            target, _("The destination file already exists.")
        )
        return True

    expected = [
        [_normalize_zip_member(rom_name), size, (crc or "").upper(), False]
        for rom_name, size, crc in expected_rows
        if rom_name
    ]
    if not expected:
        return False
    try:
        with zipfile.ZipFile(source) as archive:
            infos = [
                info for info in archive.infolist() if not info.is_dir()
            ]
    except (OSError, zipfile.BadZipFile) as exc:
        raise PackingError(
            f"Could not inspect the ZIP archive: {exc}"
        ) from exc
    max_bytes, max_members = _import_limits()
    if max_members and len(infos) > max_members:
        raise PackingError(
            "The archive contains too many files for the import limit."
        )
    if max_bytes and sum(info.file_size for info in infos) > max_bytes:
        raise PackingError(
            "The archive expands beyond the configured import size limit."
        )

    selected = []
    extras = []
    for info in infos:
        key = _normalize_zip_member(info.filename)
        crc = f"{info.CRC & 0xFFFFFFFF:08X}"
        matched = False
        for item in expected:
            exp_name, exp_size, exp_crc, already = item
            if already or exp_name != key:
                continue
            if exp_size is not None and int(exp_size) != info.file_size:
                continue
            if exp_crc and exp_crc != "00000000" and exp_crc != crc:
                continue
            item[3] = True
            matched = True
            break
        if matched:
            selected.append(info)
        else:
            extras.append(info.filename)

    if extras:
        result.warnings.append(
            _(
                "Ignored %(count)s unexpected file(s) from %(name)s."
            )
            % {"count": len(extras), "name": source.name}
        )
    if not selected:
        result.add_error(
            f"{source.name}: no expected package files were found."
        )
        return True

    exact = (
        not extras
        and len(selected) == len(infos)
        and len(expected) == len(selected)
        and all(item[3] for item in expected)
    )
    if exact:
        temp = target.with_name(target.name + ".part")
        try:
            with _import_activity_heartbeat(activity):
                shutil.copy2(source, temp)
            os.replace(temp, target)
        except OSError as exc:
            temp.unlink(missing_ok=True)
            raise PackingError(str(exc)) from exc
        result.written.append(target)
        return True

    temp = target.with_name(target.name + ".part")
    level = max(0, min(9, platform.compression_level))
    try:
        with _import_activity_heartbeat(activity):
            with zipfile.ZipFile(source) as src, zipfile.ZipFile(
                temp,
                "w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=level,
            ) as dst:
                for info in selected:
                    copied = zipfile.ZipInfo(
                        info.filename, date_time=info.date_time
                    )
                    copied.compress_type = zipfile.ZIP_DEFLATED
                    copied.external_attr = getattr(
                        info, "external_attr", 0o600 << 16
                    )
                    copied.create_system = getattr(info, "create_system", 3)
                    with src.open(info) as reader, dst.open(
                        copied, "w"
                    ) as writer:
                        shutil.copyfileobj(
                            reader, writer, length=CHUNK_SIZE
                        )
        os.replace(temp, target)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    result.written.append(target)
    return True


def import_source(
    source: Path,
    game,
    *,
    platform=None,
    restrict_to_game: bool = True,
    scan: bool = True,
    mode: str = "copy",
    cache: ImportCache | None = None,
    resolved_entry=None,
    selected_payload=None,
    activity=None,
) -> ImportResult:
    """Import one downloaded file or directory into the library.

    ``mode`` can be ``copy`` (normal, compressed per platform settings),
    ``move`` (move the original file, no re-compression) or ``hardlink``
    (link the original file when source and destination share a filesystem,
    falling back to a copy with a warning otherwise).
    """
    result = ImportResult()
    platform = platform or game.platform
    if not game_is_allowed(platform, game):
        result.add_skipped(
            Path(source),
            _("The game is excluded by the active catalogue filters."),
        )
        return result
    destination_dir = platform_library_path(platform)
    destination_dir.mkdir(parents=True, exist_ok=True)
    if cache is None:
        cache = ImportCache()
    if resolved_entry is not None:
        # The folder importer already matched the DAT entry and game by CRC:
        # verify against the targeted indexes and avoid loading the platform.
        verifier = cache.verifier(platform)
        game_index = cache.matcher(platform)
        lookup = None
    else:
        lookup = cache.for_platform(platform)
        game_index = lookup.game_index
        verifier = lookup.verifier

    workspace: Path | None = None

    def get_workspace() -> Path:
        nonlocal workspace
        if workspace is None:
            workspace = Path(
                tempfile.mkdtemp(
                    prefix="preservarr-import-", dir=settings.DATA_DIR
                )
            )
        return workspace

    target = (
        getattr(selected_payload, "name", None)
        if selected_payload is not None
        else None
    )
    try:
        if is_mame_platform(platform):
            _import_arcade_source(
                source,
                game,
                platform=platform,
                mode=mode,
                cache=cache,
                resolved_entry=resolved_entry,
                selected_payload=selected_payload,
                result=result,
            )
        else:
            batch_handled = False
            if (
                source.suffix.lower() == ".zip"
                and platform.import_format_for(False) == "zip"
            ):
                package_entry = resolved_entry
                if (
                    package_entry is None
                    and _zip_has_multiple_files(source)
                ):
                    package_entry = _first_zipped_game_entry(
                        source,
                        game,
                        platform,
                        verifier,
                        game_index,
                        lookup,
                        restrict_to_game,
                        get_workspace,
                    )
                if package_entry is not None:
                    try:
                        batch_handled = _import_zipped_package(
                            source,
                            game,
                            platform,
                            package_entry,
                            destination_dir,
                            result,
                            mode=mode,
                            activity=activity,
                        )
                    except (
                        PackingError,
                        DiscImageError,
                        StreamingError,
                        OSError,
                        ValueError,
                    ) as exc:
                        _record_import_error(
                            result, f"{source.name}: {exc}", exc
                        )
                        batch_handled = True
            try:
                payloads = (
                    []
                    if batch_handled
                    else _iter_payloads(
                        source, get_workspace, platform, target=target
                    )
                )
                for payload in payloads:
                    if not payload.exists():
                        continue
                    try:
                        verification = _verify_payload(
                            verifier, payload, payload.suffix
                        )
                        if verification.validation == GameFile.Validation.INVALID:
                            result.add_error(
                                f"{payload.name}: "
                                f"{verification.note or 'CRC does not match the DAT.'}"
                            )
                            continue
                        if getattr(
                            verification, "catalogue_excluded", False
                        ):
                            result.add_skipped(
                                Path(source),
                                _(
                                    "The DAT entry is excluded by the active "
                                    "catalogue filters."
                                ),
                            )
                            continue
                        if resolved_entry is not None:
                            entry = resolved_entry
                        else:
                            entry = _match_index_payload(
                                payload,
                                lookup.dat_index,
                                known_crc=verification.crc32,
                            )
                        if restrict_to_game and not _payload_belongs_to_game(
                            payload, entry, game, game_index
                        ):
                            continue
                        _write_payload(
                            payload,
                            platform,
                            destination_dir,
                            entry,
                            result,
                            mode=mode,
                            game=game,
                            workspace=get_workspace,
                            activity=activity,
                        )
                    except (
                        PackingError,
                        DiscImageError,
                        StreamingError,
                        OSError,
                        ValueError,
                    ) as exc:
                        _record_import_error(
                            result, f"{payload.name}: {exc}", exc
                        )
            except (
                PackingError,
                DiscImageError,
                StreamingError,
                OSError,
                ValueError,
            ) as exc:
                _record_import_error(
                    result, f"{source.name}: {exc}", exc
                )
    finally:
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)

    if result.written and scan:
        root = ensure_platform_root(platform)
        index_library_files(
            root,
            result.written,
            compute_hashes=True,
            fetch_covers=False,
            verifier=verifier,
            game_index=game_index,
        )
        from apps.library.sets import ensure_playlist

        playlist, warning = ensure_playlist(game)
        if playlist is not None:
            result.playlists.append(playlist)
        if warning:
            result.warnings.append(warning)
    return result


__all__ = [
    "ImportCache",
    "ImportFailed",
    "ImportResult",
    "import_source",
    "is_retryable_import_error",
]
