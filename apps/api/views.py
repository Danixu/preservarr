from django.db.models import Count, Sum
from rest_framework import filters, mixins, viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.api.serializers import (
    ApiKeySerializer,
    AppSettingSerializer,
    DownloadClientSerializer,
    DownloadItemSerializer,
    GameFileSerializer,
    GameSerializer,
    HistoryEventSerializer,
    IndexerSerializer,
    LibraryScanSerializer,
    PlatformSerializer,
    QualityProfileSerializer,
    RootFolderSerializer,
)
from apps.core.models import ApiKey, AppSetting
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.indexers.models import Indexer
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform
from apps.quality.models import QualityProfile


class SearchViewSet(viewsets.ModelViewSet):
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = []
    ordering_fields = "__all__"


class PlatformViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only: platforms come from the predefined RomM catalogue."""

    queryset = (
        Platform.objects.filter(managed=True)
        .annotate(game_count=Count("games"))
        .order_by("sort_order", "name")
    )
    serializer_class = PlatformSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "manufacturer", "slug"]
    ordering_fields = "__all__"


class GameViewSet(SearchViewSet):
    queryset = Game.objects.select_related("platform").all()
    serializer_class = GameSerializer
    search_fields = ["title", "developer", "publisher", "platform__name"]
    filterset_fields = ["platform", "status", "monitored", "region"]


class RootFolderViewSet(SearchViewSet):
    queryset = RootFolder.objects.select_related("platform").all()
    serializer_class = RootFolderSerializer
    search_fields = ["path", "platform__name"]


class GameFileViewSet(SearchViewSet):
    queryset = GameFile.objects.select_related("root", "game").all()
    serializer_class = GameFileSerializer
    search_fields = ["file_name", "relative_path", "game__title", "crc32"]


class LibraryScanViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = LibraryScan.objects.select_related("root").all()
    serializer_class = LibraryScanSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = "__all__"


class QualityProfileViewSet(SearchViewSet):
    queryset = QualityProfile.objects.all()
    serializer_class = QualityProfileSerializer
    search_fields = ["name", "description"]


class IndexerViewSet(SearchViewSet):
    queryset = Indexer.objects.all()
    serializer_class = IndexerSerializer
    search_fields = ["name", "base_url"]
    filterset_fields = ["protocol", "enabled"]


class DownloadClientViewSet(SearchViewSet):
    queryset = DownloadClient.objects.all()
    serializer_class = DownloadClientSerializer
    search_fields = ["name", "host"]
    filterset_fields = ["protocol", "enabled"]


class DownloadItemViewSet(SearchViewSet):
    queryset = DownloadItem.objects.select_related("client", "game").all()
    serializer_class = DownloadItemSerializer
    search_fields = ["title", "game__title", "client__name"]
    filterset_fields = ["status", "client"]


class HistoryEventViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = HistoryEvent.objects.select_related("game").all()
    serializer_class = HistoryEventSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["message", "source", "game__title"]
    ordering_fields = "__all__"


class AppSettingViewSet(
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = AppSettingSerializer

    def get_object(self):
        return AppSetting.get_solo()


class ApiKeyViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ApiKey.objects.all()
    serializer_class = ApiKeySerializer
    search_fields = ["name"]


@api_view(["GET"])
def api_root(request, version=None, **kwargs):
    """Small directory of the available API resources."""
    base = request.build_absolute_uri()
    return Response(
        {
            "version": request.version,
            "resources": {
                "platforms": f"{base}platforms/",
                "games": f"{base}games/",
                "rootfolders": f"{base}rootfolders/",
                "files": f"{base}files/",
                "scans": f"{base}scans/",
                "qualityprofiles": f"{base}qualityprofiles/",
                "indexers": f"{base}indexers/",
                "downloadclients": f"{base}downloadclients/",
                "downloadqueue": f"{base}downloadqueue/",
                "history": f"{base}history/",
                "settings": f"{base}settings/",
                "apikeys": f"{base}apikeys/",
                "status": f"{base}status/",
            },
        }
    )


@api_view(["GET"])
def system_status(request, version=None, **kwargs):
    """Aggregated library counters, useful for dashboards."""
    return Response(
        {
            "version": request.version,
            "games": Game.objects.count(),
            "monitored": Game.objects.filter(monitored=True).count(),
            "platforms": Platform.objects.filter(managed=True).count(),
            "files": GameFile.objects.count(),
            "library_size": GameFile.objects.aggregate(total=Sum("size_bytes"))["total"]
            or 0,
            "queue": DownloadItem.objects.exclude(
                status=DownloadItem.Status.COMPLETED
            ).count(),
            "indexers": Indexer.objects.filter(enabled=True).count(),
            "download_clients": DownloadClient.objects.filter(enabled=True).count(),
            "quality_profiles": QualityProfile.objects.count(),
            "games_by_status": {
                row["status"]: row["total"]
                for row in Game.objects.values("status").annotate(total=Count("id"))
            },
        }
    )
