from django.contrib.auth.middleware import LoginRequiredMiddleware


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
