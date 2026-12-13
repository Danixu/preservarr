from apps.core.mixins import SearchListView
from django.utils.translation import gettext_lazy
from apps.history.models import HistoryEvent


class HistoryListView(SearchListView):
    model = HistoryEvent
    nav = "history"
    page_title = gettext_lazy("History")
    page_subtitle = gettext_lazy("Activity across the library")
    search_fields = ["message", "source", "game__title", "user__username"]
    select_related = ["game", "user"]
    empty_message = gettext_lazy("No activity recorded yet.")
    columns = [
        {"label": gettext_lazy("When"), "field": "created_at", "kind": "datetime"},
        {"label": gettext_lazy("Event"), "field": "event_type", "kind": "badge"},
        {"label": gettext_lazy("User"), "field": "user.username"},
        {"label": gettext_lazy("Game"), "field": "game.title"},
        {"label": gettext_lazy("Source"), "field": "source"},
        {"label": gettext_lazy("Message"), "field": "message"},
    ]
