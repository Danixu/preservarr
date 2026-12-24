from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views import View

from apps.core.mixins import PreservarrDeleteView, SearchListView
from apps.library.models import GameFile, LibraryScan
from apps.platforms.models import Platform


def _remove_file_from_disk(game_file) -> None:
    """Delete one indexed file, refusing paths outside its root folder."""
    root = Path(game_file.root.path).resolve()
    target = game_file.full_path.resolve()
    if target != root and root not in target.parents:
        raise ValueError("The file is outside its root folder.")
    target.unlink(missing_ok=True)


def _drop_empty_platform_filter(target, remaining_files):
    """Remove the platform filter when no files remain for that platform."""
    parsed = urlsplit(target)
    params = parse_qs(parsed.query, keep_blank_values=True)
    platform_ids = params.get("platform")
    if not platform_ids:
        return target
    if remaining_files.filter(root__platform_id=platform_ids[0]).exists():
        return target
    params.pop("platform", None)
    query = urlencode(params, doseq=True)
    return urlunsplit(parsed._replace(query=query))


def _bulk_redirect(request, fallback, remaining_files=None):
    target = request.POST.get("next")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        if remaining_files is not None:
            target = _drop_empty_platform_filter(target, remaining_files)
        return redirect(target)
    return redirect(fallback)


def _bulk_ids(request):
    return [
        int(value)
        for value in request.POST.getlist("ids")
        if str(value).isdigit()
    ]


class FilteredFileDeleteRedirectMixin:
    """Keep the platform filter after deleting files unless it is now empty."""

    unmatched_only = False

    def get_success_url(self):
        target = super().get_success_url()
        remaining = GameFile.objects.all()
        if self.unmatched_only:
            remaining = remaining.filter(game__isnull=True)
        if self.object is not None:
            remaining = remaining.exclude(pk=self.object.pk)
        return _drop_empty_platform_filter(target, remaining)


class GameFileListView(SearchListView):
    model = GameFile
    nav = "files"
    template_name = "library/file_list.html"
    page_title = gettext_lazy("Files")
    page_subtitle = gettext_lazy("ROM files discovered in the library")
    search_fields = [
        "file_name",
        "relative_path",
        "game__title",
        "root__path",
        "crc32",
        "md5",
        "sha1",
    ]
    full_text_kind = "file"
    select_related = ["root", "root__platform", "game", "game__platform"]
    delete_url_name = "library:file_disk_delete"
    delete_as_icon = True
    delete_label = gettext_lazy("Delete from disk")
    delete_modal_title = gettext_lazy("Delete file from disk?")
    delete_modal_warning = gettext_lazy(
        "The ROM file will be permanently deleted from disk."
    )
    bulk_actions = True
    bulk_primary_url_name = "library:files_bulk_disk_delete"
    bulk_primary_label = gettext_lazy("Delete from disk")
    bulk_primary_title = gettext_lazy("Delete selected files from disk?")
    bulk_primary_warning = gettext_lazy(
        "The ROM files will be permanently deleted from disk."
    )
    bulk_secondary_url_name = "library:files_bulk_delete"
    bulk_secondary_label = gettext_lazy("Remove records")
    bulk_secondary_title = gettext_lazy("Remove selected file records?")
    bulk_secondary_warning = gettext_lazy(
        "Only the catalogue records are removed. Files stay on disk."
    )
    empty_message = gettext_lazy("No files indexed yet. Run a library scan.")
    filter_param = "platform"
    filter_field = "root__platform_id"
    filter_label = gettext_lazy("Platform")
    filter_all_label = gettext_lazy("All platforms")
    columns = [
        {"label": gettext_lazy("File"), "field": "file_name", "subfield": "relative_path"},
        {"label": gettext_lazy("Game"), "field": "game.title"},
        {"label": gettext_lazy("Platform"), "field": "game.platform.name"},
        {"label": gettext_lazy("Size"), "field": "size_bytes", "kind": "bytes"},
        {"label": gettext_lazy("Validation"), "field": "validation", "kind": "badge"},
        {"label": gettext_lazy("ROM CRC32"), "field": "crc32", "kind": "mono"},
    ]

    def load_filter_choices(self):
        platform_ids = (
            GameFile.objects.exclude(root__platform__isnull=True)
            .values_list("root__platform_id", flat=True)
            .distinct()
        )
        return list(
            Platform.objects.filter(pk__in=platform_ids)
            .order_by("name")
            .values_list("pk", "name")
        )


class GameFileDeleteView(FilteredFileDeleteRedirectMixin, PreservarrDeleteView):
    model = GameFile
    nav = "files"
    page_title = gettext_lazy("Remove file record")
    success_url = reverse_lazy("library:files")
    success_message = gettext_lazy(
        "File record deleted. The ROM on disk was left untouched."
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["delete_warning"] = _(
            "Only the catalogue record is removed. The file stays on disk."
        )
        return context

    def form_valid(self, form):
        game_id = self.object.game_id
        response = super().form_valid(form)
        if game_id:
            from apps.library.completion import refresh_games_completion

            refresh_games_completion({game_id})
        return response


class GameFileDiskDeleteView(
    FilteredFileDeleteRedirectMixin, PreservarrDeleteView
):
    model = GameFile
    nav = "files"
    page_title = gettext_lazy("Delete file from disk")
    success_url = reverse_lazy("library:files")
    success_message = gettext_lazy("File deleted from disk.")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["delete_warning"] = _(
            "The ROM file will be permanently deleted from disk."
        )
        return context

    def form_valid(self, form):
        game_id = self.object.game_id
        try:
            _remove_file_from_disk(self.object)
        except (OSError, ValueError) as exc:
            messages.error(
                self.request,
                _("Could not delete %(file)s: %(error)s")
                % {"file": self.object.file_name, "error": exc},
            )
            return redirect(self.get_success_url())
        response = super().form_valid(form)
        if game_id:
            from apps.library.completion import refresh_games_completion

            refresh_games_completion({game_id})
        return response


class FileBulkDeleteView(View):
    """Delete selected GameFile records without touching the ROM files."""

    http_method_names = ["post"]
    unmatched_only = False
    success_url_name = "library:files"

    def get_queryset(self):
        queryset = GameFile.objects.all()
        if self.unmatched_only:
            queryset = queryset.filter(game__isnull=True)
        return queryset

    def post(self, request):
        selected = self.get_queryset().filter(pk__in=_bulk_ids(request))
        game_ids = set(
            selected.exclude(game__isnull=True).values_list(
                "game_id", flat=True
            )
        )
        count, _details = selected.delete()
        if game_ids:
            from apps.library.completion import refresh_games_completion

            refresh_games_completion(game_ids)
        messages.success(
            request,
            ngettext(
                "%(count)s file record deleted.",
                "%(count)s file records deleted.",
                count,
            )
            % {"count": count},
        )
        return _bulk_redirect(
            request, self.success_url_name, self.get_queryset()
        )


class UnmatchedFileBulkRecordDeleteView(FileBulkDeleteView):
    unmatched_only = True
    success_url_name = "library:unmatched"


class FileBulkDiskDeleteView(View):
    """Delete selected files from disk and their records."""

    http_method_names = ["post"]
    unmatched_only = False
    success_url_name = "library:files"

    def get_queryset(self):
        queryset = GameFile.objects.all()
        if self.unmatched_only:
            queryset = queryset.filter(game__isnull=True)
        return queryset

    def post(self, request):
        files = self.get_queryset().filter(
            pk__in=_bulk_ids(request)
        ).select_related("root")
        deleted = 0
        failed = 0
        game_ids: set[int] = set()
        for game_file in files:
            try:
                _remove_file_from_disk(game_file)
            except (OSError, ValueError):
                failed += 1
                continue
            if game_file.game_id:
                game_ids.add(game_file.game_id)
            game_file.delete()
            deleted += 1
        if game_ids:
            from apps.library.completion import refresh_games_completion

            refresh_games_completion(game_ids)
        if deleted:
            messages.success(
                request,
                ngettext(
                    "%(count)s file deleted from disk.",
                    "%(count)s files deleted from disk.",
                    deleted,
                )
                % {"count": deleted},
            )
        if failed:
            messages.warning(
                request,
                ngettext(
                    "%(count)s file could not be deleted.",
                    "%(count)s files could not be deleted.",
                    failed,
                )
                % {"count": failed},
            )
        return _bulk_redirect(
            request, self.success_url_name, self.get_queryset()
        )


class UnmatchedFileBulkDiskDeleteView(FileBulkDiskDeleteView):
    unmatched_only = True
    success_url_name = "library:unmatched"


class UnmatchedFileIgnoreView(View):
    """Hide or restore an unmatched file without touching the ROM."""

    http_method_names = ["post"]

    def post(self, request, pk, action):
        game_file = get_object_or_404(
            GameFile, pk=pk, game__isnull=True
        )
        ignored = action == "ignore"
        GameFile.objects.filter(pk=game_file.pk).update(ignored=ignored)
        if ignored:
            messages.success(
                request,
                _(
                    "%(file)s ignored. It will no longer appear in "
                    "Unmatched files."
                )
                % {"file": game_file.file_name},
            )
        else:
            messages.success(
                request,
                _("%(file)s is no longer ignored.")
                % {"file": game_file.file_name},
            )
        return _bulk_redirect(request, "library:unmatched")


class UnmatchedFileListView(GameFileListView):
    """Indexed files that could not be linked to a catalogue game."""

    template_name = "library/unmatched_files.html"
    nav = "unmatched"
    page_title = gettext_lazy("Unmatched files")
    page_subtitle = gettext_lazy(
        "Files found on disk that do not belong to any catalogue game"
    )
    delete_url_name = "library:unmatched_disk_delete"
    delete_label = gettext_lazy("Delete from disk")
    bulk_primary_url_name = "library:unmatched_bulk_disk_delete"
    bulk_primary_label = gettext_lazy("Delete from disk")
    bulk_primary_title = gettext_lazy("Delete selected files from disk?")
    bulk_primary_warning = gettext_lazy(
        "The ROM files will be permanently deleted from disk."
    )
    bulk_secondary_url_name = "library:unmatched_bulk_record_delete"
    bulk_secondary_label = gettext_lazy("Remove records")
    bulk_secondary_title = gettext_lazy("Remove selected file records?")
    bulk_secondary_warning = gettext_lazy(
        "Only the catalogue records are removed. Files stay on disk."
    )
    empty_message = gettext_lazy("No unmatched files. Everything is linked.")
    def load_filter_choices(self):
        platform_ids = (
            GameFile.objects.filter(game__isnull=True)
            .exclude(root__platform__isnull=True)
            .values_list("root__platform_id", flat=True)
            .distinct()
        )
        return list(
            Platform.objects.filter(pk__in=platform_ids)
            .order_by("name")
            .values_list("pk", "name")
        )

    columns = [
        {
            "label": gettext_lazy("File"),
            "field": "file_name",
            "subfield": "relative_path",
        },
        {
            "label": gettext_lazy("Platform"),
            "field": "root.platform.name",
        },
        {
            "label": gettext_lazy("Size"),
            "field": "size_bytes",
            "kind": "bytes",
        },
        {
            "label": gettext_lazy("Validation"),
            "field": "validation",
            "kind": "badge",
        },
        {
            "label": gettext_lazy("ROM CRC32"),
            "field": "crc32",
            "kind": "mono",
        },
        {
            "label": gettext_lazy("Reason"),
            "field": "validation_reason",
        },
    ]

    def get_queryset(self):
        self.show_ignored = self.request.GET.get("ignored") == "1"
        return super().get_queryset().filter(
            game__isnull=True, ignored=self.show_ignored
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ignored_count = GameFile.objects.filter(
            game__isnull=True, ignored=True
        ).count()
        context["show_ignored"] = getattr(self, "show_ignored", False)
        context["ignored_files_count"] = ignored_count
        if context["show_ignored"]:
            context["page_title"] = _("Ignored files")
            context["page_subtitle"] = _(
                "Files hidden from the unmatched list"
            )
            context["empty_message"] = _(
                "No ignored files. Everything is visible again."
            )
        return context


class UnmatchedFileRecordDeleteView(
    FilteredFileDeleteRedirectMixin, PreservarrDeleteView
):
    model = GameFile
    unmatched_only = True
    nav = "unmatched"
    page_title = gettext_lazy("Remove file record")
    success_url = reverse_lazy("library:unmatched")
    success_message = gettext_lazy(
        "File record deleted. The ROM on disk was left untouched."
    )

    def get_queryset(self):
        return GameFile.objects.filter(game__isnull=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["delete_warning"] = _(
            "Only the catalogue record is removed. The file stays on disk."
        )
        return context


class UnmatchedFileDiskDeleteView(GameFileDiskDeleteView):
    nav = "unmatched"
    unmatched_only = True
    success_url = reverse_lazy("library:unmatched")

    def get_queryset(self):
        return GameFile.objects.filter(game__isnull=True)


class LibraryScanListView(SearchListView):
    model = LibraryScan
    nav = "scans"
    page_title = gettext_lazy("Scans")
    page_subtitle = gettext_lazy("Recent library scans")
    search_fields = ["root__path", "message"]
    select_related = ["root"]
    paginate_by = 50
    empty_message = gettext_lazy("No library scans have run yet.")
    columns = [
        {"label": gettext_lazy("Root"), "field": "root.path"},
        {"label": gettext_lazy("Status"), "field": "status", "kind": "badge"},
        {"label": gettext_lazy("Started"), "field": "started_at", "kind": "datetime"},
        {"label": gettext_lazy("Finished"), "field": "finished_at", "kind": "datetime"},
        {"label": gettext_lazy("Found"), "field": "files_found", "kind": "number"},
        {"label": gettext_lazy("New"), "field": "files_imported", "kind": "number"},
        {"label": gettext_lazy("Message"), "field": "message"},
    ]

    def get_queryset(self):
        queryset = super().get_queryset()
        days = int(
            getattr(settings, "PRESERVARR_SCAN_HISTORY_DAYS", 30)
        )
        if days > 0:
            queryset = queryset.filter(
                started_at__gte=timezone.now() - timedelta(days=days)
            )
        return queryset
