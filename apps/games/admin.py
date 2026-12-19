from django.contrib import admin

from apps.games.models import Game


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = ("title", "short_name", "platform", "region", "status", "monitored", "release_year")
    list_filter = ("platform", "status", "region", "monitored")
    search_fields = ("title", "short_name", "developer", "publisher", "slug")
    readonly_fields = ("status",)
    autocomplete_fields = ("platform",)
