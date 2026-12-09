from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.contrib import messages
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import DetailView, ListView

from apps.core.mixins import PageMixin, PreservarrUpdateView, SearchListView
from apps.core.models import AppSetting
from apps.dats.sync import sync_platform_dat
from apps.games.models import Game
from apps.games.regions import (
    DEFAULT_REGION_PRIORITY,
    REGION_CHOICES,
    normalize_region_priority,
)
from apps.library.models import GameFile
from apps.library.services import ensure_platform_root, platform_library_path
from apps.platforms.forms import PlatformForm
from apps.platforms.models import Platform


class PlatformListView(SearchListView):
    model = Platform
    template_name = "platforms/list.html"
    nav = "platforms"
    page_title = gettext_lazy("Platforms")
    page_subtitle = gettext_lazy("Consoles and systems managed by the library")
    search_fields = ["name", "manufacturer"]
    empty_message = gettext_lazy("You are not managing any platform yet.")
    columns = []

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(managed=True)
            .annotate(game_count=Count("games", distinct=True))
            .order_by("sort_order", "name")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "catalog_url": reverse("platforms:catalog"),
                "managed_count": Platform.objects.filter(managed=True).count(),
                "available_count": Platform.objects.filter(managed=False).count(),
            }
        )
        return context


class PlatformCatalogView(PageMixin, ListView):
    """All platforms supported by RomM, with an option to manage each one."""

    model = Platform
    template_name = "platforms/catalog.html"
    paginate_by = 60
    nav = "platforms"
    page_title = gettext_lazy("Platform catalog")
    page_subtitle = gettext_lazy("Every platform supported by RomM — add the ones you want to manage")

    def get_active_filter(self) -> str:
        status = self.request.GET.get("status", "all")
        return status if status in {"all", "managed", "available"} else "all"

    def get_queryset(self):
        queryset = Platform.objects.all()
        active_filter = self.get_active_filter()
        if active_filter == "managed":
            queryset = queryset.filter(managed=True)
        elif active_filter == "available":
            queryset = queryset.filter(managed=False)

        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query)
                | Q(manufacturer__icontains=query)
                | Q(slug__icontains=query)
            )

        if active_filter == "all":
            return queryset.order_by("-managed", "sort_order", "name")
        return queryset.order_by("sort_order", "name")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "active_filter": self.get_active_filter(),
                "search_query": self.request.GET.get("q", ""),
                "managed_count": Platform.objects.filter(managed=True).count(),
                "available_count": Platform.objects.filter(managed=False).count(),
                "total_count": Platform.objects.count(),
                "list_url": reverse("platforms:list"),
            }
        )
        return context


class PlatformDetailView(PageMixin, DetailView):
    model = Platform
    template_name = "platforms/detail.html"
    nav = "platforms"

    def get_queryset(self):
        return Platform.objects.filter(managed=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        platform = self.object
        root = platform.root_folders.order_by("pk").first()
        context.update(
            {
                "page_title": platform.name,
                "page_subtitle": platform.manufacturer or _("Platform details"),
                "games": platform.games.select_related("platform").order_by(
                    "sort_title", "title"
                )[:10],
                "game_count": platform.games.count(),
                "root": root,
                "root_folders": platform.root_folders.all(),
                "destination_path": platform_library_path(platform),
                "file_count": GameFile.objects.filter(
                    game__platform=platform
                ).count(),
            }
        )
        return context


class PlatformUpdateView(PreservarrUpdateView):
    model = Platform
    form_class = PlatformForm
    template_name = "platforms/form.html"
    nav = "platforms"
    page_title = gettext_lazy("Edit platform")
    cancel_url_name = "platforms:list"

    def get_queryset(self):
        return Platform.objects.filter(managed=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context.get("form")
        regions = []
        if form is not None:
            regions = normalize_region_priority(
                form["regions_order"].value() or ""
            )
        if not regions:
            regions = normalize_region_priority(
                self.object.one_game_one_rom_regions
            )
        if not regions:
            regions = normalize_region_priority(
                AppSetting.get_solo().one_game_one_rom_regions
            )
        context.update(
            {
                "region_choices": REGION_CHOICES,
                "selected_regions": regions,
                "global_regions": normalize_region_priority(
                    AppSetting.get_solo().one_game_one_rom_regions
                )
                or DEFAULT_REGION_PRIORITY,
            }
        )
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        ensure_platform_root(self.object)
        from apps.dats.game_sync import reapply_one_game_one_rom

        result = reapply_one_game_one_rom(self.object)
        if result.get("created") or result.get("removed"):
            messages.info(
                self.request,
                _("1G1R catalogue updated: %(created)s added, %(removed)s removed.")
                % {
                    "created": result.get("created", 0),
                    "removed": result.get("removed", 0),
                },
            )
        return response


class PlatformDatSyncView(View):
    """Refresh the cached DAT catalogues for all managed platforms."""

    http_method_names = ["post"]

    def post(self, request):
        platforms = Platform.objects.filter(managed=True).order_by(
            "sort_order", "name"
        )
        counts = {"updated": 0, "unchanged": 0, "unsupported": 0, "error": 0, "manual": 0}
        for platform in platforms:
            result = sync_platform_dat(platform)
            status = result["status"]
            counts[status] = counts.get(status, 0) + 1

        if counts["error"]:
            messages.error(
                request,
                _(
                    "DAT sync finished with %(errors)s error(s): "
                    "%(updated)s updated, %(unchanged)s unchanged."
                )
                % {
                    "errors": counts["error"],
                    "updated": counts["updated"],
                    "unchanged": counts["unchanged"],
                },
            )
        else:
            messages.success(
                request,
                _(
                    "DAT sync finished: %(updated)s updated, "
                    "%(unchanged)s unchanged, %(unsupported)s without source."
                )
                % {
                    "updated": counts["updated"],
                    "unchanged": counts["unchanged"],
                    "unsupported": counts["unsupported"],
                },
            )

        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(target)
        return redirect("platforms:list")


class PlatformAddView(PageMixin, DetailView):
    """Confirmation page shown before adding a platform to the library."""

    model = Platform
    template_name = "platforms/add.html"
    nav = "platforms"
    page_subtitle = gettext_lazy("Choose what to monitor and search")

    def get_queryset(self):
        return Platform.objects.filter(managed=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": _("Add %(name)s") % {"name": self.object.name},
                "cancel_url": reverse("platforms:catalog"),
            }
        )
        return context


class PlatformToggleView(View):
    """Enable or disable a platform from the predefined catalogue."""

    http_method_names = ["post"]

    def post(self, request, pk, action):
        platform = get_object_or_404(Platform, pk=pk)
        enable = action == "enable"
        if enable:
            # The add form always sends the hidden marker, so an unchecked
            # box means "do not monitor". Older one-click forms had no
            # checkboxes and defaulted to monitoring everything.
            if "monitor_confirmed" in request.POST:
                monitor_all = request.POST.get("monitor_all") == "on"
            else:
                monitor_all = True
            search_missing = request.POST.get("search_missing") == "on"
            platform.managed = True
            platform.monitored = monitor_all
            platform.search_missing = search_missing
            platform.save(
                update_fields=["managed", "monitored", "search_missing"]
            )
            ensure_platform_root(platform)
            platform.games.update(monitored=monitor_all)

            wanted = 0
            if monitor_all and search_missing:
                wanted = (
                    platform.games.filter(
                        monitored=True, status=Game.Status.MISSING
                    )
                    .exclude(files__isnull=False)
                    .count()
                )

            message = f"{platform.name} added to managed platforms."
            if monitor_all:
                message += " All games are monitored."
            else:
                message += " Games are not monitored."
            if wanted:
                message += f" {wanted} game{'' if wanted == 1 else 's'} marked for search."
            messages.success(request, message)
        else:
            platform.managed = False
            platform.save(update_fields=["managed"])
            messages.success(
                request,
                _("%(platform)s removed from managed platforms.")
                % {"platform": platform.name},
            )

        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(target)
        return redirect("platforms:catalog")
