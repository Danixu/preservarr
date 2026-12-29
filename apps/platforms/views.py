import logging
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView, UpdateView

from apps.core.mixins import (
    FormContextMixin,
    PageMixin,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.models import AppSetting, BackgroundJob
from apps.core.tasks import (
    start_mame_update_apply,
    start_mame_update_preview,
)
from apps.dats.arcade_migration import legacy_libretro_dat
from apps.dats.coverage import (
    coverage_summary,
    get_unmapped_dat_files,
    platform_coverage,
)
from apps.dats.mame_sets import normalize_set_layout
from apps.dats.mame_source import (
    cached_mame_versions,
    cached_mame_versions_checked_at,
    is_mame_platform,
    latest_mame_version,
    normalize_mame_version,
    read_mame_cache_meta,
    refresh_mame_versions,
)
from apps.dats.mame_source import (
    mame_update_available as has_newer_mame_version,
)
from apps.dats.models import DatFile
from apps.dats.sources import source_for
from apps.dats.sync import import_dat_file, import_dat_from_url
from apps.games.cache import cached_platforms_game_counts
from apps.games.models import Game
from apps.games.regions import (
    DEFAULT_REGION_PRIORITY,
    REGION_CHOICES,
    normalize_region_priority,
)
from apps.library.models import GameFile
from apps.library.services import ensure_platform_root, platform_library_path
from apps.platforms.formats import CHD_CODEC_CHOICES
from apps.platforms.forms import DatImportForm, MameUrlImportForm, PlatformForm
from apps.platforms.models import (
    MAME_DAT_SOURCE_CHOICES,
    MAME_SET_LAYOUT_CHOICES,
    Platform,
)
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
        platforms = list(context["object_list"])
        counts = cached_platforms_game_counts(platforms)
        for platform in platforms:
            values = counts.get(platform.pk, {})
            platform.game_count = values.get(
                "total", getattr(platform, "game_count", 0)
            )
            platform.owned_count = values.get("owned", 0)
            platform.missing_count = values.get("missing", 0)
            platform.downloading_count = values.get("downloading", 0)
            platform.incomplete_count = values.get("incomplete", 0)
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
        uses_mame = is_mame_platform(platform)
        mame_versions = cached_mame_versions() if uses_mame else ()
        latest_mame = mame_versions[0] if mame_versions else None
        legacy_dat = legacy_libretro_dat(platform) if uses_mame else None
        mame_cache_meta = (
            read_mame_cache_meta(platform.mame_version)
            if uses_mame and platform.mame_version
            else {}
        )
        if mame_cache_meta:
            mame_cache_meta = {
                **mame_cache_meta,
                "source_url": mame_cache_meta.get("source_url")
                or mame_cache_meta.get("package_url", ""),
                "package_url": mame_cache_meta.get("package_url")
                or mame_cache_meta.get("source_url", ""),
                "stored_at": mame_cache_meta.get("stored_at")
                or mame_cache_meta.get("downloaded_at", ""),
                "downloaded_at": mame_cache_meta.get("downloaded_at")
                or mame_cache_meta.get("stored_at", ""),
            }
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
                "has_dat_source": (
                    uses_mame or source_for(platform.slug, platform) is not None
                ),
                "is_mame": uses_mame,
                "is_dos": platform.slug == "dos",
                "mame_versions": mame_versions,
                "mame_versions_checked_at": (
                    cached_mame_versions_checked_at() if uses_mame else ""
                ),
                "latest_mame_version": latest_mame,
                "mame_update_available": (
                    has_newer_mame_version(platform.mame_version)
                    if uses_mame
                    else False
                ),
                "mame_cache_meta": mame_cache_meta,
                "mame_layout_choices": MAME_SET_LAYOUT_CHOICES,
                "mame_source_choices": MAME_DAT_SOURCE_CHOICES,
                "mame_url_form": MameUrlImportForm(),
                "legacy_arcade_dat": legacy_dat,
                "is_legacy_arcade": legacy_dat is not None,
                "legacy_arcade_game_count": (
                    Game.objects.filter(platform=platform).count()
                    if legacy_dat is not None
                    else 0
                ),
                "legacy_arcade_file_count": (
                    GameFile.objects.filter(
                        game__platform=platform
                    ).count()
                    if legacy_dat is not None
                    else 0
                ),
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
        previous_dos_source = None
        previous_dos_filter = None
        if self.object.slug == "dos":
            previous = (
                Platform.objects.filter(pk=self.object.pk)
                .values_list("dos_dat_source", "dos_tdc_filter_noise")
                .first()
            )
            if previous is not None:
                previous_dos_source, previous_dos_filter = previous
        response = super().form_valid(form)
        ensure_platform_root(self.object)
        from apps.library.completion import refresh_platform_completion

        refresh_platform_completion(self.object)
        source_changed = (
            self.object.slug == "dos"
            and previous_dos_source is not None
            and previous_dos_source != self.object.dos_dat_source
        )
        filter_changed = (
            self.object.slug == "dos"
            and previous_dos_filter is not None
            and previous_dos_filter != self.object.dos_tdc_filter_noise
        )
        if source_changed or filter_changed:
            from apps.core.tasks import start_catalogue_reset

            _job, started = start_catalogue_reset(
                self.request.user, self.object
            )
            if source_changed:
                changed_message = _(
                    "DOS DAT source changed to %(source)s. The "
                    "%(platform)s catalogue is being rebuilt from the new "
                    "DAT; game counts can change abruptly. ROM files on "
                    "disk are not deleted."
                ) % {
                    "source": self.object.get_dos_dat_source_display(),
                    "platform": self.object.name,
                }
                busy_message = _(
                    "DOS DAT source changed to %(source)s, but a catalogue "
                    "reset is already running. Reset the catalogue again "
                    "when it finishes to apply the new source."
                ) % {"source": self.object.get_dos_dat_source_display()}
            else:
                state = _("enabled") if self.object.dos_tdc_filter_noise else _("disabled")
                changed_message = _(
                    "TDC non-game filter %(state)s. The %(platform)s "
                    "catalogue is being rebuilt from the DAT; game counts can "
                    "change abruptly. ROM files on disk are not deleted."
                ) % {
                    "state": state,
                    "platform": self.object.name,
                }
                busy_message = _(
                    "TDC non-game filter %(state)s, but a catalogue reset is "
                    "already running. Reset the catalogue again when it "
                    "finishes to apply the change."
                ) % {"state": state}
            if started:
                messages.warning(self.request, changed_message)
            else:
                messages.warning(self.request, busy_message)
            if _is_ajax(self.request):
                return JsonResponse({"ok": True})
            return response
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


class PlatformMameVersionsView(View):
    """Refresh the cached list of available progetto-SNAPS MAME versions."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(
            Platform, pk=pk, managed=True, slug="arcade"
        )
        try:
            versions = refresh_mame_versions()
        except Exception as exc:
            logger.exception(
                "Could not check MAME versions for platform %s", platform.pk
            )
            messages.error(
                request,
                _("Could not check available MAME versions: %(error)s")
                % {"error": exc},
            )
        else:
            latest = versions[0] if versions else None
            messages.success(
                request,
                _("MAME versions refreshed: %(count)s available, latest %(latest)s.")
                % {
                    "count": len(versions),
                    "latest": latest.version if latest else "—",
                },
            )
        detail = reverse("platforms:detail", args=[platform.pk])
        return redirect(detail + "#mame-catalogue")


class PlatformMameLayoutView(View):
    """Change the expected MAME ZIP layout from the platform romset badge."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(
            Platform, pk=pk, managed=True, slug="arcade"
        )
        try:
            layout = normalize_set_layout(request.POST.get("set_layout"))
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            previous = platform.set_layout
            if previous == layout:
                messages.info(
                    request,
                    _("Set layout is already %(layout)s.") % {"layout": layout},
                )
            else:
                platform.set_layout = layout
                platform.save(update_fields=["set_layout"])
                from apps.library.completion import refresh_platform_completion

                refresh_platform_completion(platform)
                messages.success(
                    request,
                    _(
                        "Set layout for %(platform)s changed from %(old)s to "
                        "%(new)s. Library ROM files were not modified."
                    )
                    % {
                        "platform": platform.name,
                        "old": previous,
                        "new": layout,
                    },
                )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect(
            reverse("platforms:detail", args=[platform.pk])
            + "#mame-catalogue"
        )


class PlatformMamePreviewView(View):
    """Preview and confirm a MAME version or set-layout change."""

    template_name = "platforms/mame_update_preview.html"

    def _validate_target(self, platform, data):
        version = normalize_mame_version(data.get("version", ""))
        if not version:
            messages.error(self.request, _("Select a MAME version first."))
            return None
        try:
            layout = normalize_set_layout(data.get("set_layout"))
        except ValueError as exc:
            messages.error(self.request, str(exc))
            return None
        if platform.mame_dat_source != "progetto-snaps":
            messages.error(
                self.request,
                _(
                    "Version updates use the progetto-SNAPS source. Change the "
                    "MAME DAT source in the platform settings or import a "
                    "custom URL/manual DAT instead."
                ),
            )
            return None
        return version, layout

    def _render_preview(
        self,
        platform,
        preview,
        *,
        added_preview=None,
        removed_preview=None,
        migration=None,
    ):
        latest = latest_mame_version()
        if added_preview is None:
            added_preview = list(preview.get("added_machines") or [])[:50]
        if removed_preview is None:
            removed_preview = list(preview.get("removed_machines") or [])[:50]
        if migration is None:
            migration = preview.get("migration")
        return render(
            self.request,
            self.template_name,
            {
                "nav": "platforms",
                "page_title": _("Preview MAME update"),
                "page_subtitle": platform.name,
                "platform": platform,
                "preview": preview,
                "added_preview": added_preview,
                "removed_preview": removed_preview,
                "latest_mame_version": latest,
                "mame_versions": cached_mame_versions(),
                "migration": migration,
            },
        )

    def _start_preview(self, platform, version, layout):
        job, started = start_mame_update_preview(
            platform, self.request.user, version, layout
        )
        if not started:
            messages.info(
                self.request,
                _("A MAME preview/update is already queued or running."),
            )
        return redirect(
            reverse(
                "platforms:mame_preview_job",
                args=[platform.pk, job.pk],
            )
        )

    def get(self, request, pk):
        platform = get_object_or_404(
            Platform, pk=pk, managed=True, slug="arcade"
        )
        target = self._validate_target(platform, request.GET)
        if target is None:
            return redirect(
                reverse("platforms:detail", args=[platform.pk])
                + "#mame-catalogue"
            )
        version, layout = target
        return self._start_preview(platform, version, layout)

    def post(self, request, pk):
        platform = get_object_or_404(
            Platform, pk=pk, managed=True, slug="arcade"
        )
        target = self._validate_target(platform, request.POST)
        if target is None:
            return redirect(
                reverse("platforms:detail", args=[platform.pk])
                + "#mame-catalogue"
            )
        version, layout = target
        if request.POST.get("confirm") != "1":
            return self._start_preview(platform, version, layout)
        job, started = start_mame_update_apply(
            platform, request.user, version, layout
        )
        if started:
            messages.success(
                request,
                _(
                    "MAME update queued for %(platform)s (%(version)s, "
                    "%(layout)s). You can continue using Preservarr and "
                    "will be notified when it finishes."
                )
                % {
                    "platform": platform.name,
                    "version": version,
                    "layout": layout,
                },
            )
        else:
            messages.info(
                request,
                _("A MAME preview/update is already queued or running."),
            )
        return redirect(
            reverse("platforms:detail", args=[platform.pk])
            + "#mame-catalogue"
        )


class PlatformMamePreviewJobView(View):
    """Show progress and the finished result of a background MAME job."""

    http_method_names = ["get"]

    def get(self, request, pk, job_id):
        platform = get_object_or_404(
            Platform, pk=pk, managed=True, slug="arcade"
        )
        job = get_object_or_404(
            BackgroundJob,
            pk=job_id,
            platform=platform,
            kind=BackgroundJob.Kind.MAME_UPDATE,
        )
        data = job.data or {}
        detail_url = (
            reverse("platforms:detail", args=[platform.pk])
            + "#mame-catalogue"
        )
        if data.get("apply"):
            return redirect(detail_url)
        if job.status in {
            BackgroundJob.Status.QUEUED,
            BackgroundJob.Status.RUNNING,
        }:
            return render(
                request,
                "platforms/mame_update_status.html",
                {
                    "nav": "platforms",
                    "page_title": _("Preparing MAME update preview"),
                    "page_subtitle": platform.name,
                    "platform": platform,
                    "job": job,
                },
            )
        if job.status != BackgroundJob.Status.SUCCESS:
            messages.error(
                request,
                job.message
                or _("Could not prepare the MAME update preview."),
            )
            return redirect(detail_url)
        payload = data.get("preview") or {}
        if not payload:
            messages.error(
                request, _("Could not prepare the MAME update preview.")
            )
            return redirect(detail_url)
        preview = {
            key: value
            for key, value in payload.items()
            if key not in {"added_preview", "removed_preview", "migration"}
        }
        preview_view = PlatformMamePreviewView()
        preview_view.request = request
        return preview_view._render_preview(
            platform,
            preview,
            added_preview=payload.get("added_preview") or [],
            removed_preview=payload.get("removed_preview") or [],
            migration=payload.get("migration"),
        )


class PlatformImportDatUrlView(View):
    """Import a MAME ListXML/DAT (or other DAT) from a custom URL."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        form = MameUrlImportForm(request.POST)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, error)
            return redirect("platforms:detail", pk=platform.pk)
        url = form.cleaned_data["dat_url"]
        try:
            result = import_dat_from_url(platform, url)
        except Exception as exc:
            logger.exception("Could not import DAT URL for platform %s", platform.pk)
            messages.error(
                request,
                _("The DAT could not be imported from the URL: %(error)s")
                % {"error": exc},
            )
        else:
            messages.success(
                request,
                _("Imported %(count)s entries from %(name)s.")
                % {
                    "count": result["entries"],
                    "name": result["name"] or url,
                },
            )
        return redirect("platforms:detail", pk=platform.pk)


class PlatformCatalogueResetView(View):
    """Delete the managed game catalogue, re-import DATs and rescan."""

    http_method_names = ["post"]

    def post(self, request, pk=None):
        from apps.core.tasks import start_catalogue_reset

        platform = None
        if pk is not None:
            platform = get_object_or_404(
                Platform, pk=pk, managed=True
            )
        _job, started = start_catalogue_reset(request.user, platform)
        if started:
            if platform is not None:
                messages.success(
                    request,
                    _(
                        "Rebuilding the %(platform)s catalogue in the "
                        "background. You will be notified when it finishes."
                    )
                    % {"platform": platform.name},
                )
            else:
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
        if platform is not None:
            return redirect("platforms:detail", pk=platform.pk)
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
