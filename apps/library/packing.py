"""Packing helpers used when importing downloads into the library."""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from apps.platforms.formats import CHD_CODEC_VALUES

try:
    import lz4.block
except ImportError:  # pragma: no cover - declared in requirements
    lz4 = None

try:
    import py7zr
except ImportError:  # pragma: no cover - declared in requirements
    py7zr = None

CSO_BLOCK_SIZE = 2048
CSO_INDEX_MASK = 0x7FFFFFFF
CHD_TMP_SUFFIX = ".chd-tmp"
DEFAULT_CHD_TIMEOUT = 14400


class PackingError(Exception):
    """The requested destination format could not be produced."""


def _temporary(path: Path) -> Path:
    return path.with_name(f"{path.name}.part")


def _finish(temp: Path, destination: Path) -> Path:
    os.replace(temp, destination)
    return destination


def _is_path(value) -> bool:
    return isinstance(value, (str, os.PathLike))


@contextmanager
def _open_source(source):
    """Yield a binary reader and its size for a path or stream payload."""
    if _is_path(source):
        path = Path(source)
        size = path.stat().st_size
        with path.open("rb") as handle:
            yield handle, size
    else:
        size = int(getattr(source, "size", 0))
        with source.open() as handle:
            yield handle, size


class _KnownSizeReader(io.BufferedIOBase):
    """Minimal buffered stream for py7zr.writef() over a non-seekable source.

    py7zr only uses tell()/seek() to learn the stream length before reading it
    forward in blocks; the source itself is never rewound.
    """

    def __init__(self, stream, size: int):
        self._stream = stream
        self._size = int(size)
        self._pos = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        data = self._stream.read(size)
        self._pos += len(data)
        return data

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_END and offset == 0:
            return self._size
        if whence == io.SEEK_SET and offset == self._pos:
            return self._pos
        raise io.UnsupportedOperation("Stream source is not seekable.")


def pack_zip(payload, destination: Path, member: str, level: int) -> Path:
    temp = _temporary(destination)
    try:
        with zipfile.ZipFile(
            temp,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=max(0, min(9, level)),
        ) as archive:
            if _is_path(payload):
                archive.write(payload, arcname=member)
            else:
                with _open_source(payload) as (reader, _size):
                    with archive.open(member, "w") as writer:
                        shutil.copyfileobj(
                            reader, writer, length=1024 * 1024
                        )
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    return _finish(temp, destination)


def pack_7z(payload, destination: Path, member: str, level: int) -> Path:
    if py7zr is None:
        raise PackingError("py7zr is not installed.")
    temp = _temporary(destination)
    try:
        filters = [{"id": py7zr.FILTER_LZMA2, "preset": max(0, min(9, level))}]
        with py7zr.SevenZipFile(
            temp, "w", filters=filters, blocksize=1024 * 1024
        ) as archive:
            if _is_path(payload):
                archive.write(payload, arcname=member)
            else:
                with _open_source(payload) as (reader, size):
                    archive.writef(
                        _KnownSizeReader(reader, size), arcname=member
                    )
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    return _finish(temp, destination)


def pack_cso(source: Path, destination: Path, level: int) -> Path:
    return _pack_iso_blocks(
        source, destination, b"CISO", "zlib", level
    )


def pack_zso(source: Path, destination: Path, level: int) -> Path:
    if lz4 is None:
        raise PackingError("lz4 is not installed.")
    return _pack_iso_blocks(
        source, destination, b"ZISO", "lz4", level
    )


def _align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def _cso_index_shift(total_size: int, block_count: int) -> int:
    """Smallest index shift that keeps every offset in 31 bits."""
    header_size = 24
    index_size = (block_count + 1) * 4
    shift = max(0, (header_size + index_size + total_size).bit_length() - 31)
    while True:
        alignment = 1 << shift
        start = _align_up(header_size + index_size, alignment)
        worst_case = (
            start + total_size + (block_count + 1) * (alignment - 1)
        )
        if (worst_case >> shift) <= CSO_INDEX_MASK:
            return shift
        shift += 1


def _pack_iso_blocks(
    source, destination: Path, magic: bytes, codec: str, level: int
) -> Path:
    temp = _temporary(destination)
    try:
        with _open_source(source) as (reader, total_size):
            block_count = (total_size + CSO_BLOCK_SIZE - 1) // CSO_BLOCK_SIZE
            header_size = 24
            index_size = (block_count + 1) * 4
            shift = _cso_index_shift(total_size, block_count)
            alignment = 1 << shift
            data_start = _align_up(header_size + index_size, alignment)

            with temp.open("wb") as writer:
                writer.write(
                    struct.pack(
                        "<4sIQIBB2x",
                        magic,
                        header_size,
                        total_size,
                        CSO_BLOCK_SIZE,
                        1,
                        shift,
                    )
                )
                writer.write(b"\x00" * index_size)
                writer.write(
                    b"\x00" * (data_start - header_size - index_size)
                )

                offsets: list[int] = []
                position = data_start
                while True:
                    raw = reader.read(CSO_BLOCK_SIZE)
                    if not raw:
                        break
                    if codec == "zlib":
                        compressor = zlib.compressobj(
                            max(0, min(9, level)), zlib.DEFLATED, -15
                        )
                        compressed = (
                            compressor.compress(raw) + compressor.flush()
                        )
                    else:
                        compressed = lz4.block.compress(
                            raw, store_size=False
                        )
                    plain = len(compressed) >= len(raw)
                    payload = raw if plain else compressed

                    padding = (-position) % alignment
                    if padding:
                        writer.write(b"\x00" * padding)
                        position += padding
                    entry = position >> shift
                    if entry > CSO_INDEX_MASK:
                        raise PackingError(
                            "CSO/ZSO index exceeds the 31-bit offset limit."
                        )
                    # The high bit belongs to the block starting at this
                    # offset.
                    offsets.append(entry | (0x80000000 if plain else 0))
                    writer.write(payload)
                    position += len(payload)

                if len(offsets) != block_count:
                    raise PackingError(
                        "CSO/ZSO block count changed while packing."
                    )
                # The terminating offset is also scaled down by the shift,
                # so pad the end until it is an exact multiple of alignment.
                padding = (-position) % alignment
                if padding:
                    writer.write(b"\x00" * padding)
                    position += padding
                offsets.append(position >> shift)
                writer.seek(header_size)
                writer.write(struct.pack(f"<{len(offsets)}I", *offsets))
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return _finish(temp, destination)


def pack_chd(
    source: Path,
    destination: Path,
    codecs=None,
    *,
    timeout: int | None = None,
) -> Path:
    executable = shutil.which("chdman")
    if not executable:
        raise PackingError("chdman is not installed (install MAME tools).")
    suffix = source.suffix.lower()
    if suffix == ".cue":
        command = "createcd"
    elif suffix == ".iso":
        command = "createdvd"
    else:
        raise PackingError(
            "CHD import supports ISO and CUE sources only."
        )

    codecs = [codec for codec in (codecs or []) if codec]
    unknown = [
        codec for codec in codecs if codec not in CHD_CODEC_VALUES
    ]
    if unknown:
        raise PackingError(
            f"Unknown CHD compression codec: {', '.join(unknown)}."
        )
    if command == "createdvd" and any(
        codec.startswith("cd") for codec in codecs
    ):
        raise PackingError(
            "CD compression codecs (cdzl, cdzs, cdlz, cdfl) only work "
            "with CUE/CD images."
        )

    temp = destination.with_name(destination.name + CHD_TMP_SUFFIX)
    arguments = [
        executable,
        command,
        "-i",
        str(source),
        "-o",
        str(temp),
        "-f",
    ]
    if codecs:
        arguments.extend(["-c", ",".join(codecs)])
    temp.unlink(missing_ok=True)
    if timeout is None:
        from django.conf import settings

        timeout = max(
            60,
            int(
                getattr(
                    settings, "PRESERVARR_CHD_TIMEOUT", DEFAULT_CHD_TIMEOUT
                )
            ),
        )
    try:
        result = subprocess.run(
            arguments,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(
            "chdman timed out while creating the image."
        ) from exc
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(f"Could not run chdman: {exc}") from exc
    if result.returncode != 0 or not temp.exists():
        temp.unlink(missing_ok=True)
        message = (result.stderr or result.stdout).strip()
        raise PackingError(f"chdman failed: {message}")
    return _finish(temp, destination)


__all__ = [
    "PackingError",
    "pack_7z",
    "pack_chd",
    "pack_cso",
    "pack_zip",
    "pack_zso",
]
