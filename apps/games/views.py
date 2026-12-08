from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import DetailView, ListView

from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.games.covers import fetch_cover_for_game, update_platform_covers
from apps.games.forms import GameForm
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.platforms.models import Platform

# "Missing" groups wanted and missing games, since both mean "not in the library".
MISSING_STATUSES = (Game.Status.WANTED, Game.Status.MISSING)


class GamePlatformIndexView(PageMixin, ListView):
    """Games section landing page: browse the catalogue by platform."""

    model = Platform
    template_name = "games/platform_index.html"
    paginate_by = 24
    nav = "games"
    page_title = "Games"
    page_subtitle = "Choose a platform to browse its catalogue"

    def get_queryset(self):
        queryset = (
            Platform.objects.filter(managed=True)
            .annotate(
                game_count=Count("games", distinct=True),
                owned_count=Count(
                    "games",
                    filter=Q(games__status=Game.Status.IMPORTED),
                    distinct=True,
                ),
                missing_count=Count(
                    "games",
                    filter=Q(games__status__in=MISSING_STATUSES),
                    distinct=True,
                ),
                downloading_count=Count(
                    "games",
                    filter=Q(games__status=Game.Status.DOWNLOADING),
                    distinct=True,
                ),
            )
            .order_by("sort_order", "name")
        )
        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query) | Q(manufacturer__icontains=query)
            )
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "search_query": self.request.GET.get("q", ""),
                "add_game_url": reverse("games:add"),
                "manage_platforms_url": reverse("platforms:list"),
            }
        )
        return context


class PlatformGamesView(PageMixin, ListView):
    """Catalogue of a single platform with owned/missing/downloading filters."""

    model = Game
    template_name = "games/platform_games.html"
    paginate_by = 60
    nav = "games"

    def dispatch(self, request, *args, **kwargs):
        self.platform = get_object_or_404(Platform, pk=kwargs["pk"], managed=True)
        return super().dispatch(request, *args, **kwargs)

    def get_active_filter(self) -> str:
        status = self.request.GET.get("status", "all")
        return status if status in {"all", "owned", "missing", "downloading"} else "all"

    def get_queryset(self):
        queryset = (
            Game.objects.filter(platform=self.platform)
            .select_related("platform")
            .annotate(file_count=Count("files", distinct=True))
        )
        active_filter = self.get_active_filter()

        if active_filter == "owned":
            queryset = queryset.filter(status=Game.Status.IMPORTED)
        elif active_filter == "missing":
            queryset = queryset.filter(status__in=MISSING_STATUSES)
        elif active_filter == "downloading":
            queryset = queryset.filter(status=Game.Status.DOWNLOADING)

        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(title__icontains=query)
                | Q(developer__icontains=query)
                | Q(publisher__icontains=query)
            )
        return queryset.order_by("sort_title", "title")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        counts = Game.objects.filter(platform=self.platform).aggregate(
            total=Count("id"),
            owned=Count("id", filter=Q(status=Game.Status.IMPORTED)),
            missing=Count("id", filter=Q(status__in=MISSING_STATUSES)),
            downloading=Count("id", filter=Q(status=Game.Status.DOWNLOADING)),
        )
        context.update(
            {
                "platform": self.platform,
                "counts": counts,
                "active_filter": self.get_active_filter(),
                "search_query": self.request.GET.get("q", ""),
                "page_title": self.platform.name,
                "page_subtitle": "Browse the platform catalogue",
                "add_game_url": f"{reverse('games:add')}?platform={self.platform.pk}",
            }
        )
        return context


class GameSearchView(SearchListView):
    model = Game
    nav = "games"
    page_title = "Search games"
    page_subtitle = "Results across every platform"
    search_fields = ["title", "developer", "publisher", "platform__name"]
    select_related = ["platform"]
    empty_message = "Search for a game by title, platform, developer or publisher."
    columns = [
        {"label": "Game", "field": "title", "subfield": "platform.name"},
        {"label": "Region", "field": "region"},
        {"label": "Year", "field": "release_year"},
        {"label": "Status", "field": "status", "kind": "badge"},
        {"label": "Files", "field": "file_count", "kind": "number"},
        {"label": "Size", "field": "total_size", "kind": "bytes"},
    ]

    def get_queryset(self):
        queryset = (
            Game.objects.select_related("platform")
            .annotate(
                file_count=Count("files", distinct=True),
                total_size=Sum("files__size_bytes"),
            )
            .order_by("sort_title", "title")
        )
        query = self.request.GET.get("q", "").strip()
        if not query:
            return queryset.none()
        return queryset.filter(
            Q(title__icontains=query)
            | Q(developer__icontains=query)
            | Q(publisher__icontains=query)
            | Q(platform__name__icontains=query)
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

    def get_initial(self):
        initial = super().get_initial()
        platform_id = self.request.GET.get("platform")
        if platform_id and Platform.objects.filter(pk=platform_id).exists():
            initial["platform"] = platform_id
        return initial

    def form_valid(self, form):
        response = super().form_valid(form)
        fetch_cover_for_game(self.object)
        return response


class GameUpdateView(PreservarrUpdateView):
    model = Game
    form_class = GameForm
    nav = "games"
    page_title = "Edit game"
    cancel_url_name = "games:list"

    def form_valid(self, form):
        response = super().form_valid(form)
        fetch_cover_for_game(self.object)
        return response


class PlatformCoverUpdateView(View):
    """Fetch missing covers for every game on a platform."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        result = update_platform_covers(platform)

        if result["error"] == "unsupported":
            messages.warning(
                request,
                f"No cover source is available for {platform.name} yet.",
            )
        elif result["error"] == "disabled":
            messages.warning(request, "Cover downloads are disabled in Settings.")
        elif result["error"]:
            messages.error(
                request,
                f"Could not download covers for {platform.name}: {result['error']}",
            )
        elif result["updated"]:
            messages.success(
                request,
                f"Added {result['updated']} cover"
                f"{'' if result['updated'] == 1 else 's'} to {platform.name}.",
            )
        else:
            messages.info(
                request,
                f"No missing covers found for {platform.name}.",
            )
        return redirect("games:platform", pk=platform.pk)


class GameDeleteView(PreservarrDeleteView):
    model = Game
    nav = "games"
    page_title = "Delete game"
    success_url = reverse_lazy("games:list")
    success_message = "Game deleted."
