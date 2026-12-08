from django.urls import reverse_lazy

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.library.forms import RootFolderForm
from apps.library.models import GameFile, LibraryScan, RootFolder


class RootFolderListView(SearchListView):
    model = RootFolder
    nav = "library"
    page_title = "Library"
    page_subtitle = "Folders scanned for ROM files"
    search_fields = ["path", "platform__name"]
    select_related = ["platform"]
    add_url_name = "library:root_add"
    add_label = "Add root folder"
    edit_url_name = "library:root_edit"
    delete_url_name = "library:root_delete"
    empty_message = "No root folders configured yet."
    columns = [
        {"label": "Path", "field": "path"},
        {"label": "Platform", "field": "platform.name"},
        {"label": "Accessible", "field": "accessible", "kind": "bool"},
        {"label": "Free space", "field": "free_space", "kind": "bytes"},
        {"label": "Total space", "field": "total_space", "kind": "bytes"},
    ]


class RootFolderCreateView(PreservarrCreateView):
    model = RootFolder
    form_class = RootFolderForm
    nav = "library"
    page_title = "Add root folder"
    page_subtitle = "Point Preservarr at a ROM directory"
    cancel_url_name = "library:list"


class RootFolderUpdateView(PreservarrUpdateView):
    model = RootFolder
    form_class = RootFolderForm
    nav = "library"
    page_title = "Edit root folder"
    cancel_url_name = "library:list"


class RootFolderDeleteView(PreservarrDeleteView):
    model = RootFolder
    nav = "library"
    page_title = "Delete root folder"
    success_url = reverse_lazy("library:list")
    success_message = "Root folder deleted."


class GameFileListView(SearchListView):
    model = GameFile
    nav = "library"
    page_title = "Files"
    page_subtitle = "ROM files discovered in the library"
    search_fields = ["file_name", "relative_path", "game__title", "root__path"]
    select_related = ["root", "game", "game__platform"]
    delete_url_name = "library:file_delete"
    empty_message = "No files indexed yet. Run a library scan."
    columns = [
        {"label": "File", "field": "file_name", "subfield": "relative_path"},
        {"label": "Game", "field": "game.title"},
        {"label": "Platform", "field": "game.platform.name"},
        {"label": "Size", "field": "size_bytes", "kind": "bytes"},
        {"label": "CRC32", "field": "crc32", "kind": "mono"},
        {"label": "Primary", "field": "is_primary", "kind": "bool"},
    ]


class GameFileDeleteView(PreservarrDeleteView):
    model = GameFile
    nav = "library"
    page_title = "Delete file record"
    success_url = reverse_lazy("library:files")
    success_message = "File record deleted. The ROM on disk was left untouched."


class LibraryScanListView(SearchListView):
    model = LibraryScan
    nav = "library"
    page_title = "Scans"
    page_subtitle = "History of library scans"
    search_fields = ["root__path", "message"]
    select_related = ["root"]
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
