from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)
from rest_framework.permissions import AllowAny
from rest_framework.routers import DefaultRouter

from apps.api import views

router = DefaultRouter()
router.register("platforms", views.PlatformViewSet, basename="platform")
router.register("games", views.GameViewSet, basename="game")
router.register("rootfolders", views.RootFolderViewSet, basename="rootfolder")
router.register("files", views.GameFileViewSet, basename="gamefile")
router.register("scans", views.LibraryScanViewSet, basename="libraryscan")
router.register("indexers", views.IndexerViewSet, basename="indexer")
router.register("downloadclients", views.DownloadClientViewSet, basename="downloadclient")
router.register("downloadqueue", views.DownloadItemViewSet, basename="downloaditem")
router.register("history", views.HistoryEventViewSet, basename="historyevent")
router.register("settings", views.AppSettingViewSet, basename="appsetting")
router.register("apikeys", views.ApiKeyViewSet, basename="apikey")

urlpatterns = [
    path("", views.api_root, name="root"),
    path("status/", views.system_status, name="status"),
    path("actions/scan/", views.ScanActionView.as_view(), name="scan"),
    path("actions/import/", views.ImportActionView.as_view(), name="import"),
    path(
        "schema/",
        SpectacularAPIView.as_view(permission_classes=[AllowAny]),
        name="schema",
    ),
    path(
        "docs/",
        SpectacularSwaggerView.as_view(
            url_name="schema", permission_classes=[AllowAny]
        ),
        name="docs",
    ),
    path(
        "settings/",
        views.AppSettingViewSet.as_view(
            {"get": "retrieve", "put": "update", "patch": "partial_update"}
        ),
        name="appsetting-singleton",
    ),
    path("auth/", include("rest_framework.urls")),
    *router.urls,
]
