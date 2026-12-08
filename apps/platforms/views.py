from django.db.models import Count
from django.urls import reverse_lazy
from django.views.generic import DetailView

from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.platforms.forms import PlatformForm
from apps.platforms.models import Platform


class PlatformListView(SearchListView):
    model = Platform
    nav = "platforms"
    page_title = "Platforms"
    page_subtitle = "Consoles and systems tracked by the library"
    search_fields = ["name", "manufacturer"]
    add_url_name = "platforms:add"
    add_label = "Add platform"
    row_url_name = "platforms:detail"
    edit_url_name = "platforms:edit"
    delete_url_name = "platforms:delete"
    empty_message = "No platforms yet. Add the consoles you want to preserve."
    columns = [
        {"label": "Platform", "field": "name"},
        {"label": "Manufacturer", "field": "manufacturer"},
        {"label": "Generation", "field": "generation"},
        {"label": "ROM extensions", "field": "extensions"},
        {"label": "Games", "field": "game_count", "kind": "number"},
        {"label": "Monitored", "field": "monitored", "kind": "bool"},
    ]

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(game_count=Count("games"))
            .order_by("sort_order", "name")
        )


class PlatformDetailView(PageMixin, DetailView):
    model = Platform
    template_name = "platforms/detail.html"
    nav = "platforms"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        platform = self.object
        context.update(
            {
                "page_title": platform.name,
                "page_subtitle": platform.manufacturer or "Platform details",
                "games": platform.games.select_related("platform").order_by("title"),
                "root_folders": platform.root_folders.all(),
                "file_count": sum(game.files.count() for game in platform.games.all()),
            }
        )
        return context


class PlatformCreateView(PreservarrCreateView):
    model = Platform
    form_class = PlatformForm
    nav = "platforms"
    page_title = "Add platform"
    page_subtitle = "Register a console or system"
    cancel_url_name = "platforms:list"


class PlatformUpdateView(PreservarrUpdateView):
    model = Platform
    form_class = PlatformForm
    nav = "platforms"
    page_title = "Edit platform"
    cancel_url_name = "platforms:list"


class PlatformDeleteView(PreservarrDeleteView):
    model = Platform
    nav = "platforms"
    page_title = "Delete platform"
    success_url = reverse_lazy("platforms:list")
    success_message = "Platform deleted."
