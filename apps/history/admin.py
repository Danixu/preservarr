from django.contrib import admin

from apps.history.models import HistoryEvent


@admin.register(HistoryEvent)
class HistoryEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event_type", "game", "source", "message")
    list_filter = ("event_type", "source")
    search_fields = ("message", "source", "game__title")
    readonly_fields = ("created_at",)
    autocomplete_fields = ("game",)
