from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.core.models import ApiKey


class HasApiKeyOrStaff(BasePermission):
    """Allow API keys with enough scope, or an authenticated staff session.

    The required scope defaults to ``read`` for safe methods and ``write`` for
    changes. Individual views can set ``required_scope = "admin"`` for
    sensitive configuration resources.
    """

    message = (
        "A valid X-Api-Key header with enough scope or an authenticated staff "
        "session is required."
    )

    def has_permission(self, request, view):
        if request.method not in SAFE_METHODS:
            from apps.core.models import AppSetting

            if AppSetting.get_solo().read_only_mode:
                if isinstance(request.auth, ApiKey):
                    if request.auth.has_scope(ApiKey.Scope.ADMIN):
                        return True
                    self.message = "The instance is in read-only mode."
                    return False
                if not (request.user and request.user.is_staff):
                    self.message = "The instance is in read-only mode."
                    return False

        if isinstance(request.auth, ApiKey):
            required = getattr(view, "required_scope", None)
            if required is None:
                required = (
                    ApiKey.Scope.READ
                    if request.method in SAFE_METHODS
                    else ApiKey.Scope.WRITE
                )
            return request.auth.has_scope(required)

        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_staff
            and not (request.auth is not None and not isinstance(request.auth, ApiKey))
        )
