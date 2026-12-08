from django.contrib import admin

from apps.core.models import ApiKey, AppSetting


@admin.register(AppSetting)
class AppSettingAdmin(admin.ModelAdmin):
    list_display = ("instance_name", "theme", "language", "log_level", "updated_at")


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ("name", "masked_key", "enabled", "user", "last_used_at", "created_at")
    list_filter = ("enabled",)
    search_fields = ("name", "key")
    readonly_fields = ("key", "created_at", "last_used_at")
