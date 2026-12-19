"""Streaming readers for compressed disc images.

CHD handling shells out to ``chdman`` (from MAME tools), extracts one bounded
block of hunks at a time into an anonymous memory file and hashes it before
releasing it.  CSO/ZSO files are decoded block by block in pure Python.  In
both cases the whole image is never written to disk or kept in memory.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Self

try:  # Declared in requirements.txt; optional for installations without ZSO.
    import lz4.block
except ImportError:  # pragma: no cover - exercised only on broken installs
    lz4 = None

CHUNK_SIZE = 1024 * 1024
CHD_BLOCK_BYTES = 16 * 1024 * 1024
# A single chdman call should never block a library scan forever. The limit
# is generous for a 16 MiB block and for reading the image metadata.
CHDMAN_TIMEOUT = 300
CHDMAN_VERIFY_TIMEOUT = 3600
CSO_MAGIC = b"CISO"
ZSO_MAGIC = b"ZISO"
CD_FRAME_SIZE = 2448
CD_DATA_SIZE = 2352
CD_FRAME_ALIGN = 4
# (name, offset within the 2352-byte frame, length)
FRAME_VARIANTS = {
    "raw": (0, 2352),
    "raw16": (16, 2336),
    "mode1": (16, 2048),
    "mode2": (24, 2048),
    "form2": (24, 2324),
}
TRACK_VARIANTS = {
    "AUDIO": ("raw",),
    "MODE1": ("mode1", "raw", "raw16"),
    "MODE1_RAW": ("raw",),
    "MODE2": ("raw16", "mode2", "raw"),
    "MODE2_RAW": ("raw",),
    "MODE2_FORM1": ("mode2", "raw"),
    "MODE2_FORM2": ("form2", "raw"),
    "MODE2_FORM_MIX": ("raw16", "raw"),
    "CDI": ("raw16", "raw"),
}
TRACK_RE = re.compile(
    r"TRACK:(\d+)\s+TYPE:(\S+)\s+SUBTYPE:\S+\s+FRAMES:(\d+)"
    r"(?:.*?PREGAP:(\d+))?(?:.*?POSTGAP:(\d+))?"
)


class DiscImageError(Exception):
    """The image cannot be read by this installation."""


@dataclass(frozen=True)
class DiscPayload:
    name: str
    size: int
    crc32: str


@dataclass(frozen=True)
class ChdTrack:
    number: int
    track_type: str
    frames: int
    pregap: int
    postgap: int
    start_frame: int
    padded_frames: int

    @property
    def data_start_frame(self) -> int:
        return self.start_frame + self.pregap

    @property
    def data_end_frame(self) -> int:
        return self.start_frame + self.frames - self.postgap

    @property
    def variants(self) -> tuple[str, ...]:
        return TRACK_VARIANTS.get(self.track_type, ("raw",))


# ---------------------------------------------------------------------------
# CSO / ZSO
# ---------------------------------------------------------------------------


class CsoReader:
    """Iterate over the decompressed blocks of a CSO or ZSO image."""

    def __init__(self, path: Path):
        self.path = path
        self.total_size = 0
        self.block_size = 0
        self.index_shift = 0
        self.offsets: array = array("I")
        self.magic = b""

    def __enter__(self) -> Self:
        with self.path.open("rb") as handle:
            header = handle.read(24)
            if len(header) < 24 or header[:4] not in (CSO_MAGIC, ZSO_MAGIC):
                raise DiscImageError("Not a CSO/ZSO image.")
            self.magic = header[:4]
            header_size, total_size, block_size = struct.unpack(
                "<IQI", header[4:20]
            )
            index_shift = header[21]
            if (
                header_size < 24
                or block_size <= 0
                or block_size > 16 * 1024 * 1024
                or index_shift > 31
            ):
                raise DiscImageError("Invalid CSO/ZSO header.")
            block_count = (total_size + block_size - 1) // block_size
            handle.seek(header_size)
            table = handle.read((block_count + 1) * 4)
            if len(table) < (block_count + 1) * 4:
                raise DiscImageError("Truncated CSO/ZSO index.")
            # Keep the index compact: a 4 GB image has ~2M entries and a
            # Python tuple of ints costs far more memory than the raw table.
            offsets = array("I")
            offsets.frombytes(table)
            if sys.byteorder != "little":
                offsets.byteswap()
            self.offsets = offsets
            self.total_size = total_size
            self.block_size = block_size
            self.index_shift = index_shift
        return self

    def __exit__(self, *exc_info) -> None:
        return None

    @property
    def block_count(self) -> int:
        return max(0, len(self.offsets) - 1)

    def _decompress(self, raw: bytes, expected: int) -> bytes:
        if self.magic == ZSO_MAGIC:
            if lz4 is None:
                raise DiscImageError("ZSO support requires the lz4 package.")
            # With an index shift, the gap to the next block may contain up
            # to alignment-1 padding bytes. LZ4 is strict about trailing
            # input, so try trimming that padding before giving up.
            max_padding = (1 << self.index_shift) - 1
            last_error = None
            for trim in range(min(max_padding, max(0, len(raw) - 1)) + 1):
                candidate = raw[: len(raw) - trim] if trim else raw
                try:
                    return lz4.block.decompress(
                        candidate, uncompressed_size=expected
                    )
                except Exception as exc:  # noqa: BLE001 - try next trim
                    last_error = exc
            raise DiscImageError(f"Corrupt ZSO block: {last_error}") from last_error
        try:
            inflater = zlib.decompressobj(-15)
            data = inflater.decompress(raw)
            data += inflater.flush()
            return data
        except zlib.error as exc:
            raise DiscImageError(f"Corrupt CSO block: {exc}") from exc

    def chunks(self):
        with self.path.open("rb") as handle:
            for index in range(self.block_count):
                entry = self.offsets[index]
                following = self.offsets[index + 1]
                start = (entry & 0x7FFFFFFF) << self.index_shift
                end = (following & 0x7FFFFFFF) << self.index_shift
                expected = min(
                    self.block_size,
                    self.total_size - index * self.block_size,
                )
                handle.seek(start)
                raw = handle.read(max(0, end - start))
                if entry & 0x80000000:
                    # Plain blocks may be followed by alignment padding.
                    data = raw[:expected]
                else:
                    data = self._decompress(raw, expected)
                if len(data) != expected:
                    raise DiscImageError(
                        "CSO/ZSO block has an unexpected size."
                    )
                yield data


def cso_payloads(path: Path) -> list[DiscPayload]:
    checksum = 0
    size = 0
    with CsoReader(path) as reader:
        for block in reader.chunks():
            checksum = zlib.crc32(block, checksum)
            size += len(block)
    return [DiscPayload(path.name, size, f"{checksum & 0xFFFFFFFF:08X}")]


# ---------------------------------------------------------------------------
# CHD
# ---------------------------------------------------------------------------


def chdman_path() -> str | None:
    return shutil.which("chdman")


def _chd_info(path: Path) -> tuple[str, dict[str, int]]:
    executable = chdman_path()
    if not executable:
        raise DiscImageError(
            "chdman is not installed (install MAME tools to verify CHD)."
        )
    try:
        result = subprocess.run(
            [executable, "info", "-v", "-i", str(path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=CHDMAN_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise DiscImageError(
            "chdman timed out while reading the image."
        ) from exc
    except OSError as exc:
        raise DiscImageError(f"Could not run chdman: {exc}") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        raise DiscImageError(f"chdman info failed: {message}")
    text = result.stdout + result.stderr

    def number(label: str) -> int:
        match = re.search(rf"{label}:\s+([\d,]+)", text)
        if not match:
            raise DiscImageError(f"Unable to read CHD {label}.")
        return int(match.group(1).replace(",", ""))

    details = {
        "logical_size": number("Logical size"),
        "hunk_size": number("Hunk Size"),
        "total_hunks": number("Total Hunks"),
        "unit_size": number("Unit Size"),
    }
    return text, details


def chd_header_hashes(path: Path) -> dict[str, str]:
    """Hashes stored in the CHD header (fast, without extracting data).

    ``sha1`` is the overall CHD header hash, ``data_sha1`` the hash of the
    extracted logical data and ``md5`` the optional header checksum. MAME
    DAT disk entries normally publish ``data_sha1``; both SHA1 values are
    returned so callers can accept either representation.
    """
    text, _details = _chd_info(path)
    hashes: dict[str, str] = {}
    for key, label in (
        ("sha1", "SHA1"),
        ("data_sha1", "Data SHA1"),
        ("md5", "MD5"),
    ):
        match = re.search(
            rf"(?mi)^\s*{re.escape(label)}:\s*([0-9A-Fa-f]+)", text
        )
        if match:
            hashes[key] = match.group(1).upper()
    return hashes


def verify_chd_integrity(path: Path) -> None:
    """Run the full ``chdman verify`` pass over a CHD file.

    This reads and validates all compressed hunks, so callers should only use
    it when the optional deep CHD verification is explicitly enabled.
    """
    executable = chdman_path()
    if not executable:
        raise DiscImageError(
            "chdman is not installed (install MAME tools to verify CHD)."
        )
    try:
        result = subprocess.run(
            [executable, "verify", "-i", str(path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=CHDMAN_VERIFY_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise DiscImageError(
            "chdman verify timed out while checking the image."
        ) from exc
    except OSError as exc:
        raise DiscImageError(f"Could not run chdman: {exc}") from exc
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        raise DiscImageError(f"chdman verify failed: {message}")


def _parse_chd_tracks(text: str) -> list[ChdTrack]:
    tracks: list[ChdTrack] = []
    offset = 0
    for line in text.splitlines():
        match = TRACK_RE.search(line)
        if not match:
            continue
        number, track_type, frames, pregap, postgap = match.groups()
        frames_i = int(frames)
        padded = frames_i + (-frames_i % CD_FRAME_ALIGN)
        tracks.append(
            ChdTrack(
                number=int(number),
                track_type=track_type,
                frames=frames_i,
                pregap=int(pregap or 0),
                postgap=int(postgap or 0),
                start_frame=offset,
                padded_frames=padded,
            )
        )
        offset += padded
    return tracks


def _read_block(
    executable: str, command: str, path: Path, start: int, length: int
) -> bytes:
    descriptor = os.memfd_create("preservarr-chd")
    try:
        try:
            result = subprocess.run(
                [
                    executable,
                    command,
                    "-i",
                    str(path),
                    "-o",
                    f"/proc/self/fd/{descriptor}",
                    "-isb",
                    str(start),
                    "-ib",
                    str(length),
                    "-f",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                pass_fds=(descriptor,),
                check=False,
                timeout=CHDMAN_TIMEOUT,
            )
        except subprocess.TimeoutExpired as exc:
            raise DiscImageError(
                f"chdman {command} timed out."
            ) from exc
        except OSError as exc:
            raise DiscImageError(f"Could not run chdman: {exc}") from exc
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()
            raise DiscImageError(
                f"chdman {command} failed: {message or result.returncode}"
            )
        size = os.fstat(descriptor).st_size
        os.lseek(descriptor, 0, os.SEEK_SET)
        chunks = []
        remaining = size
        while remaining > 0:
            chunk = os.read(descriptor, min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _chd_blocks(path: Path, details: dict[str, int], command: str):
    """Yield bounded blocks of the raw CHD logical data."""

    def iterator():
        executable = chdman_path()
        if not executable:
            raise DiscImageError("chdman is not installed.")
        hunk_size = details["hunk_size"]
        logical_size = details["logical_size"]
        per_block = max(1, CHD_BLOCK_BYTES // max(1, hunk_size))
        block_size = per_block * hunk_size
        for start in range(0, logical_size, block_size):
            length = min(block_size, logical_size - start)
            data = _read_block(executable, command, path, start, length)
            if len(data) != length:
                raise DiscImageError("chdman returned an unexpected block size.")
            yield data

    return iterator()


def _chd_cd_payloads(path: Path, text: str, details: dict[str, int]) -> list[DiscPayload]:
    tracks = _parse_chd_tracks(text)
    if not tracks:
        raise DiscImageError("The CHD has no track metadata.")

    accumulators: dict[tuple[int, str, str], int] = {}
    blocks = _chd_blocks(path, details, "extractraw")

    frame_index = 0
    for block in blocks:
        if len(block) % CD_FRAME_SIZE:
            raise DiscImageError("The CHD block is not frame aligned.")
        for offset in range(0, len(block), CD_FRAME_SIZE):
            frame = block[offset : offset + CD_DATA_SIZE]
            # Tracks are stored back to back, each padded to a frame multiple.
            track = None
            for candidate in tracks:
                start = candidate.start_frame
                if start <= frame_index < start + candidate.padded_frames:
                    track = candidate
                    break
            frame_index += 1
            if track is None:
                continue
            local = frame_index - 1 - track.start_frame
            if local >= track.frames:
                continue  # Padding inserted to align the next track.
            ranges = [("full", 0, track.frames)]
            data_start = track.pregap
            data_end = track.frames - track.postgap
            if (data_start, data_end) != (0, track.frames):
                ranges.append(("data", data_start, data_end))
            if track.postgap and (data_start, track.frames) != (data_start, data_end):
                ranges.append(("tail", data_start, track.frames))
            for range_name, range_start, range_end in ranges:
                if not (range_start <= local < range_end):
                    continue
                for variant in track.variants:
                    frame_offset, length = FRAME_VARIANTS[variant]
                    key = (track.number, range_name, variant)
                    accumulators[key] = zlib.crc32(
                        frame[frame_offset : frame_offset + length],
                        accumulators.get(key, 0),
                    )

    payloads: list[DiscPayload] = []
    seen: set[tuple[int, str]] = set()
    for track in tracks:
        for range_name, range_start, range_end in (
            ("full", 0, track.frames),
            ("data", track.pregap, track.frames - track.postgap),
            ("tail", track.pregap, track.frames),
        ):
            count = range_end - range_start
            if count <= 0:
                continue
            for variant in track.variants:
                key = (track.number, range_name, variant)
                checksum = accumulators.get(key)
                if checksum is None:
                    continue
                _, length = FRAME_VARIANTS[variant]
                signature = (count * length, f"{checksum & 0xFFFFFFFF:08X}")
                if signature in seen:
                    continue
                seen.add(signature)
                payloads.append(
                    DiscPayload(f"Track {track.number}", *signature)
                )
    return payloads


def chd_payloads(path: Path) -> list[DiscPayload]:
    text, details = _chd_info(path)
    if details["unit_size"] == CD_FRAME_SIZE or _parse_chd_tracks(text):
        return _chd_cd_payloads(path, text, details)

    if "Tag='DVD '" in text:
        commands = ("extractdvd",)
    else:
        commands = ("extractraw", "extracthd")

    last_error: DiscImageError | None = None
    for command in commands:
        try:
            checksum = 0
            size = 0
            for block in _chd_blocks(path, details, command):
                checksum = zlib.crc32(block, checksum)
                size += len(block)
            return [DiscPayload(path.name, size, f"{checksum & 0xFFFFFFFF:08X}")]
        except DiscImageError as exc:
            last_error = exc
    raise last_error or DiscImageError("Unable to extract the CHD image.")


__all__ = [
    "CsoReader",
    "DiscImageError",
    "DiscPayload",
    "chd_header_hashes",
    "chd_payloads",
    "chdman_path",
    "cso_payloads",
    "verify_chd_integrity",
]
