"""Packing helpers used when importing downloads into the library."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import zipfile
import zlib
from pathlib import Path

try:
    import lz4.block
except ImportError:  # pragma: no cover - declared in requirements
    lz4 = None

try:
    import py7zr
except ImportError:  # pragma: no cover - declared in requirements
    py7zr = None

CSO_BLOCK_SIZE = 2048
CSO_MAX_OFFSET = 0x7FFFFFFF
CHD_TMP_SUFFIX = ".chd-tmp"


class PackingError(Exception):
    """The requested destination format could not be produced."""


def _temporary(path: Path) -> Path:
    return path.with_name(f"{path.name}.part")


def _finish(temp: Path, destination: Path) -> Path:
    os.replace(temp, destination)
    return destination


def pack_zip(payload: Path, destination: Path, member: str, level: int) -> Path:
    temp = _temporary(destination)
    try:
        with zipfile.ZipFile(
            temp,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=max(0, min(9, level)),
        ) as archive:
            archive.write(payload, arcname=member)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    return _finish(temp, destination)


def pack_7z(payload: Path, destination: Path, member: str, level: int) -> Path:
    if py7zr is None:
        raise PackingError("py7zr is not installed.")
    temp = _temporary(destination)
    try:
        filters = [{"id": py7zr.FILTER_LZMA2, "preset": max(0, min(9, level))}]
        with py7zr.SevenZipFile(temp, "w", filters=filters) as archive:
            archive.write(payload, arcname=member)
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


def _pack_iso_blocks(
    source: Path, destination: Path, magic: bytes, codec: str, level: int
) -> Path:
    total_size = source.stat().st_size
    if total_size > CSO_MAX_OFFSET:
        raise PackingError("CSO/ZSO cannot store images larger than 2 GB.")

    entries: list[tuple[bool, bytes]] = []
    with source.open("rb") as handle:
        while True:
            raw = handle.read(CSO_BLOCK_SIZE)
            if not raw:
                break
            if codec == "zlib":
                compressor = zlib.compressobj(
                    max(0, min(9, level)), zlib.DEFLATED, -15
                )
                compressed = compressor.compress(raw) + compressor.flush()
            else:
                compressed = lz4.block.compress(raw, store_size=False)
            if len(compressed) >= len(raw):
                entries.append((True, raw))
            else:
                entries.append((False, compressed))

    header_size = 24
    index_size = (len(entries) + 1) * 4
    offset = header_size + index_size
    offsets = [offset]
    body: list[bytes] = []
    for plain, payload in entries:
        body.append(payload)
        offset += len(payload)
        if offset > CSO_MAX_OFFSET:
            raise PackingError("CSO/ZSO index exceeds the 31-bit offset limit.")
        offsets.append(offset | (0x80000000 if plain else 0))

    header = struct.pack(
        "<4sIQIBB2x", magic, header_size, total_size, CSO_BLOCK_SIZE, 1, 0
    )
    index = struct.pack(f"<{len(offsets)}I", *offsets)
    temp = _temporary(destination)
    try:
        with temp.open("wb") as handle:
            handle.write(header)
            handle.write(index)
            for payload in body:
                handle.write(payload)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise PackingError(str(exc)) from exc
    return _finish(temp, destination)


def pack_chd(source: Path, destination: Path) -> Path:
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

    temp = destination.with_name(destination.name + CHD_TMP_SUFFIX)
    temp.unlink(missing_ok=True)
    result = subprocess.run(
        [executable, command, "-i", str(source), "-o", str(temp), "-f"],
        capture_output=True,
        text=True,
        check=False,
    )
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
