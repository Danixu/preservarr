from django.contrib import admin

from apps.dats.models import DatFile, DatGame


@admin.register(DatFile)
class DatFileAdmin(admin.ModelAdmin):
    list_display = (
        "platform",
        "role",
        "label",
        "is_primary",
        "name",
        "version",
        "source",
        "entry_count",
        "checked_at",
        "updated_at",
    )
    list_filter = ("source", "role", "is_primary")
    search_fields = ("platform__name", "platform__slug", "name", "version")
    readonly_fields = (
        "checksum",
        "clone_list_checksum",
        "entry_count",
        "checked_at",
        "updated_at",
        "created_at",
    )


@admin.register(DatGame)
class DatGameAdmin(admin.ModelAdmin):
    list_display = ("name", "dat", "region", "crc", "cloneof", "variant_group")
    list_filter = ("dat__platform", "region")
    search_fields = ("name", "rom_name", "crc", "cloneof", "variant_group")
    raw_id_fields = ("dat",)
