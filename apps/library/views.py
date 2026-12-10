from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.urls import reverse_lazy
from django.utils import timezone

from apps.core.mixins import PreservarrDeleteView, SearchListView
from apps.library.models import GameFile, LibraryScan


class GameFileListView(SearchListView):
    model = GameFile
    nav = "files"
    template_name = "library/file_list.html"
    page_title = gettext_lazy("Files")
    page_subtitle = gettext_lazy("ROM files discovered in the library")
    search_fields = ["file_name", "relative_path", "game__title", "root__path"]
    select_related = ["root", "game", "game__platform"]
    delete_url_name = "library:file_delete"
    delete_as_icon = True
    empty_message = gettext_lazy("No files indexed yet. Run a library scan.")
    columns = [
        {"label": gettext_lazy("File"), "field": "file_name", "subfield": "relative_path"},
        {"label": gettext_lazy("Game"), "field": "game.title"},
        {"label": gettext_lazy("Platform"), "field": "game.platform.name"},
        {"label": gettext_lazy("Size"), "field": "size_bytes", "kind": "bytes"},
        {"label": gettext_lazy("Validation"), "field": "validation", "kind": "badge"},
        {"label": gettext_lazy("ROM CRC32"), "field": "crc32", "kind": "mono"},
    ]


class GameFileDeleteView(PreservarrDeleteView):
    model = GameFile
    nav = "files"
    page_title = gettext_lazy("Delete file record")
    success_url = reverse_lazy("library:files")
    success_message = gettext_lazy("File record deleted. The ROM on disk was left untouched.")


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
    empty_message = gettext_lazy("No unmatched files. Everything is linked.")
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
        return super().get_queryset().filter(game__isnull=True)


class UnmatchedFileRecordDeleteView(PreservarrDeleteView):
    model = GameFile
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


class UnmatchedFileDiskDeleteView(PreservarrDeleteView):
    model = GameFile
    nav = "unmatched"
    page_title = gettext_lazy("Delete file from disk")
    success_url = reverse_lazy("library:unmatched")
    success_message = gettext_lazy("File deleted from disk.")

    def get_queryset(self):
        return GameFile.objects.filter(game__isnull=True)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["delete_warning"] = _(
            "The ROM file will be permanently deleted from disk."
        )
        return context

    def form_valid(self, form):
        target = self.object.full_path
        try:
            root = Path(self.object.root.path).resolve()
            resolved = target.resolve()
            if resolved != root and root not in resolved.parents:
                raise ValueError("The file is outside its root folder.")
            resolved.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            messages.error(
                self.request,
                _("Could not delete %(file)s: %(error)s")
                % {"file": self.object.file_name, "error": exc},
            )
            return redirect("library:unmatched")
        return super().form_valid(form)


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
