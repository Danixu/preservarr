from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from apps.core.models import ApiKey


class ApiKeyAuthentication(BaseAuthentication):
    """Authenticate requests that carry an ``X-Api-Key`` header.

    The query-string variant (``?apikey=...``) is also accepted so it is
    easy to test the API from a browser or with curl.
    """

    def authenticate(self, request):
        raw_key = request.headers.get("X-Api-Key") or request.query_params.get("apikey")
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

        ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=timezone.now())
        return (api_key.user, api_key)

    def authenticate_header(self, request):
        return "X-Api-Key"
