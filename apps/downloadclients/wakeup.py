"""Wake-up signal for the in-process download synchronisation worker."""

from __future__ import annotations

import threading

_event = threading.Event()


def wake_download_sync() -> None:
    _event.set()


def wait_download_sync(timeout: float) -> None:
    _event.wait(timeout)
    _event.clear()
