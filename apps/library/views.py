from datetime import timedelta

from django.conf import settings
from django.urls import reverse_lazy
from django.utils import timezone

from apps.core.mixins import PreservarrDeleteView, SearchListView
from apps.library.models import GameFile, LibraryScan


class GameFileListView(SearchListView):
    model = GameFile
    nav = "files"
    page_title = "Files"
    page_subtitle = "ROM files discovered in the library"
    search_fields = ["file_name", "relative_path", "game__title", "root__path"]
    select_related = ["root", "game", "game__platform"]
    delete_url_name = "library:file_delete"
    delete_as_icon = True
    empty_message = "No files indexed yet. Run a library scan."
    columns = [
        {"label": "File", "field": "file_name", "subfield": "relative_path"},
        {"label": "Game", "field": "game.title"},
        {"label": "Platform", "field": "game.platform.name"},
        {"label": "Size", "field": "size_bytes", "kind": "bytes"},
        {"label": "Validation", "field": "validation", "kind": "badge"},
        {"label": "ROM CRC32", "field": "crc32", "kind": "mono"},
    ]


class GameFileDeleteView(PreservarrDeleteView):
    model = GameFile
    nav = "files"
    page_title = "Delete file record"
    success_url = reverse_lazy("library:files")
    success_message = "File record deleted. The ROM on disk was left untouched."


class LibraryScanListView(SearchListView):
    model = LibraryScan
    nav = "scans"
    page_title = "Scans"
    page_subtitle = "Recent library scans"
    search_fields = ["root__path", "message"]
    select_related = ["root"]
    paginate_by = 50
    empty_message = "No library scans have run yet."
    columns = [
        {"label": "Root", "field": "root.path"},
        {"label": "Status", "field": "status", "kind": "badge"},
        {"label": "Started", "field": "started_at", "kind": "datetime"},
        {"label": "Finished", "field": "finished_at", "kind": "datetime"},
        {"label": "Found", "field": "files_found", "kind": "number"},
        {"label": "New", "field": "files_imported", "kind": "number"},
        {"label": "Message", "field": "message"},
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
