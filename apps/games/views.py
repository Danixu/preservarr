from django.db.models import Count, Sum
from django.urls import reverse_lazy
from django.views.generic import DetailView

from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.games.forms import GameForm
from apps.games.models import Game
from apps.history.models import HistoryEvent


class GameListView(SearchListView):
    model = Game
    nav = "games"
    page_title = "Games"
    page_subtitle = "Everything Preservarr is tracking"
    search_fields = ["title", "developer", "publisher", "platform__name"]
    select_related = ["platform"]
    add_url_name = "games:add"
    add_label = "Add game"
    row_url_name = "games:detail"
    edit_url_name = "games:edit"
    delete_url_name = "games:delete"
    empty_message = "No games in the library. Add a game or seed the demo data."
    columns = [
        {"label": "Game", "field": "title", "subfield": "platform.name"},
        {"label": "Region", "field": "region"},
        {"label": "Year", "field": "release_year"},
        {"label": "Status", "field": "status", "kind": "badge"},
        {"label": "Files", "field": "file_count", "kind": "number"},
        {"label": "Size", "field": "total_size", "kind": "bytes"},
        {"label": "Monitored", "field": "monitored", "kind": "bool"},
    ]

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(
                file_count=Count("files", distinct=True),
                total_size=Sum("files__size_bytes"),
            )
            .order_by("sort_title", "title")
        )


class GameDetailView(PageMixin, DetailView):
    model = Game
    template_name = "games/detail.html"
    nav = "games"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        game = self.object
        context.update(
            {
                "page_title": game.title,
                "page_subtitle": f"{game.platform.name} · {game.get_region_display()}",
                "files": game.files.select_related("root"),
                "history": HistoryEvent.objects.filter(game=game).select_related("game")[:20],
                "related_games": Game.objects.filter(platform=game.platform)
                .exclude(pk=game.pk)
                .select_related("platform")[:6],
            }
        )
        return context


class GameCreateView(PreservarrCreateView):
    model = Game
    form_class = GameForm
    nav = "games"
    page_title = "Add game"
    page_subtitle = "Track a new game in the library"
    cancel_url_name = "games:list"


class GameUpdateView(PreservarrUpdateView):
    model = Game
    form_class = GameForm
    nav = "games"
    page_title = "Edit game"
    cancel_url_name = "games:list"


class GameDeleteView(PreservarrDeleteView):
    model = Game
    nav = "games"
    page_title = "Delete game"
    success_url = reverse_lazy("games:list")
    success_message = "Game deleted."
