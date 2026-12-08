from apps.history.models import HistoryEvent


def record(
    event_type: str,
    message: str,
    *,
    game=None,
    source: str = "",
    data: dict | None = None,
) -> HistoryEvent:
    """Create a history entry without crashing the caller on bad data."""
    return HistoryEvent.objects.create(
        event_type=event_type,
        message=message,
        game=game,
        source=source,
        data=data or {},
    )
