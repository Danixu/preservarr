"""Import downloaded files into the library using the platform format."""

from __future__ import annotations

import errno
import os
import re
import shutil
import tempfile
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils.translation import gettext as _

from apps.dats.models import DatGame
from apps.games.titles import normalize_dat_title, normalize_loose_title
from apps.library.discimages import CsoReader, DiscImageError
from apps.library.matching import TargetedGameMatcher, build_game_index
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


class ImportResult:
    def __init__(self):
        self.written: list[Path] = []
        self.skipped: list[Path] = []
        self.skipped_reasons: dict[Path, str] = {}
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.playlists: list[Path] = []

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


@dataclass(frozen=True, slots=True)
class _DatLookupEntry:
    name: str
    rom_name: str
    variant_group: str


def _dat_lookup(platform):
    dat_files = list(platform.dat_files.all())
    by_full = {}
    by_name = {}
    by_loose = {}
    by_crc = {}
    if not dat_files:
        return by_full, by_name, by_loose, by_crc
    rows = DatGame.objects.filter(dat__in=dat_files).values_list(
        "name", "rom_name", "variant_group", "crc"
    )
    for name, rom_name, variant_group, crc in rows.iterator():
        entry = _DatLookupEntry(name, rom_name, variant_group)
        stem = Path(rom_name or name).stem
        by_full.setdefault(_full_key(stem), entry)
        by_name.setdefault(normalize_dat_title(stem), entry)
        loose_key = normalize_loose_title(stem)
        if loose_key in by_loose and by_loose[loose_key] is not entry:
            by_loose[loose_key] = None
        else:
            by_loose.setdefault(loose_key, entry)
        if crc:
            by_crc.setdefault(crc.upper(), entry)
    return by_full, by_name, by_loose, by_crc


@dataclass(frozen=True, slots=True)
class _PlatformLookup:
    by_full: dict
    by_name: dict
    by_loose: dict
    by_crc: dict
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
    the lazy verifier and targeted matcher, which keep only a small bounded
    cache per platform. Standalone downloads without a prior CRC search fall
    back to the full per-platform lookup built by ``for_platform``.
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
                platform, lazy=True, cache_size=self._cache_size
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
            by_full, by_name, by_loose, by_crc = _dat_lookup(platform)
            verifier_by_crc = {
                crc: (entry.name, entry.variant_group)
                for crc, entry in by_crc.items()
            }
            cached = _PlatformLookup(
                by_full=by_full,
                by_name=by_name,
                by_loose=by_loose,
                by_crc=by_crc,
                game_index=build_game_index(platform),
                verifier=DatVerifier(platform, by_crc=verifier_by_crc),
            )
            self._platforms[platform.pk] = cached
        return cached

    def game_index(self, platform):
        return self.for_platform(platform).game_index


def _full_key(value: str) -> str:
    """Case/punctuation-insensitive key that keeps disc and version tags."""
    return " ".join(
        re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).split()
    )


def _match_entry(
    payload: Path, by_full, by_name, by_loose, by_crc, known_crc: str = ""
):
    # Disc and side tags must survive this first pass, otherwise every disc
    # would resolve to the first DAT entry with the same base title.
    entry = by_full.get(_full_key(payload.stem))
    if entry is not None:
        return entry
    entry = by_name.get(normalize_dat_title(payload.stem))
    if entry is not None:
        return entry
    # A loose name match is only trusted when it is unambiguous. Titles such
    # as "(Namco)" and "(Tengen)" differ only in their tags, so collapsing
    # them would attribute one ROM to the wrong game.
    entry = by_loose.get(normalize_loose_title(payload.stem))
    if entry is not None:
        return entry
    # Fall back to a CRC match for releases whose filename changed. Reuse the
    # CRC already calculated during verification when it is available instead
    # of reading the payload a second time.
    if known_crc:
        return by_crc.get(known_crc.strip().upper())
    checksum = 0
    with open_payload_stream(payload) as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            checksum = zlib.crc32(chunk, checksum)
    return by_crc.get(f"{checksum & 0xFFFFFFFF:08X}")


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
                timeout=1800,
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
        result.written.append(pack_zip(payload, target, member, level))
    elif fmt == "7z":
        result.written.append(pack_7z(payload, target, member, level))
    elif fmt in {"cso", "zso"}:
        suffix = payload.suffix.lower()
        if suffix == f".{fmt}" and is_path:
            _copy_payload(payload, target)
            result.written.append(target)
        elif suffix == ".iso":
            packer = pack_cso if fmt == "cso" else pack_zso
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
                result.written.append(
                    pack_chd(payload, target, platform.chd_codecs)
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
                result.written.append(
                    pack_chd(staged, target, platform.chd_codecs)
                )
        else:
            raise PackingError("CHD import requires ISO or CUE sources.")
    else:
        raise PackingError(f"Unsupported import format: {fmt}")


def _payload_belongs_to_game(
    payload: Path, entry, game, game_index
) -> bool:
    if entry is not None:
        candidate = game_index.match_dat_entry(
            entry.name, getattr(entry, "variant_group", "")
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
) -> ImportResult:
    """Import one downloaded file or directory into the library.

    ``mode`` can be ``copy`` (normal, compressed per platform settings),
    ``move`` (move the original file, no re-compression) or ``hardlink``
    (link the original file when source and destination share a filesystem,
    falling back to a copy with a warning otherwise).
    """
    result = ImportResult()
    platform = platform or game.platform
    destination_dir = platform_library_path(platform)
    destination_dir.mkdir(parents=True, exist_ok=True)
    if cache is None:
        cache = ImportCache()
    if resolved_entry is not None:
        # The folder importer already matched the DAT entry and game by CRC:
        # verify against the targeted indexes and avoid loading the platform.
        verifier = cache.verifier(platform)
        game_index = cache.matcher(platform)
        by_full = by_name = by_loose = by_crc = None
    else:
        lookup = cache.for_platform(platform)
        by_full = lookup.by_full
        by_name = lookup.by_name
        by_loose = lookup.by_loose
        by_crc = lookup.by_crc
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
        try:
            payloads = _iter_payloads(
                source, get_workspace, platform, target=target
            )
            for payload in payloads:
                if not payload.exists():
                    continue
                try:
                    verification = _verify_payload(
                        verifier, payload, payload.suffix
                    )
                    if verification.validation == GameFile.Validation.INVALID:
                        result.errors.append(
                            f"{payload.name}: "
                            f"{verification.note or 'CRC does not match the DAT.'}"
                        )
                        continue
                    if resolved_entry is not None:
                        entry = resolved_entry
                    else:
                        entry = _match_entry(
                            payload,
                            by_full,
                            by_name,
                            by_loose,
                            by_crc,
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
                    )
                except (
                    PackingError,
                    DiscImageError,
                    StreamingError,
                    OSError,
                    ValueError,
                ) as exc:
                    result.errors.append(f"{payload.name}: {exc}")
        except (
            PackingError,
            DiscImageError,
            StreamingError,
            OSError,
            ValueError,
        ) as exc:
            result.errors.append(f"{source.name}: {exc}")
    finally:
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)

    from apps.library.sets import ensure_playlist

    playlist, warning = ensure_playlist(
        game, result.written + result.skipped
    )
    if playlist is not None:
        result.playlists.append(playlist)
    if warning:
        result.warnings.append(warning)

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
    return result


__all__ = ["ImportCache", "ImportResult", "import_source"]
