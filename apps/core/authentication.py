from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from apps.core.models import ApiKey


class ApiKeyAuthentication(BaseAuthentication):
    """Authenticate requests that carry an ``X-Api-Key`` header.

    API keys are deliberately accepted only as a header. Query-string keys
    leak through access logs, browser history and referrer headers, so they
    are not supported.
    """

    def authenticate(self, request):
        raw_key = request.headers.get("X-Api-Key")
        if not raw_key:
            return None

        try:
            api_key = ApiKey.objects.select_related("user").get(
                key=raw_key, enabled=True
            )
        except ApiKey.DoesNotExist as exc:
            raise AuthenticationFailed("Invalid API key.") from exc

        if api_key.is_expired:
            raise AuthenticationFailed("This API key has expired.")

        from apps.core.security import client_ip

        origin = (
            request.headers.get("Origin")
            or request.headers.get("Referer")
            or ""
        )
        ApiKey.objects.filter(pk=api_key.pk).update(
            last_used_at=timezone.now(),
            last_used_ip=client_ip(request)[:64],
            last_used_origin=origin[:255],
        )
        return (api_key.user, api_key)

    def authenticate_header(self, request):
        return "X-Api-Key"
