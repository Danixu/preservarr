"""Database helpers that are safe to call from workers and tests."""

from __future__ import annotations

from django.db import close_old_connections as _close_old_connections
from django.db import connection


def close_old_connections() -> None:
    """Close stale connections, but never break an active atomic block."""
    if connection.in_atomic_block:
        return
    _close_old_connections()


def release_connection() -> None:
    """Close this thread's connection even if it is still fresh.

    ``close_old_connections`` keeps a healthy connection until its
    ``CONN_MAX_AGE`` expires.  Long-lived worker loops and executor threads
    call this when an iteration finishes so they do not keep a PostgreSQL
    session open while idle.
    """
    if connection.in_atomic_block:
        return
    connection.close()
