from django.contrib import admin

from apps.core.models import (
    ApiKey,
    AppSetting,
    BackgroundJob,
    Notification,
    ScheduledTask,
)


@admin.register(AppSetting)
class AppSettingAdmin(admin.ModelAdmin):
    list_display = ("instance_name", "theme", "language", "log_level", "updated_at")


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ("name", "masked_key", "enabled", "user", "last_used_at", "created_at")
    list_filter = ("enabled",)
    search_fields = ("name", "key")
    readonly_fields = ("key", "created_at", "last_used_at")


@admin.register(BackgroundJob)
class BackgroundJobAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "status", "platform", "user", "finished_at")
    list_filter = ("kind", "status")
    search_fields = ("message", "platform__name")
    readonly_fields = ("created_at", "finished_at")


@admin.register(ScheduledTask)
class ScheduledTaskAdmin(admin.ModelAdmin):
    list_display = (
        "kind",
        "enabled",
        "interval_hours",
        "next_run_at",
        "last_run_at",
        "last_status",
    )
    list_filter = ("enabled", "last_status")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "level", "title", "read_at")
    list_filter = ("level", "read_at")
    search_fields = ("title", "message")
    readonly_fields = ("created_at",)
