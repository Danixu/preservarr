from django.contrib import admin

from apps.downloadclients.models import DownloadClient, DownloadItem


@admin.register(DownloadClient)
class DownloadClientAdmin(admin.ModelAdmin):
    list_display = ("name", "protocol", "implementation", "host", "enabled", "priority")
    list_filter = ("protocol", "implementation", "enabled")
    search_fields = ("name", "host")


@admin.register(DownloadItem)
class DownloadItemAdmin(admin.ModelAdmin):
    list_display = ("title", "client", "game", "status", "progress", "added_at")
    list_filter = ("status", "client")
    search_fields = ("title", "game__title", "external_id")
    autocomplete_fields = ("game",)
