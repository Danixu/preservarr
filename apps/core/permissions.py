from rest_framework.permissions import BasePermission

from apps.core.models import ApiKey


class HasApiKeyOrStaff(BasePermission):
    """Allow requests authenticated with a valid API key or staff session."""

    message = "A valid X-Api-Key header or an authenticated staff session is required."

    def has_permission(self, request, view):
        if isinstance(request.auth, ApiKey):
            return True
        user = request.user
        return bool(user and user.is_authenticated and user.is_staff)
