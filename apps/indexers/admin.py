from django.contrib import admin

from apps.indexers.models import Indexer


@admin.register(Indexer)
class IndexerAdmin(admin.ModelAdmin):
    list_display = ("name", "protocol", "implementation", "enabled", "priority")
    list_filter = ("protocol", "implementation", "enabled")
    search_fields = ("name", "base_url")
