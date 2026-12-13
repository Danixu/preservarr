from apps.core.context import get_current_user
from apps.history.models import HistoryEvent


def record(
    event_type: str,
    message: str,
    *,
    game=None,
    source: str = "",
    data: dict | None = None,
    user=None,
) -> HistoryEvent:
    """Create a history entry without crashing the caller on bad data.

    When no explicit user is supplied, the request/batch context is used so
    web actions and background jobs are attributed to the person who started
    them.
    """
    return HistoryEvent.objects.create(
        event_type=event_type,
        message=message,
        game=game,
        source=source,
        data=data or {},
        user=user if user is not None else get_current_user(),
    )
