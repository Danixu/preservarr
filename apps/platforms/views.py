import logging
import tempfile
from pathlib import Path

from django.conf import settings
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext
from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView, UpdateView

from apps.core.mixins import (
    FormContextMixin,
    PageMixin,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.models import AppSetting
from apps.dats.coverage import (
    coverage_summary,
    get_unmapped_dat_files,
    platform_coverage,
)
from apps.dats.models import DatFile
from apps.dats.sources import source_for
from apps.dats.sync import import_dat_file
from apps.platforms.formats import CHD_CODEC_CHOICES
from apps.games.models import Game
from apps.games.regions import (
    DEFAULT_REGION_PRIORITY,
    REGION_CHOICES,
    normalize_region_priority,
)
from apps.library.models import GameFile
from apps.library.services import ensure_platform_root, platform_library_path
from apps.platforms.forms import DatImportForm, PlatformForm
from apps.platforms.models import Platform
from apps.platforms.sorting import (
    PLATFORM_SORT_CHOICES,
    normalize_platform_sort,
    platform_order_fields,
)

logger = logging.getLogger(__name__)


class PlatformListView(SearchListView):
    model = Platform
    template_name = "platforms/list.html"
    nav = "platforms"
    page_title = gettext_lazy("Platforms")
    page_subtitle = gettext_lazy("Consoles and systems managed by the library")
    search_fields = ["name", "manufacturer"]
    empty_message = gettext_lazy("You are not managing any platform yet.")
    columns = []

    def get_sort(self) -> str:
        return normalize_platform_sort(self.request.GET.get("sort"))

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(managed=True)
            .annotate(game_count=Count("games", distinct=True))
            .order_by(*platform_order_fields(self.get_sort()))
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "catalog_url": reverse("platforms:catalog"),
                "managed_count": Platform.objects.managed().count(),
                "available_count": Platform.objects.filter(managed=False).count(),
                "sort": self.get_sort(),
                "sort_choices": PLATFORM_SORT_CHOICES,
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

    def get_sort(self) -> str:
        return normalize_platform_sort(self.request.GET.get("sort"))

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

        return queryset.order_by(
            *platform_order_fields(
                self.get_sort(),
                managed_first=active_filter == "all",
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "active_filter": self.get_active_filter(),
                "search_query": self.request.GET.get("q", ""),
                "managed_count": Platform.objects.managed().count(),
                "available_count": Platform.objects.filter(managed=False).count(),
                "total_count": Platform.objects.count(),
                "list_url": reverse("platforms:list"),
                "sort": self.get_sort(),
                "sort_choices": PLATFORM_SORT_CHOICES,
            }
        )
        return context


class PlatformDatCoverageView(PageMixin, TemplateView):
    """Overview of DAT availability, freshness and unmapped Libretro files."""

    template_name = "platforms/dat_coverage.html"
    nav = "platforms"
    page_title = gettext_lazy("DAT coverage")
    page_subtitle = gettext_lazy(
        "Catalogue sources and freshness for managed platforms"
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        platforms = list(Platform.objects.managed().ordered())
        rows = platform_coverage(platforms)
        unmapped = None
        error = ""
        if self.request.GET.get("refresh") == "1":
            try:
                unmapped = get_unmapped_dat_files(refresh=True)
            except Exception as exc:  # noqa: BLE001 - show the error in the UI
                error = str(exc)
        else:
            unmapped = get_unmapped_dat_files()
        context.update(
            {
                "rows": rows,
                "summary": coverage_summary(rows),
                "unmapped": unmapped,
                "unmapped_checked": unmapped is not None,
                "coverage_error": error,
            }
        )
        return context


class PlatformDetailView(PageMixin, DetailView):
    model = Platform
    template_name = "platforms/detail.html"
    nav = "platforms"

    def get_queryset(self):
        return Platform.objects.managed()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        platform = self.object
        root = platform.root_folders.order_by("pk").first()
        primary_dat = platform.dat_file
        context.update(
            {
                "page_title": platform.name,
                "page_subtitle": platform.manufacturer or _("Platform details"),
                "games": platform.games.select_related("platform").order_by(
                    "sort_title", "title"
                )[:10],
                "game_count": platform.games.count(),
                "dat_file": primary_dat,
                "extra_dat_files": platform.dat_files.exclude(
                    pk=primary_dat.pk
                )
                if primary_dat
                else platform.dat_files.none(),
                "has_dat_source": source_for(platform.slug) is not None,
                "root": root,
                "root_folders": platform.root_folders.all(),
                "destination_path": platform_library_path(platform),
                "file_count": GameFile.objects.filter(
                    game__platform=platform
                ).count(),
            }
        )
        return context


def _is_ajax(request) -> bool:
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


class PlatformFormContextMixin:
    """Shared context for the full page and modal platform forms."""

    form_action_name = None
    modal_title = gettext_lazy("Platform settings")
    submit_label = gettext_lazy("Save")
    cancel_url_name = "platforms:list"

    def get_modal_subtitle(self) -> str:
        return self.object.name

    def get_form_action(self) -> str:
        return reverse(self.form_action_name, args=[self.object.pk])

    def get_template_names(self):
        if self.request.GET.get("modal") == "1":
            return ["platforms/_form_modal.html"]
        return [self.template_name]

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
        codecs = []
        if form is not None and form.is_bound:
            codecs = [
                codec
                for codec in (form.data.get("chd_codecs_order") or "").split(
                    ","
                )
                if codec
            ]
        if not codecs:
            codecs = list(self.object.chd_codecs or [])
        context.update(
            {
                "region_choices": REGION_CHOICES,
                "selected_regions": regions,
                "selected_chd_codecs": codecs,
                "chd_codec_choices": CHD_CODEC_CHOICES,
                "fields_template": "platforms/_fields.html",
                "global_regions": normalize_region_priority(
                    AppSetting.get_solo().one_game_one_rom_regions
                )
                or DEFAULT_REGION_PRIORITY,
                "form_action": self.get_form_action(),
                "modal_title": self.modal_title,
                "modal_subtitle": self.get_modal_subtitle(),
                "submit_label": self.submit_label,
                "cancel_url": reverse(self.cancel_url_name),
            }
        )
        return context


class PlatformUpdateView(PlatformFormContextMixin, PreservarrUpdateView):
    model = Platform
    form_class = PlatformForm
    template_name = "platforms/form.html"
    nav = "platforms"
    page_title = gettext_lazy("Edit platform")
    form_action_name = "platforms:edit"
    modal_title = gettext_lazy("Edit platform")
    cancel_url_name = "platforms:list"

    def get_queryset(self):
        return Platform.objects.managed()

    def form_valid(self, form):
        response = super().form_valid(form)
        ensure_platform_root(self.object)
        from apps.core.tasks import start_catalogue_filter

        _job, started = start_catalogue_filter(
            self.request.user, self.object
        )
        if started:
            messages.info(
                self.request,
                _(
                    "Catalogue filters are being updated for %(platform)s "
                    "in the background."
                )
                % {"platform": self.object.name},
            )
        else:
            messages.info(
                self.request,
                _(
                    "A catalogue filter update is already running for "
                    "%(platform)s."
                )
                % {"platform": self.object.name},
            )
        if _is_ajax(self.request):
            return JsonResponse({"ok": True})
        return response

    def form_invalid(self, form):
        response = super().form_invalid(form)
        if _is_ajax(self.request):
            response.status_code = 422
        return response


class PlatformDatSyncView(View):
    """Refresh the cached DAT catalogues for all managed platforms."""

    http_method_names = ["post"]

    def post(self, request):
        from apps.core.tasks import start_dat_sync

        _job, started = start_dat_sync(request.user)
        if started:
            messages.success(
                request,
                _(
                    "Updating DAT catalogues in the background. You will be "
                    "notified when it finishes."
                ),
            )
        else:
            messages.info(
                request,
                _("A DAT update is already running."),
            )

        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(target)
        return redirect("platforms:list")


class PlatformRommSyncView(PageMixin, View):
    """Configure and launch a one-way RomM synchronisation."""

    template_name = "platforms/romm_sync.html"
    nav = "platforms"
    page_title = gettext_lazy("Sync from RomM")
    page_subtitle = gettext_lazy(
        "Import games and link files from your RomM instance"
    )

    def get(self, request):
        from django.shortcuts import render

        from apps.core.models import BackgroundJob
        from apps.games.metadata import romm_configured

        platforms = Platform.objects.managed().ordered()
        latest = (
            BackgroundJob.objects.filter(
                kind=BackgroundJob.Kind.ROMM_SYNC
            )
            .order_by("-created_at")
            .first()
        )
        selected = request.GET.get("platform") or ""
        return render(
            request,
            self.template_name,
            {
                "nav": self.nav,
                "page_title": self.page_title,
                "page_subtitle": self.page_subtitle,
                "platforms": platforms,
                "selected_platform": selected,
                "latest_job": latest,
                "romm_configured": romm_configured(),
            },
        )

    def post(self, request):
        from apps.core.tasks import start_romm_sync
        from apps.games.metadata import romm_configured

        if not romm_configured():
            messages.warning(
                request,
                _(
                    "Set the RomM URL and API key in Settings before syncing."
                ),
            )
            return redirect("platforms:sync_romm")
        options = {
            "import_games": request.POST.get("import_games") == "on",
            "link_files": request.POST.get("link_files") == "on",
            "update_metadata": request.POST.get("update_metadata") == "on",
            "dry_run": request.POST.get("dry_run") == "on",
        }
        platform_id = request.POST.get("platform") or None
        _job, started = start_romm_sync(
            request.user,
            options=options,
            platform_id=int(platform_id) if platform_id else None,
        )
        if started:
            messages.success(
                request,
                _(
                    "RomM synchronisation queued. You will be notified when "
                    "it finishes."
                ),
            )
        else:
            messages.info(
                request,
                _("A RomM synchronisation is already running."),
            )
        return redirect("platforms:sync_romm")


class PlatformImportDatView(View):
    """Import a DAT file uploaded from the platform page."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        form = DatImportForm(request.POST, request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect("platforms:detail", pk=platform.pk)

        dat_upload = form.cleaned_data["dat_file"]
        clone_upload = form.cleaned_data.get("clone_list")
        try:
            with tempfile.TemporaryDirectory(
                prefix="preservarr-dat-", dir=settings.DATA_DIR
            ) as directory:
                temporary = Path(directory)
                dat_path = temporary / "upload.dat"
                with dat_path.open("wb") as handle:
                    for chunk in dat_upload.chunks():
                        handle.write(chunk)
                clone_path = None
                if clone_upload is not None:
                    clone_path = temporary / "clones.json"
                    with clone_path.open("wb") as handle:
                        for chunk in clone_upload.chunks():
                            handle.write(chunk)
                result = import_dat_file(
                    platform,
                    dat_path,
                    source=DatFile.Source.MANUAL,
                    clone_list_path=clone_path,
                )
        except Exception as exc:
            logger.exception("Could not import DAT for platform %s", platform.pk)
            messages.error(
                request,
                _("The DAT could not be imported: %(error)s") % {"error": exc},
            )
        else:
            messages.success(
                request,
                _("Imported %(count)s entries from %(name)s.")
                % {
                    "count": result["entries"],
                    "name": result["name"] or dat_upload.name,
                },
            )
        return redirect("platforms:detail", pk=platform.pk)


class PlatformCatalogueResetView(View):
    """Delete the managed game catalogue, re-import DATs and rescan."""

    http_method_names = ["post"]

    def post(self, request):
        from apps.core.tasks import start_catalogue_reset

        _job, started = start_catalogue_reset(request.user)
        if started:
            messages.success(
                request,
                _(
                    "Rebuilding the game catalogue in the background. You "
                    "will be notified when it finishes."
                ),
            )
        else:
            messages.info(
                request,
                _("A catalogue reset is already running."),
            )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(target)
        return redirect("platforms:list")


class PlatformAddView(PlatformFormContextMixin, FormContextMixin, UpdateView):
    """Configure and add an available platform to the library."""

    model = Platform
    form_class = PlatformForm
    template_name = "platforms/add.html"
    nav = "platforms"
    page_subtitle = gettext_lazy(
        "Configure the platform before adding it to the library"
    )
    form_action_name = "platforms:add_confirm"
    modal_title = gettext_lazy("Add platform")
    submit_label = gettext_lazy("Add platform")
    cancel_url_name = "platforms:catalog"
    success_url = reverse_lazy("platforms:catalog")

    def get_queryset(self):
        return Platform.objects.filter(managed=False)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = _("Add %(name)s") % {
            "name": self.object.name
        }
        return context

    def get_modal_subtitle(self) -> str:
        return f"{self.object.name} · {self.object.slug}"

    def form_valid(self, form):
        platform = form.instance
        platform.managed = True
        super().form_valid(form)
        ensure_platform_root(platform)
        if platform.monitored:
            platform.games.update(monitored=True)
        else:
            platform.games.update(monitored=False)

        from apps.core.tasks import start_dat_sync

        _job, started = start_dat_sync(self.request.user, platform)
        if started:
            messages.info(
                self.request,
                _(
                    "DAT download queued for %(platform)s. You will be "
                    "notified when it finishes."
                )
                % {"platform": platform.name},
            )
        else:
            messages.info(
                self.request,
                _(
                    "A DAT update is already running for %(platform)s."
                )
                % {"platform": platform.name},
            )

        messages.success(
            self.request,
            _("%(platform)s added to managed platforms.")
            % {"platform": platform.name},
        )
        # Adding from the catalogue modal should keep the user in the
        # catalogue so several platforms can be added in a row. A full-page
        # add still lands on the platform page, where its catalogue and DAT
        # import form are shown.
        detail_url = reverse("platforms:detail", args=[platform.pk])
        if _is_ajax(self.request):
            return JsonResponse({"ok": True, "close": True})
        return redirect(detail_url)

    def form_invalid(self, form):
        response = super().form_invalid(form)
        if _is_ajax(self.request):
            response.status_code = 422
        return response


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

            message = _("%(platform)s added to managed platforms.") % {
                "platform": platform.name
            }
            if monitor_all:
                message += " " + _("All games are monitored.")
            else:
                message += " " + _("Games are not monitored.")
            if wanted:
                message += " " + ngettext(
                    "%(count)s game marked for search.",
                    "%(count)s games marked for search.",
                    wanted,
                ) % {"count": wanted}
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
