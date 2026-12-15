"""Bounded-memory readable sources for archive members and generated payloads.

The importer uses these objects instead of extracting archive members to a
temporary file before compressing them again.  Readers expose the same small
``read(size)`` interface used by the packing helpers, while ZIP and 7z members
are decompressed on demand in bounded chunks.
"""

from __future__ import annotations

import os
import queue
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

CHUNK_SIZE = 1024 * 1024
# Number of decompressed chunks buffered between py7zr's worker and the
# compressor.  Keeping this small bounds RAM for large 7z members.
_QUEUE_DEPTH = 4
_QUEUE_TIMEOUT = 0.1

try:
    import py7zr
    from py7zr.io import Py7zIO, WriterFactory
except ImportError:  # pragma: no cover - declared in requirements
    py7zr = None
    Py7zIO = object
    WriterFactory = object


class StreamingError(Exception):
    """A streamed payload could not be read or decompressed."""


class StreamPayload:
    """An uncompressed payload that can be opened as a readable stream."""

    def __init__(
        self,
        name: str,
        size: int,
        *,
        crc32: str = "",
        max_bytes: int = 0,
    ):
        self.name = name
        self.size = int(size or 0)
        self.crc32 = (crc32 or "").strip().upper()
        self.max_bytes = int(max_bytes or 0)

    @property
    def stem(self) -> str:
        return Path(self.name).stem

    @property
    def suffix(self) -> str:
        return Path(self.name).suffix

    def exists(self) -> bool:
        return True

    def stat(self):
        return SimpleNamespace(st_size=self.size)

    def open(self):
        raise NotImplementedError


class _BoundedReader:
    """Count bytes read from a stream and enforce the import size limit."""

    def __init__(self, reader, max_bytes: int = 0):
        self._reader = reader
        self._max_bytes = int(max_bytes or 0)
        self._count = 0

    def read(self, size: int = -1):
        data = self._reader.read(size)
        if data:
            self._count += len(data)
            if self._max_bytes and self._count > self._max_bytes:
                raise StreamingError(
                    "The archive expands beyond the configured import size "
                    "limit."
                )
        return data


class IteratorReader:
    """Turn a chunk iterator into a ``read(size)`` stream."""

    def __init__(self, chunks, max_bytes: int = 0):
        self._chunks = iter(chunks)
        self._buffer = bytearray()
        self._eof = False
        self._max_bytes = int(max_bytes or 0)
        self._count = 0

    def _fill(self, target: int | None = None):
        while not self._eof and (target is None or len(self._buffer) < target):
            try:
                chunk = next(self._chunks)
            except StopIteration:
                self._eof = True
                break
            if chunk:
                self._buffer.extend(chunk)

    def read(self, size: int = -1):
        if size is None or size < 0:
            self._fill()
            data = bytes(self._buffer)
            self._buffer.clear()
        elif size == 0:
            return b""
        else:
            self._fill(size)
            count = min(size, len(self._buffer))
            data = bytes(self._buffer[:count])
            del self._buffer[:count]
        if data:
            self._count += len(data)
            if self._max_bytes and self._count > self._max_bytes:
                raise StreamingError(
                    "The payload exceeds the configured import size limit."
                )
        return data


class ZipMemberPayload(StreamPayload):
    """One member of a ZIP archive, decompressed on demand."""

    def __init__(
        self,
        archive_path,
        info: zipfile.ZipInfo,
        name: str | None = None,
        *,
        max_bytes: int = 0,
        single_member: bool | None = None,
    ):
        super().__init__(
            name or Path(info.filename).name,
            info.file_size,
            crc32=f"{info.CRC & 0xFFFFFFFF:08X}",
            max_bytes=max_bytes,
        )
        self.archive_path = Path(archive_path)
        self.member_name = info.filename
        self.header_offset = info.header_offset
        self.container_path = self.archive_path
        self.container_single_member = bool(single_member)

    @contextmanager
    def open(self):
        with zipfile.ZipFile(self.archive_path) as archive:
            try:
                info = archive.getinfo(self.member_name)
            except KeyError:
                info = next(
                    item
                    for item in archive.infolist()
                    if item.header_offset == self.header_offset
                )
            with archive.open(info) as reader:
                yield _BoundedReader(reader, self.max_bytes)


class _StreamClosed(Exception):
    """The consumer stopped reading a 7z member early."""


if py7zr is not None:

    class _QueueWriter(Py7zIO):
        def __init__(self, items: queue.Queue, stop: threading.Event):
            self._items = items
            self._stop = stop
            self._written = 0

        def write(self, data):
            chunk = bytes(data)
            while True:
                if self._stop.is_set():
                    raise _StreamClosed()
                try:
                    self._items.put(("data", chunk), timeout=_QUEUE_TIMEOUT)
                    break
                except queue.Full:
                    continue
            self._written += len(chunk)
            return len(chunk)

        def read(self, size=None):
            return b""

        def seek(self, offset, whence=0):
            return offset

        def flush(self):
            return None

        def size(self):
            return self._written

        def seekable(self):
            return False

    class _SingleWriterFactory(WriterFactory):
        def __init__(self, writer):
            self._writer = writer

        def create(self, filename):
            return self._writer


class _QueueReader:
    def __init__(
        self,
        items: queue.Queue,
        stop: threading.Event,
        max_bytes: int = 0,
    ):
        self._items = items
        self._stop = stop
        self._buffer = bytearray()
        self._eof = False
        self._error = None
        self._max_bytes = int(max_bytes or 0)
        self._count = 0

    def _fail(self):
        error = self._error
        if error is None:
            return
        if error.__class__.__name__ == "UnsupportedCompressionMethodError":
            raise StreamingError(
                "The 7z archive uses a compression method that py7zr cannot "
                "extract. Extract it manually before importing it."
            ) from error
        raise StreamingError(f"Could not read the 7z member: {error}") from error

    def _pull(self):
        while not self._eof and self._error is None:
            kind, value = self._items.get()
            if kind == "data":
                if value:
                    self._buffer.extend(value)
                    return
            elif kind == "error":
                self._error = value
                return
            else:
                self._eof = True
                return

    def read(self, size: int = -1):
        if self._error is not None:
            self._fail()
        if size is None or size < 0:
            while not self._eof and self._error is None:
                self._pull()
            self._fail()
            data = bytes(self._buffer)
            self._buffer.clear()
        elif size == 0:
            return b""
        else:
            while (
                len(self._buffer) < size
                and not self._eof
                and self._error is None
            ):
                self._pull()
            self._fail()
            count = min(size, len(self._buffer))
            data = bytes(self._buffer[:count])
            del self._buffer[:count]
        if data:
            self._count += len(data)
            if self._max_bytes and self._count > self._max_bytes:
                raise StreamingError(
                    "The archive expands beyond the configured import size "
                    "limit."
                )
        return data


class SevenZipMemberPayload(StreamPayload):
    """One member of a 7z archive, streamed through a bounded queue."""

    def __init__(
        self,
        archive_path,
        member_name: str,
        name: str | None = None,
        size: int = 0,
        *,
        crc32: str = "",
        max_bytes: int = 0,
        single_member: bool | None = None,
    ):
        super().__init__(
            name or Path(member_name.replace("\\", "/")).name,
            size,
            crc32=crc32,
            max_bytes=max_bytes,
        )
        self.archive_path = Path(archive_path)
        self.member_name = member_name
        self.container_path = self.archive_path
        self.container_single_member = bool(single_member)

    @contextmanager
    def open(self):
        if py7zr is None:
            raise StreamingError("py7zr is not installed.")
        items: queue.Queue = queue.Queue(maxsize=_QUEUE_DEPTH)
        stop = threading.Event()
        writer = _QueueWriter(items, stop)
        factory = _SingleWriterFactory(writer)
        archive_path = self.archive_path
        member_name = self.member_name

        def produce():
            try:
                with py7zr.SevenZipFile(
                    archive_path, blocksize=CHUNK_SIZE
                ) as archive:
                    archive.extract(targets=[member_name], factory=factory)
            except _StreamClosed:
                return
            except BaseException as exc:  # noqa: BLE001 - forwarded to reader
                if not stop.is_set():
                    while not stop.is_set():
                        try:
                            items.put(("error", exc), timeout=_QUEUE_TIMEOUT)
                            break
                        except queue.Full:
                            continue
                return
            if not stop.is_set():
                while not stop.is_set():
                    try:
                        items.put(("done", None), timeout=_QUEUE_TIMEOUT)
                        break
                    except queue.Full:
                        continue

        thread = threading.Thread(
            target=produce,
            name="preservarr-7z-stream",
            daemon=True,
        )
        thread.start()
        reader = _QueueReader(items, stop, self.max_bytes)
        try:
            yield reader
        finally:
            stop.set()
            # Drain queued chunks so the producer can notice the stop flag
            # and exit without retaining a large queue in memory.
            while True:
                try:
                    items.get_nowait()
                except queue.Empty:
                    break
            thread.join(timeout=5)


@contextmanager
def open_payload_stream(source):
    """Yield a binary stream for a Path or streaming payload."""
    if isinstance(source, (str, os.PathLike)):
        with Path(source).open("rb") as handle:
            yield handle
    else:
        with source.open() as handle:
            yield handle


__all__ = [
    "CHUNK_SIZE",
    "IteratorReader",
    "SevenZipMemberPayload",
    "StreamPayload",
    "StreamingError",
    "ZipMemberPayload",
    "open_payload_stream",
]
