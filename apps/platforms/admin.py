from django.contrib import admin

from apps.platforms.models import Platform


@admin.register(Platform)
class PlatformAdmin(admin.ModelAdmin):
    list_display = ("name", "manufacturer", "generation", "monitored", "sort_order")
    list_filter = ("monitored", "bios_required")
    search_fields = ("name", "manufacturer")
    prepopulated_fields = {"slug": ("name",)}
