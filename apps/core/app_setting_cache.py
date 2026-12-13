"""Request/job-scoped cache for the singleton ``AppSetting`` row.

The settings row is read from many places during a single request: context
processors, middleware, 1G1R helpers and views. Caching it only for the
duration of the request keeps those reads cheap without making settings stale
across requests or across Gunicorn workers.
"""

from __future__ import annotations

from contextvars import ContextVar

_state: ContextVar[dict | None] = ContextVar(
    "preservarr_app_setting_cache", default=None
)


def enable_app_setting_cache():
    """Start caching settings in the current request or job context."""
    return _state.set({})


def disable_app_setting_cache(token) -> None:
    _state.reset(token)


def get_cached_app_setting():
    state = _state.get()
    if state is None:
        return None
    return state.get("instance")


def set_cached_app_setting(instance) -> None:
    state = _state.get()
    if state is not None:
        state["instance"] = instance


def invalidate_app_setting_cache() -> None:
    state = _state.get()
    if state is not None:
        state.pop("instance", None)
