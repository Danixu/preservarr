"""Role-based web access rules.

The rules live in one place so the middleware, templates and tests agree on
which actions each role can perform.
"""

from __future__ import annotations

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}

# Views that any authenticated user may use even in read-only mode. They only
# change the current user's preferences or end the session.
PERSONAL_VIEWS = {
    "core:profile",
    "core:profile_2fa",
    "core:passkey_register_options",
    "core:passkey_register_verify",
    "core:passkey_delete",
    "core:saved_view_create",
    "core:saved_view_delete",
    "core:set_language",
    "core:logout",
    "core:notifications_read_all",
    "core:login_2fa",
    "core:password_reset",
    "core:password_reset_done",
    "core:password_reset_confirm",
    "core:password_reset_complete",
}

# Configuration and user-management pages restricted to administrators.
ADMIN_ONLY_VIEWS = {
    "core:metrics",
    "core:metrics_snapshot",
    "core:logs",
    "core:health_status",
    "core:health_run",
    "core:integrity",
    "core:integrity_run",
    "core:integrity_issue_action",
    "core:backups",
    "core:backup_create",
    "core:backup_download",
    "core:backup_delete",
    "core:backup_restore",
    "core:settings",
    "core:scheduled_tasks",
    "core:users",
    "core:user_add",
    "core:user_edit",
    "core:user_delete",
    "core:api_key_create",
    "core:api_key_delete",
    "core:webhook_add",
    "core:webhook_edit",
    "core:webhook_delete",
}

# Pages that remain browsable but never accept changes from a viewer.
VIEWER_ALLOWED_WRITES = PERSONAL_VIEWS
