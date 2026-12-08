from apps.core.mixins import SearchListView
from apps.history.models import HistoryEvent


class HistoryListView(SearchListView):
    model = HistoryEvent
    nav = "history"
    page_title = "History"
    page_subtitle = "Activity across the library"
    search_fields = ["message", "source", "game__title"]
    select_related = ["game"]
    empty_message = "No activity recorded yet."
    columns = [
        {"label": "When", "field": "created_at", "kind": "datetime"},
        {"label": "Event", "field": "event_type", "kind": "badge"},
        {"label": "Game", "field": "game.title"},
        {"label": "Source", "field": "source"},
        {"label": "Message", "field": "message"},
    ]
