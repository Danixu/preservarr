from django.contrib import admin

from apps.core.models import (
    ApiKey,
    AppSetting,
    BackgroundJob,
    Notification,
    ScheduledTask,
    UserProfile,
    Webhook,
    WebhookDelivery,
)


@admin.register(AppSetting)
class AppSettingAdmin(admin.ModelAdmin):
    list_display = (
        "instance_name",
        "theme",
        "language",
        "log_level",
        "read_only_mode",
        "updated_at",
    )


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "totp_enabled", "language")
    list_filter = ("role", "totp_enabled")
    search_fields = ("user__username", "user__email")
    readonly_fields = ("totp_secret", "totp_recovery_codes")


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "masked_key",
        "enabled",
        "scopes",
        "expires_at",
        "user",
        "last_used_at",
        "last_used_ip",
        "created_at",
    )
    list_filter = ("enabled",)
    search_fields = ("name", "key")
    readonly_fields = (
        "key",
        "created_at",
        "last_used_at",
        "last_used_ip",
        "last_used_origin",
    )


@admin.register(BackgroundJob)
class BackgroundJobAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "kind",
        "status",
        "platform",
        "user",
        "finished_at",
        "duration_ms",
        "processed_files",
        "processed_bytes",
    )
    list_filter = ("kind", "status")
    search_fields = ("message", "platform__name")
    readonly_fields = (
        "created_at",
        "finished_at",
        "duration_ms",
        "processed_files",
        "processed_bytes",
    )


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


@admin.register(Webhook)
class WebhookAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "min_level", "enabled", "updated_at")
    list_filter = ("kind", "enabled", "min_level")
    search_fields = ("name", "url")


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "webhook",
        "notification",
        "status",
        "attempts",
        "delivered_at",
    )
    list_filter = ("status", "webhook")
    search_fields = ("webhook__name", "notification__title", "last_error")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "level", "title", "read_at")
    list_filter = ("level", "read_at")
    search_fields = ("title", "message")
    readonly_fields = ("created_at",)
