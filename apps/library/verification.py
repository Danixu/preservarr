"""Verify ROM payload CRCs against the cached DAT for a platform.

Archives are inspected without extracting their whole contents: ZIP stores the
CRC of every uncompressed member in its central directory, py7zr exposes the
equivalent information for 7z archives, CSO/ZSO blocks are decoded on the fly
and CHD images are piped through ``chdman``.  Nothing is written to disk or
buffered as a whole image.
"""

from __future__ import annotations

import hashlib
import zipfile
import zlib
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path

try:  # Optional at runtime; declared in requirements.txt.
    import py7zr
except ImportError:  # pragma: no cover - exercised only on broken installs
    py7zr = None

from apps.library.discimages import (
    DiscImageError,
    chd_header_hashes,
    chd_payloads,
    cso_payloads,
    verify_chd_integrity,
)
from apps.library.models import GameFile, GameFileMember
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


@dataclass(frozen=True, slots=True)
class MemberVerification:
    """Result for one expected or unexpected member of an Arcade ZIP set."""

    name: str
    status: str
    optional: bool = False
    expected_state: str = ""
    expected_size: int | None = None
    expected_crc32: str = ""
    expected_md5: str = ""
    expected_sha1: str = ""
    actual_size: int | None = None
    actual_crc32: str = ""
    actual_md5: str = ""
    actual_sha1: str = ""
    detail: str = ""


@dataclass(frozen=True)
class VerificationResult:
    validation: str
    crc32: str = ""
    archive_member: str = ""
    note: str = ""
    dat_entry_name: str = ""
    dat_variant_group: str = ""
    members: tuple[MemberVerification, ...] = ()
    arcade_set: bool = False
    arcade_unknown_machine: bool = False


MEMBER_ISSUE_STATUSES = {
    GameFileMember.Status.MISSING,
    GameFileMember.Status.EXTRA,
    GameFileMember.Status.HASH_MISMATCH,
    GameFileMember.Status.SIZE_MISMATCH,
    GameFileMember.Status.UNKNOWN,
}


def _zip_member_digests(
    path: Path,
    names,
    *,
    need_md5: bool = False,
    need_sha1: bool = False,
) -> dict[str, tuple[str, str]]:
    """Compute MD5/SHA1 for selected ZIP members in one streaming pass."""
    wanted = set(names)
    if not wanted or not (need_md5 or need_sha1):
        return {}
    result: dict[str, tuple[str, str]] = {}
    try:
        with zipfile.ZipFile(path) as archive:
            infos: dict[str, zipfile.ZipInfo] = {}
            for info in archive.infolist():
                if not info.is_dir() and info.filename in wanted:
                    infos.setdefault(info.filename, info)
            for name, info in infos.items():
                md5 = hashlib.md5() if need_md5 else None
                sha1 = hashlib.sha1() if need_sha1 else None
                try:
                    with archive.open(info) as reader:
                        for chunk in iter(
                            lambda: reader.read(1024 * 1024), b""
                        ):
                            if md5 is not None:
                                md5.update(chunk)
                            if sha1 is not None:
                                sha1.update(chunk)
                except (
                    OSError,
                    zipfile.BadZipFile,
                    RuntimeError,
                    NotImplementedError,
                    zlib.error,
                ):
                    # The member is unreadable/corrupt: leaving its digest
                    # empty makes the comparison flag that member only.
                    continue
                result[name] = (
                    md5.hexdigest().upper() if md5 is not None else "",
                    sha1.hexdigest().upper() if sha1 is not None else "",
                )
    except (OSError, zipfile.BadZipFile):
        return {}
    return result


def _member_verification(
    expected,
    actual,
    status: str,
    *,
    detail: str = "",
    actual_md5: str = "",
    actual_sha1: str = "",
) -> MemberVerification:
    if expected is None:
        return MemberVerification(
            name=actual.name,
            status=status,
            actual_size=actual.size,
            actual_crc32=(actual.crc32 or "").upper(),
            actual_md5=actual_md5.upper(),
            actual_sha1=actual_sha1.upper(),
            detail=detail[:255],
        )
    return MemberVerification(
        name=expected.name,
        status=status,
        optional=bool(expected.optional),
        expected_state=(expected.status or "").lower(),
        expected_size=expected.size,
        expected_crc32=(expected.crc or "").upper(),
        expected_md5=(expected.md5 or "").upper(),
        expected_sha1=(expected.sha1 or "").upper(),
        actual_size=None if actual is None else actual.size,
        actual_crc32=(
            "" if actual is None else (actual.crc32 or "").upper()
        ),
        actual_md5=actual_md5.upper(),
        actual_sha1=actual_sha1.upper(),
        detail=detail[:255],
    )


def _compare_member(
    expected,
    actual,
    *,
    digest: tuple[str, str] = ("", ""),
    duplicate_name: bool = False,
) -> tuple[str, str]:
    expected_size = expected.size
    if expected_size is not None and actual.size != expected_size:
        return (
            GameFileMember.Status.SIZE_MISMATCH,
            f"Expected {expected_size} bytes, found {actual.size}.",
        )
    actual_md5, actual_sha1 = digest
    expected_crc = (expected.crc or "").upper()
    actual_crc = (actual.crc32 or "").upper()
    if expected_crc and actual_crc != expected_crc:
        return (
            GameFileMember.Status.HASH_MISMATCH,
            f"Expected CRC32 {expected_crc}, found {actual_crc or '—'}.",
        )
    expected_sha1 = (expected.sha1 or "").upper()
    if expected_sha1 and actual_sha1 != expected_sha1:
        return (
            GameFileMember.Status.HASH_MISMATCH,
            f"Expected SHA1 {expected_sha1}, found {actual_sha1 or '—'}.",
        )
    expected_md5 = (expected.md5 or "").upper()
    if expected_md5 and actual_md5 != expected_md5:
        return (
            GameFileMember.Status.HASH_MISMATCH,
            f"Expected MD5 {expected_md5}, found {actual_md5 or '—'}.",
        )
    if duplicate_name:
        return (
            GameFileMember.Status.HASH_MISMATCH,
            "Duplicate member name in the ZIP archive.",
        )
    return GameFileMember.Status.VALID, ""


def sync_game_file_members(
    game_file: GameFile, result: VerificationResult
) -> None:
    """Persist inspected member rows for one Arcade/MAME ZIP file."""
    if not getattr(result, "arcade_set", False):
        return
    GameFileMember.objects.filter(game_file=game_file).delete()
    unique: dict[str, MemberVerification] = {}
    for member in result.members:
        unique.setdefault(member.name, member)
    rows = [
        GameFileMember(
            game_file=game_file,
            name=member.name[:1024],
            status=member.status,
            optional=member.optional,
            expected_state=member.expected_state[:20],
            expected_size=member.expected_size,
            expected_crc32=member.expected_crc32[:8],
            expected_md5=member.expected_md5[:32],
            expected_sha1=member.expected_sha1[:40],
            actual_size=member.actual_size,
            actual_crc32=member.actual_crc32[:8],
            actual_md5=member.actual_md5[:32],
            actual_sha1=member.actual_sha1[:40],
            detail=member.detail[:255],
        )
        for member in unique.values()
    ]
    if rows:
        GameFileMember.objects.bulk_create(rows, batch_size=500)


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
        self,
        platform,
        *,
        by_crc=None,
        lazy=False,
        cache_size=256,
        deep_chd_verify: bool | None = None,
    ):
        from apps.dats.mame_source import is_mame_platform

        self.platform = platform
        self._arcade = is_mame_platform(platform)
        self.deep_chd_verify = (
            bool(getattr(platform, "mame_chd_deep_verify", False))
            if deep_chd_verify is None
            else bool(deep_chd_verify)
        )
        self._arcade_resolver_loaded = False
        self._arcade_resolver = None
        self._arcade_folded_names: dict[str, str] = {}
        self._arcade_machine_names_loaded = False
        self._arcade_targeted_resolvers: OrderedDict[
            tuple[str, str], object
        ] = OrderedDict()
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
        from apps.dats.index import DatIndex

        self.by_crc = DatIndex.for_platform(platform).verification_crc_map()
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
        from apps.dats.index import lookup_crc_entry

        entry = lookup_crc_entry(
            self.dat_files, crc, dat_order=self._dat_order
        )
        if entry is None:
            return None
        return entry.name, entry.variant_group

    def inspect(
        self, path: Path, extension: str, *, short_name: str = ""
    ) -> tuple[VerificationResult, list[Payload]]:
        """Return the verification result and every readable payload.

        The integrity scanner needs all payload CRCs from archives to detect
        missing files. ``verify`` keeps the previous single-result API.
        """
        return self._inspect_source(path, extension, short_name=short_name)

    def verify_payload(self, payload, extension: str | None = None):
        """Verify an uncompressed streaming payload without a temporary file."""
        return self._inspect_source(
            payload, extension or getattr(payload, "suffix", "")
        )[0]

    def _arcade_resolver_instance(self):
        if not self._arcade:
            return None
        if self._arcade_resolver_loaded:
            return self._arcade_resolver
        self._arcade_resolver_loaded = True
        if self.dat_file is None:
            self._arcade_resolver = None
            return None
        from apps.dats.mame_sets import MameSetResolver

        try:
            resolver = MameSetResolver.from_dat_file(self.dat_file)
        except Exception:  # noqa: BLE001 - inactive legacy/partial DAT
            resolver = None
        if resolver is not None and resolver.machines:
            self._arcade_resolver = resolver
            self._arcade_folded_names = {
                name.casefold(): name for name in resolver.machines
            }
        else:
            self._arcade_resolver = None
        return self._arcade_resolver

    def _arcade_machine_name_map(self) -> dict[str, str]:
        """Case-folded MAME machine names without loading the full DAT."""
        if self._arcade_folded_names:
            return self._arcade_folded_names
        if self._arcade_machine_names_loaded or self.dat_file is None:
            return self._arcade_folded_names
        self._arcade_machine_names_loaded = True
        from apps.dats.models import DatMachine

        for name in DatMachine.objects.filter(dat=self.dat_file).values_list(
            "name", flat=True
        ):
            if name:
                self._arcade_folded_names.setdefault(
                    name.casefold(), name
                )
        return self._arcade_folded_names

    def _arcade_machine_name(self, candidate: str) -> str:
        candidate = (candidate or "").strip()
        if not candidate:
            return ""
        return self._arcade_machine_name_map().get(
            candidate.casefold(), ""
        )

    def _arcade_targeted_resolver(self, machine_name: str, layout: str):
        from apps.dats.mame_sets import MameSetResolver

        key = (machine_name, layout)
        if key in self._arcade_targeted_resolvers:
            resolver = self._arcade_targeted_resolvers.pop(key)
            self._arcade_targeted_resolvers[key] = resolver
            return resolver
        resolver = MameSetResolver.from_dat_file_machine(
            self.dat_file, machine_name, layout=layout
        )
        self._arcade_targeted_resolvers[key] = resolver
        if len(self._arcade_targeted_resolvers) > 64:
            self._arcade_targeted_resolvers.popitem(last=False)
        return resolver

    def _arcade_disk_hash_match(self, expected, hashes: dict[str, str]) -> bool:
        expected_sha1 = (expected.sha1 or "").strip().upper()
        actual_sha1 = {
            value
            for value in (
                hashes.get("sha1", ""),
                hashes.get("data_sha1", ""),
            )
            if value
        }
        if expected_sha1 and expected_sha1 not in actual_sha1:
            return False
        expected_md5 = (expected.md5 or "").strip().upper()
        if expected_md5 and expected_md5 != hashes.get("md5", ""):
            return False
        return True

    def _inspect_arcade_chd_source(
        self, source, short_name: str = ""
    ) -> tuple[VerificationResult, list[Payload]] | None:
        if isinstance(source, StreamPayload):
            return None
        if self.dat_file is None or not self._arcade_machine_name_map():
            return None
        from apps.dats.mame_sets import normalize_set_layout
        from apps.dats.mame_source import normalize_mame_version

        path = Path(source)
        version = normalize_mame_version(
            getattr(self.platform, "mame_version", "")
        )
        try:
            layout = normalize_set_layout(
                getattr(self.platform, "set_layout", "non-merged")
            )
        except ValueError:
            layout = "non-merged"
        version_label = f"MAME {version}" if version else "the pinned MAME DAT"
        hashes: dict[str, str] = {}
        hash_error: DiscImageError | None = None
        try:
            hashes = chd_header_hashes(path)
        except DiscImageError as exc:
            hash_error = exc

        machine_name = ""
        candidates = [
            (short_name or "").strip(),
            path.parent.name,
            path.stem,
        ]
        for candidate in candidates:
            machine_name = self._arcade_machine_name(candidate)
            if machine_name:
                break
        if not machine_name:
            from apps.dats.models import DatGame

            disk_entries = list(
                DatGame.objects.filter(
                    dat=self.dat_file,
                    is_disk=True,
                    rom_name__iexact=path.stem,
                ).only("name", "sha1", "md5")
            )
            if disk_entries:
                if hashes:
                    actual_sha1 = {
                        value
                        for value in (
                            hashes.get("sha1", ""),
                            hashes.get("data_sha1", ""),
                        )
                        if value
                    }
                    actual_md5 = hashes.get("md5", "")
                    matched_names = {
                        entry.name
                        for entry in disk_entries
                        if (
                            not (entry.sha1 or "").strip()
                            or entry.sha1.strip().upper() in actual_sha1
                        )
                        and (
                            not (entry.md5 or "").strip()
                            or entry.md5.strip().upper() == actual_md5
                        )
                    }
                    if len(matched_names) == 1:
                        machine_name = next(iter(matched_names))
                if not machine_name:
                    names = {entry.name for entry in disk_entries}
                    if len(names) == 1:
                        machine_name = next(iter(names))
        if not machine_name:
            raw_name = (short_name or path.stem or "").strip()
            reason = (
                f"Unknown MAME machine '{raw_name}' for {version_label} "
                f"({layout}); the image may belong to another MAME version."
            )
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note=reason[:255],
                    members=(
                        _member_verification(
                            None,
                            Payload(path.stem, path.stat().st_size, ""),
                            GameFileMember.Status.UNKNOWN,
                            detail=(
                                "Machine is not in the pinned MAME DAT; the "
                                "image may use another MAME version."
                            ),
                        ),
                    ),
                    arcade_set=True,
                    arcade_unknown_machine=True,
                ),
                [],
            )

        try:
            resolver = self._arcade_targeted_resolver(
                machine_name, layout
            )
            definition = resolver.definition(machine_name, layout=layout)
        except (KeyError, ValueError) as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note=str(exc)[:255],
                    dat_entry_name=machine_name,
                    arcade_set=True,
                ),
                [],
            )
        archive_machine = (
            (definition.archive_machine or machine_name)
            if layout == "merged"
            else machine_name
        )

        disks = [member for member in definition.disks if member.is_disk]
        disk_by_stem = next(
            (
                member
                for member in disks
                if member.name.casefold() == path.stem.casefold()
            ),
            None,
        )
        expected = disk_by_stem
        if expected is None and hashes:
            matches = [
                member
                for member in disks
                if self._arcade_disk_hash_match(member, hashes)
            ]
            if len(matches) == 1:
                expected = matches[0]
        if expected is None and len(disks) == 1:
            expected = disks[0]
        if expected is None:
            reason = (
                f"Unknown MAME disk '{path.stem}' for machine "
                f"{machine_name} in {version_label} ({layout})."
            )
            member = MemberVerification(
                name=path.stem,
                status=GameFileMember.Status.UNKNOWN,
                expected_state="",
                actual_size=path.stat().st_size,
                actual_sha1=(
                    hashes.get("data_sha1") or hashes.get("sha1") or ""
                ),
                actual_md5=hashes.get("md5", ""),
                detail=reason[:255],
            )
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note=reason[:255],
                    dat_entry_name=archive_machine,
                    members=(member,),
                    arcade_set=True,
                ),
                [],
            )

        if hash_error is not None:
            detail = str(hash_error)
            member = MemberVerification(
                name=expected.name,
                status=GameFileMember.Status.UNKNOWN,
                expected_state=(expected.status or "").lower(),
                expected_size=expected.size,
                expected_crc32=(expected.crc or "").upper(),
                expected_md5=(expected.md5 or "").upper(),
                expected_sha1=(expected.sha1 or "").upper(),
                actual_size=path.stat().st_size,
                detail=detail[:255],
            )
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=detail[:255],
                    dat_entry_name=archive_machine,
                    members=(member,),
                    arcade_set=True,
                ),
                [],
            )

        expected_sha1 = (expected.sha1 or "").strip().upper()
        expected_md5 = (expected.md5 or "").strip().upper()
        actual_sha1_candidates = {
            value
            for value in (
                hashes.get("sha1", ""),
                hashes.get("data_sha1", ""),
            )
            if value
        }
        actual_md5 = hashes.get("md5", "")
        sha_ok = not expected_sha1 or expected_sha1 in actual_sha1_candidates
        md5_ok = not expected_md5 or expected_md5 == actual_md5
        found_sha1 = hashes.get("data_sha1") or hashes.get("sha1") or ""
        matched_sha1 = (
            expected_sha1
            if expected_sha1 and expected_sha1 in actual_sha1_candidates
            else found_sha1
        )
        deep_error = ""
        if sha_ok and md5_ok and self.deep_chd_verify:
            try:
                verify_chd_integrity(path)
            except DiscImageError as exc:
                deep_error = str(exc)
        if sha_ok and md5_ok and not deep_error:
            status = GameFileMember.Status.VALID
            detail = ""
            note = (
                f"MAME disk matches {version_label} ({layout}); "
                "CHD SHA1 verified."
            )
            if self.deep_chd_verify:
                note = (
                    f"MAME disk matches {version_label} ({layout}); "
                    "CHD SHA1 and full verify passed."
                )
            validation = GameFile.Validation.VALID
        else:
            status = GameFileMember.Status.HASH_MISMATCH
            parts = []
            if deep_error:
                parts.append(f"CHD full verify failed: {deep_error}")
            if not sha_ok:
                parts.append(
                    f"Expected SHA1 {expected_sha1}, found "
                    f"{found_sha1 or '—'}."
                )
            if not md5_ok:
                parts.append(
                    f"Expected MD5 {expected_md5}, found "
                    f"{actual_md5 or '—'}."
                )
            detail = " ".join(parts)
            note = (
                f"MAME disk does not match {version_label} ({layout}) "
                f"for {machine_name}: "
                + detail[:190]
            )
            validation = GameFile.Validation.INVALID
        actual_payload = Payload(
            expected.name, path.stat().st_size, ""
        )
        member = _member_verification(
            expected,
            actual_payload,
            status,
            detail=detail,
            actual_md5=actual_md5,
            actual_sha1=matched_sha1,
        )
        return (
            VerificationResult(
                validation=validation,
                note=note[:255],
                dat_entry_name=archive_machine,
                members=(member,),
                arcade_set=True,
            ),
            [],
        )

    def _inspect_arcade_sample_source(
        self,
        path: Path,
        *,
        sample_set: str = "",
        short_name: str = "",
    ) -> tuple[VerificationResult, list[Payload]]:
        from apps.dats.mame_sets import (
            MameSetResolver,
            normalize_set_layout,
        )

        sample_set = (sample_set or path.stem or "").strip()
        machine_name = (short_name or sample_set or "").strip()
        if self.dat_file is None or not machine_name:
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note="No MAME DAT is available for samples.",
                    arcade_set=True,
                ),
                [],
            )
        try:
            layout = normalize_set_layout(
                getattr(self.platform, "set_layout", "non-merged")
            )
        except ValueError:
            layout = "non-merged"
        try:
            resolver = MameSetResolver.from_dat_file_machine(
                self.dat_file, machine_name, layout=layout
            )
        except (KeyError, ValueError):
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note=(
                        f"Unknown MAME sample machine '{machine_name}'."
                    ),
                    arcade_set=True,
                    arcade_unknown_machine=True,
                ),
                [],
            )
        if short_name:
            resolved_set, sample_names = resolver.sample_set(short_name)
            sample_set = resolved_set or sample_set
        else:
            own_machine = resolver.machines.get(machine_name)
            sample_names = tuple(
                str(name).strip()
                for name in (
                    getattr(own_machine, "samples", None) or ()
                )
                if str(name).strip()
            )
            if not sample_names:
                resolved_set, sample_names = resolver.sample_set(
                    machine_name
                )
                sample_set = resolved_set or sample_set
        if not sample_names:
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    note=(
                        f"MAME machine '{machine_name}' has no sample set."
                    ),
                    arcade_set=True,
                ),
                [],
            )
        try:
            payloads = _payloads_for(path, ".zip")
        except (UnsupportedArchiveError, OSError) as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=str(exc)[:255],
                    dat_entry_name=sample_set,
                    arcade_set=True,
                ),
                [],
            )
        actual_by_stem: dict[str, Payload] = {}
        for payload in payloads:
            stem = Path(payload.name).stem.casefold()
            if stem:
                actual_by_stem.setdefault(stem, payload)
        members: list[MemberVerification] = []
        for sample_name in sample_names:
            actual = actual_by_stem.pop(sample_name.casefold(), None)
            if actual is None:
                members.append(
                    MemberVerification(
                        name=sample_name,
                        status=GameFileMember.Status.MISSING,
                        expected_state="sample",
                        detail="Required sample is missing from the ZIP.",
                    )
                )
            else:
                members.append(
                    MemberVerification(
                        name=sample_name,
                        status=GameFileMember.Status.VALID,
                        expected_state="sample",
                        actual_size=actual.size,
                        actual_crc32=(actual.crc32 or "").upper(),
                        detail=f"Found {actual.name}.",
                    )
                )
        for actual in actual_by_stem.values():
            members.append(
                MemberVerification(
                    name=Path(actual.name).stem,
                    status=GameFileMember.Status.EXTRA,
                    expected_state="sample",
                    actual_size=actual.size,
                    actual_crc32=(actual.crc32 or "").upper(),
                    detail="Sample file is not part of the MAME sample set.",
                )
            )
        counts = Counter(member.status for member in members)
        missing = counts[GameFileMember.Status.MISSING]
        extra = counts[GameFileMember.Status.EXTRA]
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"{missing} missing")
            if extra:
                parts.append(f"{extra} extra")
            note = (
                f"MAME samples do not match {sample_set}.zip: "
                + ", ".join(parts)
                + "."
            )
            validation = GameFile.Validation.INVALID
        else:
            note = (
                f"MAME samples match {sample_set}.zip; "
                f"{counts[GameFileMember.Status.VALID]} sample(s) verified."
            )
            validation = GameFile.Validation.VALID
        first = payloads[0] if payloads else None
        return (
            VerificationResult(
                validation=validation,
                crc32=first.crc32.lower() if first is not None else "",
                note=note[:255],
                dat_entry_name=sample_set,
                members=tuple(members),
                arcade_set=True,
            ),
            payloads,
        )

    def inspect_arcade_sample(
        self,
        path: Path,
        *,
        sample_set: str = "",
        short_name: str = "",
    ) -> VerificationResult:
        return self._inspect_arcade_sample_source(
            Path(path), sample_set=sample_set, short_name=short_name
        )[0]

    def _inspect_arcade_source(
        self, source, extension: str, short_name: str = ""
    ) -> tuple[VerificationResult, list[Payload]] | None:
        if not self._arcade or extension not in {".zip", ".chd"}:
            return None
        if isinstance(source, StreamPayload):
            return None
        if extension == ".chd":
            return self._inspect_arcade_chd_source(source, short_name=short_name)
        if Path(source).parent.name.casefold() == "samples":
            return self._inspect_arcade_sample_source(Path(source))
        if self.dat_file is None or not self._arcade_machine_name_map():
            return None
        from apps.dats.mame_sets import normalize_set_layout
        from apps.dats.mame_source import normalize_mame_version

        version = normalize_mame_version(
            getattr(self.platform, "mame_version", "")
        )
        try:
            layout = normalize_set_layout(
                getattr(self.platform, "set_layout", "non-merged")
            )
        except ValueError:
            layout = "non-merged"
        try:
            payloads = _payloads_for_source(source, extension)
        except DescriptorFileError as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNVERIFIED,
                    note=str(exc)[:255],
                    arcade_set=True,
                ),
                [],
            )
        except (UnsupportedArchiveError, StreamingError) as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=str(exc)[:255],
                    arcade_set=True,
                ),
                [],
            )
        except OSError as exc:
            return (
                VerificationResult(
                    validation=GameFile.Validation.UNSUPPORTED,
                    note=str(exc)[:255],
                    arcade_set=True,
                ),
                [],
            )

        raw_name = (short_name or Path(source).stem or "").strip()
        if raw_name.lower().endswith(".zip"):
            raw_name = raw_name[:-4]
        machine_name = self._arcade_machine_name(raw_name)
        version_label = f"MAME {version}" if version else "the pinned MAME DAT"
        if not machine_name:
            reason = (
                f"Unknown MAME machine '{raw_name}' for {version_label} "
                f"({layout}); the archive may belong to another MAME version."
            )
            members = tuple(
                _member_verification(
                    None,
                    payload,
                    GameFileMember.Status.UNKNOWN,
                    detail=(
                        "Machine is not in the pinned MAME DAT; the archive "
                        "may use another MAME version."
                    ),
                )
                for payload in payloads
            )
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    crc32=(
                        payloads[0].crc32.lower() if payloads else ""
                    ),
                    archive_member=(payloads[0].name if payloads else ""),
                    note=reason[:255],
                    members=members,
                    arcade_set=True,
                    arcade_unknown_machine=True,
                ),
                payloads,
            )

        try:
            resolver = self._arcade_targeted_resolver(
                machine_name, layout
            )
            definition = resolver.definition(machine_name, layout=layout)
        except (KeyError, ValueError) as exc:
            members = tuple(
                _member_verification(
                    None,
                    payload,
                    GameFileMember.Status.UNKNOWN,
                    detail=(
                        "The MAME set definition could not be resolved for "
                        "this pinned version."
                    ),
                )
                for payload in payloads
            )
            return (
                VerificationResult(
                    validation=GameFile.Validation.INVALID,
                    crc32=(
                        payloads[0].crc32.lower() if payloads else ""
                    ),
                    archive_member=(payloads[0].name if payloads else ""),
                    note=str(exc)[:255],
                    members=members,
                    arcade_set=True,
                    arcade_unknown_machine=True,
                ),
                payloads,
            )

        archive_machine = (
            (definition.archive_machine or machine_name)
            if layout == "merged"
            else machine_name
        )
        actual_by_name: dict[str, Payload] = {}
        for payload in payloads:
            actual_by_name.setdefault(payload.name, payload)
        actual_counts = Counter(payload.name for payload in payloads)
        duplicate_names = {
            name for name, count in actual_counts.items() if count > 1
        }

        need_digest_names: list[str] = []
        need_md5 = False
        need_sha1 = False
        for expected in definition.members:
            actual = actual_by_name.get(expected.name)
            if actual is None:
                continue
            need_digest_names.append(expected.name)
            need_md5 = need_md5 or bool(expected.md5)
            need_sha1 = need_sha1 or bool(expected.sha1)
        digests = _zip_member_digests(
            Path(source),
            need_digest_names,
            need_md5=need_md5,
            need_sha1=need_sha1,
        )

        members: list[MemberVerification] = []
        expected_names: set[str] = set()
        for expected in definition.members:
            expected_names.add(expected.name)
            actual = actual_by_name.get(expected.name)
            if actual is None:
                if expected.optional:
                    status = GameFileMember.Status.OPTIONAL_MISSING
                    detail = "Optional member is not present."
                elif expected.known_missing:
                    status = GameFileMember.Status.NODUMP
                    detail = "Known missing dump (nodump)."
                else:
                    status = GameFileMember.Status.MISSING
                    detail = "Required member is missing from the ZIP."
                members.append(
                    _member_verification(expected, None, status, detail=detail)
                )
                continue
            digest = digests.get(expected.name, ("", ""))
            status, detail = _compare_member(
                expected,
                actual,
                digest=digest,
                duplicate_name=expected.name in duplicate_names,
            )
            members.append(
                _member_verification(
                    expected,
                    actual,
                    status,
                    detail=detail,
                    actual_md5=digest[0],
                    actual_sha1=digest[1],
                )
            )

        for name in sorted(actual_by_name):
            if name in expected_names:
                continue
            actual = actual_by_name[name]
            detail = (
                "Duplicate member name in the ZIP archive."
                if name in duplicate_names
                else "Member is not part of the MAME set definition."
            )
            members.append(
                _member_verification(
                    None,
                    actual,
                    GameFileMember.Status.EXTRA,
                    detail=detail,
                )
            )

        counts = Counter(member.status for member in members)
        missing = counts[GameFileMember.Status.MISSING]
        extra = counts[GameFileMember.Status.EXTRA]
        mismatched = (
            counts[GameFileMember.Status.HASH_MISMATCH]
            + counts[GameFileMember.Status.SIZE_MISMATCH]
        )
        conflicts = len(definition.conflicts)
        if missing or extra or mismatched or conflicts:
            parts = []
            if missing:
                parts.append(f"{missing} missing")
            if extra:
                parts.append(f"{extra} extra")
            if mismatched:
                parts.append(f"{mismatched} mismatched")
            if conflicts:
                parts.append(f"{conflicts} conflicting definition(s)")
            missing_names = [
                member.name
                for member in members
                if member.status == GameFileMember.Status.MISSING
            ][:3]
            if missing_names:
                parts.append(f"missing: {', '.join(missing_names)}")
            note = (
                f"MAME set does not match {version_label} ({layout}): "
                + ", ".join(parts)
                + "; it may be incomplete or from another MAME version."
            )
            validation = GameFile.Validation.INVALID
        else:
            verified = counts[GameFileMember.Status.VALID]
            note = (
                f"MAME set matches {version_label} ({layout}); "
                f"{verified} member(s) verified"
            )
            known_nodump = counts[GameFileMember.Status.NODUMP]
            optional_missing = counts[GameFileMember.Status.OPTIONAL_MISSING]
            if known_nodump:
                note += f", {known_nodump} known nodump"
            if optional_missing:
                note += f", {optional_missing} optional missing"
            note += "."
            validation = GameFile.Validation.VALID

        first = payloads[0] if payloads else None
        result = VerificationResult(
            validation=validation,
            crc32=first.crc32.lower() if first is not None else "",
            archive_member=first.name if first is not None else "",
            note=note[:255],
            dat_entry_name=archive_machine,
            dat_variant_group="",
            members=tuple(members),
            arcade_set=True,
        )
        return result, payloads

    def _inspect_source(
        self, source, extension: str, *, short_name: str = ""
    ) -> tuple[VerificationResult, list[Payload]]:
        extension = (
            extension or getattr(source, "suffix", "")
        ).lower()
        arcade_result = self._inspect_arcade_source(
            source, extension, short_name=short_name
        )
        if arcade_result is not None:
            return arcade_result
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

    def verify(
        self, path: Path, extension: str, *, short_name: str = ""
    ) -> VerificationResult:
        return self.inspect(path, extension, short_name=short_name)[0]
