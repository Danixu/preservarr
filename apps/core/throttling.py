from rest_framework.throttling import SimpleRateThrottle

from apps.core.models import ApiKey


class ApiKeyRateThrottle(SimpleRateThrottle):
    """Rate limit requests by API key instead of by user.

    Staff sessions are not throttled here so browser usage of the browsable
    API keeps working normally.
    """

    scope = "api"

    def get_cache_key(self, request, view):
        if not isinstance(request.auth, ApiKey):
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"key-{request.auth.pk}",
        }
