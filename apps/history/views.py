from django.utils.translation import gettext_lazy

from apps.core.mixins import SearchListView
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

    def get_queryset(self):
        queryset = super().get_queryset()
        event_type = self.request.GET.get("event_type", "")
        if event_type in HistoryEvent.EventType.values:
            queryset = queryset.filter(event_type=event_type)
        source = self.request.GET.get("source", "").strip()
        if source:
            queryset = queryset.filter(source=source)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        sources = (
            HistoryEvent.objects.exclude(source="")
            .values_list("source", flat=True)
            .distinct()
            .order_by("source")[:50]
        )
        context["extra_filters"] = [
            {
                "param": "event_type",
                "label": gettext_lazy("Event"),
                "all_label": gettext_lazy("All events"),
                "choices": list(HistoryEvent.EventType.choices),
                "value": self.request.GET.get("event_type", ""),
            },
            {
                "param": "source",
                "label": gettext_lazy("Source"),
                "all_label": gettext_lazy("All sources"),
                "choices": [(source, source) for source in sources],
                "value": self.request.GET.get("source", ""),
            },
        ]
        return context
