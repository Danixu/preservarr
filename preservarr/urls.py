"""Root URL configuration for Preservarr."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("", include("apps.core.urls")),
    path("games/", include("apps.games.urls")),
    path("platforms/", include("apps.platforms.urls")),
    path("library/", include("apps.library.urls")),
    path("indexers/", include("apps.indexers.urls")),
    path("downloads/", include("apps.downloadclients.urls")),
    path("quality/", include("apps.quality.urls")),
    path("history/", include("apps.history.urls")),
    path("api/<version>/", include("apps.api.urls")),
    path("admin/", admin.site.urls),
]

admin.site.site_header = "Preservarr administration"
admin.site.site_title = "Preservarr"
admin.site.index_title = "Library management"
