from django.contrib import admin

from apps.platforms.models import Platform


@admin.register(Platform)
class PlatformAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "slug",
        "manufacturer",
        "generation",
        "managed",
        "monitored",
        "search_missing",
        "sort_order",
    )
    list_filter = ("managed", "monitored", "bios_required")
    search_fields = ("name", "manufacturer", "slug")
    readonly_fields = ("name", "slug", "folder_name", "icon", "sort_order")

    def has_add_permission(self, request):
        # The catalogue is created by migrations; custom platforms are not allowed.
        return False

    def has_delete_permission(self, request, obj=None):
        return False
