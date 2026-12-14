from django.conf import settings
from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.core.exceptions import PermissionDenied
from django.utils import translation

from apps.core import access
from apps.core.app_setting_cache import (
    disable_app_setting_cache,
    enable_app_setting_cache,
)
from apps.core.context import reset_current_user, set_current_user
from apps.core.i18n import normalize_language

LANGUAGE_SESSION_KEY = "preservarr_language"


def resolve_language(request) -> str:
    candidates = []
    try:
        candidates.append(request.session.get(LANGUAGE_SESSION_KEY))
    except Exception:
        pass
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        try:
            candidates.append(user.preservarr_profile.language)
        except Exception:
            pass
    try:
        from apps.core.models import AppSetting

        candidates.append(AppSetting.get_solo().language)
    except Exception:
        pass
    from django.conf import settings

    candidates.append(settings.LANGUAGE_CODE)
    for candidate in candidates:
        if not candidate:
            continue
        language = normalize_language(candidate)
        if language in {"en", "es"}:
            return language
    return "en"


class SecurityHeadersMiddleware:
    """Add Permissions-Policy and a report-only/enforced CSP."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        permissions_policy = getattr(
            settings, "PRESERVARR_PERMISSIONS_POLICY", ""
        )
        if permissions_policy:
            response.headers["Permissions-Policy"] = permissions_policy
        policy = getattr(
            settings, "PRESERVARR_CONTENT_SECURITY_POLICY", ""
        )
        if policy:
            header = (
                "Content-Security-Policy-Report-Only"
                if getattr(settings, "PRESERVARR_CSP_REPORT_ONLY", True)
                else "Content-Security-Policy"
            )
            response.headers[header] = policy
        return response


class LanguagePreferenceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = resolve_language(request)
        request.preservarr_language = language
        request.LANGUAGE_CODE = language
        translation.activate(language)
        try:
            return self.get_response(request)
        finally:
            translation.deactivate()


class AppSettingCacheMiddleware:
    """Read the singleton settings row at most once per request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = enable_app_setting_cache()
        try:
            return self.get_response(request)
        finally:
            disable_app_setting_cache(token)


class CurrentUserMiddleware:
    """Expose the request user to services without passing it everywhere."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        token = set_current_user(
            user if user is not None and user.is_authenticated else None
        )
        try:
            from apps.core.security import touch_session

            touch_session(request)
            return self.get_response(request)
        finally:
            reset_current_user(token)


class RoleAccessMiddleware:
    """Enforce the administrator, editor and viewer rules for web requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        from apps.core.models import AppSetting, UserProfile
        from apps.core.roles import effective_role

        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return None
        if request.path.startswith(("/api/", "/admin/")):
            return None

        view_name = getattr(request.resolver_match, "view_name", "") or ""
        role = effective_role(user)
        is_safe = request.method in access.SAFE_METHODS
        is_admin = role == UserProfile.Role.ADMIN

        if view_name in access.ADMIN_ONLY_VIEWS and not is_admin:
            raise PermissionDenied

        if is_admin:
            from apps.core.models import AppSetting

            setting = AppSetting.get_solo()
            required = bool(getattr(setting, "require_2fa_admins", False))
            if (
                required
                and not user.preservarr_profile.totp_enabled
                and not user.passkeys.exists()
                and view_name
                not in {
                    "core:profile",
                    "core:logout",
                    "core:login_2fa",
                    "core:passkey_register_options",
                    "core:passkey_register_verify",
                }
            ):
                from django.contrib import messages
                from django.shortcuts import redirect
                from django.utils.translation import gettext as _

                messages.warning(
                    request,
                    _(
                        "Administrators must configure two-factor "
                        "authentication or a passkey before continuing."
                    ),
                )
                return redirect("core:profile")

        if not is_safe and role == UserProfile.Role.VIEWER:
            if view_name not in access.VIEWER_ALLOWED_WRITES:
                raise PermissionDenied

        if not is_safe and not is_admin:
            try:
                read_only = AppSetting.get_solo().read_only_mode
            except Exception:
                read_only = False
            if read_only and view_name not in access.PERSONAL_VIEWS:
                raise PermissionDenied
        return None


class PreservarrLoginRequiredMiddleware(LoginRequiredMiddleware):
    """Require a logged-in user for the web UI.

    API paths are exempt so DRF can keep returning proper 401/403 responses
    based on the ``X-Api-Key`` header instead of redirecting to the login page.
    """

    exempt_prefixes = ("/api/", "/admin/")

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.path.startswith(self.exempt_prefixes):
            return None
        return super().process_view(request, view_func, view_args, view_kwargs)
