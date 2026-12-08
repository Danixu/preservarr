from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import DetailView, ListView

from apps.core.mixins import (
    PageMixin,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.games.covers import fetch_cover_for_game, update_platform_covers
from apps.games.forms import GameForm
from apps.games.models import Game
from apps.games.regions import (
    REGION_LABELS,
    effective_region_priority,
    one_game_one_rom_ids,
)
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
        self.region_priority = effective_region_priority(self.platform)
        self.show_all_variants = request.GET.get("variants") == "all"
        self.one_game_one_rom = bool(self.region_priority) and not self.show_all_variants
        self.one_game_one_rom_ids = (
            one_game_one_rom_ids(self.platform, self.region_priority)
            if self.one_game_one_rom
            else None
        )
        return super().dispatch(request, *args, **kwargs)

    def base_queryset(self):
        queryset = Game.objects.filter(platform=self.platform)
        if self.one_game_one_rom_ids is not None:
            queryset = queryset.filter(pk__in=self.one_game_one_rom_ids)
        return queryset

    def get_active_filter(self) -> str:
        status = self.request.GET.get("status", "all")
        return status if status in {"all", "owned", "missing", "downloading"} else "all"

    def get_view_mode(self) -> str:
        view = self.request.GET.get("view", "posters")
        return view if view in {"posters", "table"} else "posters"

    def get_queryset(self):
        queryset = (
            self.base_queryset()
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
        counts = self.base_queryset().aggregate(
            total=Count("id"),
            owned=Count("id", filter=Q(status=Game.Status.IMPORTED)),
            missing=Count("id", filter=Q(status__in=MISSING_STATUSES)),
            downloading=Count("id", filter=Q(status=Game.Status.DOWNLOADING)),
        )
        params = self.request.GET.copy()
        params.pop("view", None)
        params.pop("page", None)
        region_params = params.copy()
        region_params.pop("variants", None)
        context.update(
            {
                "platform": self.platform,
                "counts": counts,
                "active_filter": self.get_active_filter(),
                "view_mode": self.get_view_mode(),
                "query_string": params.urlencode(),
                "region_query_string": region_params.urlencode(),
                "region_priority": self.region_priority,
                "region_priority_labels": [
                    REGION_LABELS.get(code, code.title())
                    for code in self.region_priority
                ],
                "one_game_one_rom": self.one_game_one_rom,
                "show_all_variants": self.show_all_variants,
                "search_query": self.request.GET.get("q", ""),
                "page_title": self.platform.name,
                "page_subtitle": "Browse the platform catalogue",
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


class GameCoverUpdateView(View):
    """Download or force-refresh the cover of a single game."""

    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(Game, pk=pk)
        force = request.POST.get("force") == "1"
        had_cover = bool(game.cover_url)
        updated = fetch_cover_for_game(game, force=force)

        if updated:
            messages.success(
                request,
                f"Cover updated for {game.title}."
                if force
                else f"Cover added for {game.title}.",
            )
        elif force and had_cover and not game.cover_url:
            messages.warning(
                request,
                "The broken cover was removed, but no replacement was found.",
            )
        elif force:
            messages.info(
                request, f"No alternative cover found for {game.title}."
            )
        elif game.cover_url:
            messages.info(request, f"{game.title} already has a cover.")
        else:
            messages.warning(
                request, f"No cover found for {game.title}."
            )
        return redirect("games:detail", pk=game.pk)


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
        game_ids = request.POST.getlist("game_ids")
        if not game_ids:
            messages.info(request, "There are no games on this page to update.")
            return redirect("games:platform", pk=platform.pk)
        result = update_platform_covers(
            platform, only_missing=False, game_ids=game_ids
        )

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
        elif result.get("updated") or result.get("broken"):
            details = []
            if result.get("updated"):
                details.append(
                    f"{result['updated']} cover"
                    f"{'' if result['updated'] == 1 else 's'} added/repaired"
                )
            if result.get("broken"):
                details.append(
                    f"{result['broken']} broken cover"
                    f"{'' if result['broken'] == 1 else 's'} removed"
                )
            messages.success(
                request,
                f"{platform.name}: " + ", ".join(details) + ".",
            )
        else:
            messages.info(
                request,
                f"No missing or broken covers found for {platform.name}.",
            )
        return redirect("games:platform", pk=platform.pk)


class GameDeleteView(PreservarrDeleteView):
    model = Game
    nav = "games"
    page_title = "Delete game"
    success_url = reverse_lazy("games:list")
    success_message = "Game deleted."
