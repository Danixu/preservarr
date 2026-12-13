"""Request-independent context shared with services and background jobs."""

from contextvars import ContextVar

_current_user = ContextVar("preservarr_current_user", default=None)


def set_current_user(user):
    """Set the user for the current execution context and return a token."""
    return _current_user.set(user)


def reset_current_user(token) -> None:
    _current_user.reset(token)


def get_current_user():
    return _current_user.get()
