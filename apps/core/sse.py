"""Small Server-Sent Events helpers for near-real-time page updates."""

from __future__ import annotations

import json
import time
from collections.abc import Callable

from django.http import StreamingHttpResponse
from django.utils import translation


def sse_response(generator) -> StreamingHttpResponse:
    # Streaming generators run after LocaleMiddleware has torn down the
    # request language, so re-activate it while snapshots are produced.
    language = translation.get_language()

    def stream():
        with translation.override(language):
            yield from generator

    response = StreamingHttpResponse(
        stream(), content_type="text/event-stream"
    )
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


def snapshot_stream(
    snapshot: Callable[[], dict],
    *,
    interval: float = 1.0,
    heartbeat: float = 5.0,
    max_seconds: float = 30.0,
):
    """Send a ``snapshot`` event whenever the payload changes."""
    last_payload = None
    started = time.monotonic()
    last_heartbeat = started
    try:
        yield "retry: 3000\n\n"
        while time.monotonic() - started < max_seconds:
            try:
                payload = json.dumps(
                    snapshot(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                    default=str,
                )
            except Exception as exc:  # noqa: BLE001 - keep the stream alive
                payload = json.dumps({"error": str(exc)})
            if payload != last_payload:
                yield f"event: snapshot\ndata: {payload}\n\n"
                last_payload = payload
            now = time.monotonic()
            if now - last_heartbeat >= heartbeat:
                yield ": ping\n\n"
                last_heartbeat = now
            time.sleep(interval)
    except (GeneratorExit, BrokenPipeError, ConnectionResetError):
        return


__all__ = ["snapshot_stream", "sse_response"]
