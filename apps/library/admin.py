from django.contrib import admin

from apps.library.models import GameFile, LibraryScan, RootFolder


@admin.register(RootFolder)
class RootFolderAdmin(admin.ModelAdmin):
    list_display = ("path", "platform", "accessible", "free_space", "total_space")
    list_filter = ("accessible", "platform")
    search_fields = ("path",)


@admin.register(GameFile)
class GameFileAdmin(admin.ModelAdmin):
    list_display = ("file_name", "game", "root", "size_bytes", "crc32", "imported_at")
    list_filter = ("root", "is_primary", "extension")
    search_fields = ("file_name", "relative_path", "game__title", "crc32")
    autocomplete_fields = ("game",)


@admin.register(LibraryScan)
class LibraryScanAdmin(admin.ModelAdmin):
    list_display = ("root", "status", "started_at", "finished_at", "files_found", "files_imported")
    list_filter = ("status", "root")
    search_fields = ("root__path", "message")
