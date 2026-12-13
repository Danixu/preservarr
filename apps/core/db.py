"""Database helpers that are safe to call from workers and tests."""

from __future__ import annotations

from django.db import close_old_connections as _close_old_connections
from django.db import connection


def close_old_connections() -> None:
    """Close stale connections, but never break an active atomic block."""
    if connection.in_atomic_block:
        return
    _close_old_connections()
