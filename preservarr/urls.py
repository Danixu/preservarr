"""Root URL configuration for Preservarr."""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path

urlpatterns = [
    path("", include("apps.core.urls")),
    path("games/", include("apps.games.urls")),
    path("platforms/", include("apps.platforms.urls")),
    path("library/", include("apps.library.urls")),
    path("indexers/", include("apps.indexers.urls")),
    path("import/", include("apps.indexers.importer_urls")),
    path("downloads/", include("apps.downloadclients.urls")),
    path("history/", include("apps.history.urls")),
    path("api/<version>/", include("apps.api.urls")),
    path("admin/", admin.site.urls),
]

if settings.DEBUG:
    from django.views.static import serve

    urlpatterns += [
        re_path(
            r"^media/(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT},
            name="media",
        ),
    ]

admin.site.site_header = "Preservarr administration"
admin.site.site_title = "Preservarr"
admin.site.index_title = "Library management"
