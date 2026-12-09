from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.utils import translation

from apps.core.i18n import normalize_language, translate_html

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


class TranslationMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        language = getattr(request, "preservarr_language", "en")
        if (
            language == "en"
            or getattr(response, "streaming", False)
            or response.status_code != 200
        ):
            return response
        content_type = response.get("Content-Type", "")
        if "text/html" not in content_type:
            return response
        try:
            response.content = translate_html(
                response.content.decode(response.charset), language
            ).encode(response.charset)
        except (UnicodeDecodeError, AttributeError):
            return response
        return response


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
