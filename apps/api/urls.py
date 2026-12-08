from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.api import views

router = DefaultRouter()
router.register("platforms", views.PlatformViewSet, basename="platform")
router.register("games", views.GameViewSet, basename="game")
router.register("rootfolders", views.RootFolderViewSet, basename="rootfolder")
router.register("files", views.GameFileViewSet, basename="gamefile")
router.register("scans", views.LibraryScanViewSet, basename="libraryscan")
router.register("qualityprofiles", views.QualityProfileViewSet, basename="qualityprofile")
router.register("indexers", views.IndexerViewSet, basename="indexer")
router.register("downloadclients", views.DownloadClientViewSet, basename="downloadclient")
router.register("downloadqueue", views.DownloadItemViewSet, basename="downloaditem")
router.register("history", views.HistoryEventViewSet, basename="historyevent")
router.register("settings", views.AppSettingViewSet, basename="appsetting")
router.register("apikeys", views.ApiKeyViewSet, basename="apikey")

urlpatterns = [
    path("", views.api_root, name="root"),
    path("status/", views.system_status, name="status"),
    path("auth/", include("rest_framework.urls")),
    *router.urls,
]
