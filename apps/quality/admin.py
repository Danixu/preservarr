from django.contrib import admin

from apps.quality.models import QualityProfile


@admin.register(QualityProfile)
class QualityProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "is_default", "upgrade_allowed", "cutoff")
    list_filter = ("is_default", "upgrade_allowed")
    search_fields = ("name", "description")
