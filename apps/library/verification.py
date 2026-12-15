"""Verify ROM payload CRCs against the cached DAT for a platform.

Archives are inspected without extracting their whole contents: ZIP stores the
CRC of every uncompressed member in its central directory, py7zr exposes the
equivalent information for 7z archives, CSO/ZSO blocks are decoded on the fly
and CHD images are piped through ``chdman``.  Nothing is written to disk or
buffered as a whole image.
"""

from __future__ import annotations

import zipfile
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

try:  # Optional at runtime; declared in requirements.txt.
    import py7zr
except ImportError:  # pragma: no cover - exercised only on broken installs
    py7zr = None

from apps.library.discimages import (
    DiscImageError,
    chd_payloads,
    cso_payloads,
)
from apps.library.models import GameFile
from apps.library.streaming import (
    SevenZipMemberPayload,
    StreamingError,
    StreamPayload,
    open_payload_stream,
)

ARCHIVE_EXTENSIONS = {".zip", ".7z"}
DISC_EXTENSIONS = {".chd", ".cso", ".zso"}
DESCRIPTOR_EXTENSIONS = {".cue", ".gdi", ".m3u", ".ccd", ".toc"}
UNSUPPORTED_EXTENSIONS = {".rvz", ".wbfs"}

# Some ROM sets store a copier/emulator header in front of the dump.  When the
# raw CRC does not match, retry the DAT lookup without the common header.  The
# NES DATs, for example, publish both the headered (.nes) and unheadered (.unh)
# entries; many ZIP collections keep the dump unheadered with a 16-byte iNES
# header, which maps to the .unh entry.
HEADER_OFFSETS = {
    ".nes": (16,),
    ".fds": (16,),
    ".smc": (512,),
    ".fig": (512,),
    ".swc": (512,),
    ".smd": (512,),
}
MAX_HEADER_CHECK_BYTES = 64 * 1024 * 1024


class UnsupportedArchiveError(Exception):
    """The archive format cannot be inspected by the running installation."""


class DescriptorFileError(Exception):
    """The file references other files instead of holding ROM data."""


@dataclass(frozen=True)
class Payload:
    name: str
    size: int
    crc32: str


@dataclass(frozen=True)
class VerificationResult:
    validation: str
    crc32: str = ""
    archive_member: str = ""
    note: str = ""
    dat_entry_name: str = ""
    dat_variant_group: str = ""


def _crc32_file(path: Path) -> str:
    checksum = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
    return f"{checksum & 0xFFFFFFFF:08X}"


def _is_rom_member(name: str) -> bool:
    if not name or name.startswith("__MACOSX/"):
        return False
    base = name.rsplit("/", 1)[-1]
    return bool(base) and not base.startswith(".")


def _zip_payloads(path: Path) -> list[Payload]:
    try:
        with zipfile.ZipFile(path) as archive:
            return [
                Payload(
                    name=info.filename,
                    size=info.file_size,
                    crc32=f"{info.CRC & 0xFFFFFFFF:08X}",
                )
                for info in archive.infolist()
                if not info.is_dir()
                and info.file_size > 0
                and _is_rom_member(info.filename)
            ]
    except (OSError, zipfile.BadZipFile) as exc:
        raise UnsupportedArchiveError(str(exc)) from exc


def _seven_zip_payloads(path: Path) -> list[Payload]:
    if py7zr is None:
        raise UnsupportedArchiveError("py7zr is not installed.")
    try:
        with py7zr.SevenZipFile(path) as archive:
            infos = archive.list()
    except Exception as exc:
        raise UnsupportedArchiveError(str(exc)) from exc

    payloads = []
    for info in infos:
        if info.is_directory or not info.uncompressed:
            continue
        if not _is_rom_member(info.filename) or info.crc32 is None:
            continue
        payloads.append(
            Payload(
                name=info.filename,
                size=info.uncompressed,
                crc32=f"{info.crc32 & 0xFFFFFFFF:08X}",
            )
        )
    return payloads


def _crc32_bytes(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"


def _header_offsets(name: str) -> tuple[int, ...]:
    return HEADER_OFFSETS.get(Path(name).suffix.lower(), ())


def _crc32_file_from_offset(path: Path, offset: int) -> str:
    checksum = 0
    with path.open("rb") as handle:
        handle.seek(offset)
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
    return f"{checksum & 0xFFFFFFFF:08X}"


def _crc32_offsets_reader(reader, offsets) -> dict[int, int]:
    """Compute CRC32 of everything after each offset in one streamed pass."""
    states = {offset: 0 for offset in offsets}
    position = 0
    while True:
        chunk = reader.read(1024 * 1024)
        if not chunk:
            break
        end = position + len(chunk)
        for offset in offsets:
            if end <= offset:
                continue
            start = max(0, offset - position)
            if start < len(chunk):
                states[offset] = zlib.crc32(chunk[start:], states[offset])
        position = end
    return states


def _crc32_offsets_source(source, offsets) -> dict[int, int]:
    with open_payload_stream(source) as reader:
        return _crc32_offsets_reader(reader, offsets)


def _header_payloads(
    source, extension: str, payloads: list[Payload]
) -> list[Payload]:
    """CRC variants with common cartridge headers removed."""
    candidates: list[Payload] = []
    is_stream = isinstance(source, StreamPayload)
    path = None if is_stream else Path(source)
    if extension == ".zip" and path is not None:
        try:
            with zipfile.ZipFile(path) as archive:
                members = {
                    info.filename: info
                    for info in archive.infolist()
                    if not info.is_dir()
                }
                for payload in payloads:
                    offsets = _header_offsets(payload.name)
                    info = members.get(payload.name)
                    if not offsets or info is None:
                        continue
                    if payload.size > MAX_HEADER_CHECK_BYTES:
                        continue
                    active = [
                        offset for offset in offsets if payload.size > offset
                    ]
                    with archive.open(info) as reader:
                        checksums = _crc32_offsets_reader(reader, active)
                    for offset in active:
                        candidates.append(
                            Payload(
                                name=payload.name,
                                size=payload.size - offset,
                                crc32=f"{checksums[offset] & 0xFFFFFFFF:08X}",
                            )
                        )
        except (OSError, zipfile.BadZipFile, StreamingError):
            return []
        return candidates

    if extension == ".7z" and path is not None:
        if py7zr is None:
            return []
        try:
            for payload in payloads:
                offsets = _header_offsets(payload.name)
                if not offsets or payload.size > MAX_HEADER_CHECK_BYTES:
                    continue
                active = [
                    offset for offset in offsets if payload.size > offset
                ]
                member = SevenZipMemberPayload(
                    path,
                    payload.name,
                    payload.name,
                    payload.size,
                    crc32=payload.crc32,
                )
                with member.open() as reader:
                    checksums = _crc32_offsets_reader(reader, active)
                for offset in active:
                    candidates.append(
                        Payload(
                            name=payload.name,
                            size=payload.size - offset,
                            crc32=f"{checksums[offset] & 0xFFFFFFFF:08X}",
                        )
                    )
        except Exception:  # noqa: BLE001 - py7zr raises several types
            return []
        return candidates

    offsets = _header_offsets(getattr(source, "name", None))
    if not offsets:
        return []
    for payload in payloads:
        if payload.size > MAX_HEADER_CHECK_BYTES:
            continue
        active = [offset for offset in offsets if payload.size > offset]
        if not active:
            continue
        try:
            checksums = _crc32_offsets_source(source, active)
        except (OSError, StreamingError):
            return []
        for offset in active:
            candidates.append(
                Payload(
                    name=payload.name,
                    size=payload.size - offset,
                    crc32=f"{checksums[offset] & 0xFFFFFFFF:08X}",
                )
            )
    return candidates


def _disc_payloads(path: Path, extension: str) -> list[Payload]:
    try:
        if extension == ".chd":
            payloads = chd_payloads(path)
        else:
            payloads = cso_payloads(path)
    except DiscImageError as exc:
        raise UnsupportedArchiveError(str(exc)) from exc
    return [
        Payload(name=payload.name, size=payload.size, crc32=payload.crc32)
        for payload in payloads
    ]


def _payloads_for(path: Path, extension: str) -> list[Payload]:
    extension = extension.lower()
    if extension in DESCRIPTOR_EXTENSIONS:
        raise DescriptorFileError(
            "This is a disc descriptor; its tracks are verified separately."
        )
    if extension in UNSUPPORTED_EXTENSIONS:
        raise UnsupportedArchiveError(
            f"{extension} payloads cannot be hashed against the DAT."
        )
    if extension in DISC_EXTENSIONS:
        return _disc_payloads(path, extension)
    if extension == ".zip":
        return _zip_payloads(path)
    if extension == ".7z":
        return _seven_zip_payloads(path)
    stat = path.stat()
    return [Payload(name=path.name, size=stat.st_size, crc32=_crc32_file(path))]


def _payloads_for_source(source, extension: str) -> list[Payload]:
    if not isinstance(source, StreamPayload):
        return _payloads_for(Path(source), extension)
    extension = extension.lower()
    if extension in DESCRIPTOR_EXTENSIONS:
        raise DescriptorFileError(
            "This is a disc descriptor; its tracks are verified separately."
        )
    if extension in UNSUPPORTED_EXTENSIONS:
        raise UnsupportedArchiveError(
            f"{extension} payloads cannot be hashed against the DAT."
        )
    if extension in ARCHIVE_EXTENSIONS:
        raise UnsupportedArchiveError(
            "Nested archives must be opened before verification."
        )
    if extension in DISC_EXTENSIONS:
        raise UnsupportedArchiveError(
            f"{extension} payloads cannot be streamed for verification."
        )
    if source.crc32:
        return [
            Payload(
                name=source.name,
                size=source.size,
                crc32=source.crc32.upper(),
            )
        ]
    checksum = 0
    size = 0
    with open_payload_stream(source) as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum = zlib.crc32(chunk, checksum)
            size += len(chunk)
    return [
        Payload(
            name=source.name,
            size=size,
            crc32=f"{checksum & 0xFFFFFFFF:08X}",
        )
    ]


class DatVerifier:
    """Fast CRC lookup against one platform's DAT.

    By default the platform's CRC map is loaded once for scans and integrity
    checks. Importers that already know the DAT entry pass ``lazy=True`` so
    each lookup queries the ``(dat, crc)``/``crc`` indexes and keeps only a
    small bounded cache of recently checked CRCs.
    """

    def __init__(
        self, platform, *, by_crc=None, lazy=False, cache_size=256
    ):
        dat_files = list(platform.dat_files.all())
        self.dat_files = dat_files
        self.dat_file = next(
            (item for item in dat_files if item.is_primary),
            dat_files[0] if dat_files else None,
        )
        self._dat_order = {
            dat_file.pk: index for index, dat_file in enumerate(dat_files)
        }
        self._lazy = bool(lazy and by_crc is None)
        self._cache: OrderedDict[str, tuple[str, str] | None] = OrderedDict()
        self._cache_size = max(1, int(cache_size))
        if by_crc is not None:
            # An import batch already loaded the DAT entries once; reuse them
            # instead of querying every entry again for each file.
            self.by_crc = by_crc
            self._has_hashes = bool(by_crc)
            return
        if self._lazy:
            self.by_crc: dict[str, tuple[str, str]] = {}
            self._has_hashes: bool | None = None
            return
        self.by_crc = {}
        for dat_file in dat_files:
            rows = dat_file.entries.values_list(
                "crc", "name", "variant_group"
            ).iterator()
            for crc, name, variant_group in rows:
                crc = (crc or "").strip().upper()
                if crc:
                    self.by_crc.setdefault(crc, (name, variant_group))
        self._has_hashes = bool(self.by_crc)

    @property
    def has_hashes(self) -> bool:
        if self._lazy:
            if self._has_hashes is None:
                from apps.dats.models import DatGame

                self._has_hashes = bool(self.dat_files) and (
                    DatGame.objects.filter(dat__in=self.dat_files)
                    .exclude(crc="")
                    .exists()
                )
            return bool(self._has_hashes)
        return bool(self.by_crc)

    def lookup(self, crc: str) -> tuple[str, str] | None:
        key = (crc or "").strip().upper()
        if not key:
            return None
        if not self._lazy:
            return self.by_crc.get(key)
        if key in self._cache:
            entry = self._cache[key]
            self._cache.move_to_end(key)
            return entry
        entry = self._query_crc(key)
        self._cache[key] = entry
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return entry

    def _query_crc(self, crc: str) -> tuple[str, str] | None:
        from apps.dats.models import DatGame

        rows = DatGame.objects.filter(
            dat__in=self.dat_files, crc=crc
        ).values_list("pk", "dat_id", "name", "rom_name", "variant_group")
        best = None
        best_key = None
        for pk, dat_id, name, rom_name, variant_group in rows:
            key = (
                self._dat_order.get(dat_id, len(self._dat_order)),
                name or "",
                rom_name or "",
                pk,
            )
            if best_key is None or key < best_key:
                best_key = key
                best = (name, variant_group or "")
        return best

    def inspect(
        self, path: Path, extension: str
    ) -> tuple[VerificationResult, list[Payload]]:
        """Return the verification result and every readable payload.

        The integrity scanner needs all payload CRCs from archives to detect
        missing files. ``verify`` keeps the previous single-result API.
        """
        return self._inspect_source(path, extension)

    def verify_payload(self, payload, extension: str | None = None):
        """Verify an uncompressed streaming payload without a temporary file."""
        return self._inspect_source(
            payload, extension or getattr(payload, "suffix", "")
        )[0]

    def _inspect_source(
        self, source, extension: str
    ) -> tuple[VerificationResult, list[Payload]]:
        extension = (
            extension or getattr(source, "suffix", "")
        ).lower()
        try:
            payloads = _payloads_for_source(source, extension)
        except DescriptorFileError as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNVERIFIED,
                    note=str(exc)[:255],
                ),
                [],
            )
        except (UnsupportedArchiveError, StreamingError) as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=str(exc)[:255],
                ),
                [],
            )
        except OSError as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=str(exc)[:255],
                ),
                [],
            )

        if not payloads:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNVERIFIED,
                    note="The archive contains no readable ROM files.",
                ),
                [],
            )

        is_archive = extension in ARCHIVE_EXTENSIONS
        is_disc = extension in DISC_EXTENSIONS
        for payload in payloads:
            entry = self.lookup(payload.crc32)
            if entry is not None:
                return (
                    VerificationResult(
                        validation=GameFile.Validation.VALID,
                        crc32=payload.crc32.lower(),
                        archive_member=(
                            payload.name
                            if is_archive
                            or (is_disc and extension == ".chd")
                            else ""
                        ),
                        note=(
                            f"CRC matches the DAT ({payload.name})."
                            if is_disc
                            else "CRC matches the DAT."
                        ),
                        dat_entry_name=entry[0],
                        dat_variant_group=entry[1],
                    ),
                    payloads,
                )

        if self.has_hashes:
            for payload in _header_payloads(source, extension, payloads):
                entry = self.lookup(payload.crc32)
                if entry is not None:
                    return (
                        VerificationResult(
                            validation=GameFile.Validation.VALID,
                            crc32=payload.crc32.lower(),
                            archive_member=(
                                payload.name if is_archive else ""
                            ),
                            note=(
                                "CRC matches the DAT after removing the "
                                "cartridge header."
                            ),
                            dat_entry_name=entry[0],
                            dat_variant_group=entry[1],
                        ),
                        payloads,
                    )

        first = payloads[0]
        if not self.has_hashes:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNVERIFIED,
                    crc32=first.crc32.lower(),
                    archive_member=first.name if is_archive else "",
                    note="No DAT hashes are available for this platform.",
                ),
                payloads,
            )
        return (
            VerificationResult(
                validation=GameFile.Validation.INVALID,
                crc32=first.crc32.lower(),
                archive_member=first.name if is_archive else "",
                note="CRC does not match any DAT entry.",
            ),
            payloads,
        )

    def verify(self, path: Path, extension: str) -> VerificationResult:
        return self.inspect(path, extension)[0]
