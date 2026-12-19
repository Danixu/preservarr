from pathlib import Path

from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import APIView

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
    RootFolderSerializer,
)
from apps.core.models import ApiKey, AppSetting
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.indexers.models import Indexer
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform


class SearchViewSet(viewsets.ModelViewSet):
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = []
    ordering_fields = "__all__"


class PlatformViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only: platforms come from the predefined RomM catalogue."""

    queryset = (
        Platform.objects.managed()
        .annotate(game_count=Count("games"))
        .ordered()
    )
    serializer_class = PlatformSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "manufacturer", "slug"]
    ordering_fields = "__all__"


class GameViewSet(SearchViewSet):
    queryset = Game.objects.select_related("platform").all()
    serializer_class = GameSerializer
    search_fields = ["title", "short_name", "developer", "publisher", "platform__name"]
    filterset_fields = ["platform", "status", "monitored", "region"]

    def get_queryset(self):
        queryset = super().get_queryset()
        for field, length in (("crc", 8), ("md5", 32), ("sha1", 40)):
            value = (self.request.query_params.get(field) or "").strip()
            if len(value) == length:
                column = "crc32" if field == "crc" else field
                return queryset.filter(
                    **{f"files__{column}__iexact": value}
                ).distinct()
        return queryset


class RootFolderViewSet(SearchViewSet):
    queryset = RootFolder.objects.select_related("platform").all()
    serializer_class = RootFolderSerializer
    search_fields = ["path", "platform__name"]
    required_scope = ApiKey.Scope.ADMIN


class GameFileViewSet(SearchViewSet):
    queryset = GameFile.objects.select_related("root", "game").all()
    serializer_class = GameFileSerializer
    search_fields = [
        "file_name",
        "relative_path",
        "game__title",
        "crc32",
        "md5",
        "sha1",
    ]
    filterset_fields = ["root", "game", "validation", "extension"]


class LibraryScanViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = LibraryScan.objects.select_related("root").all()
    serializer_class = LibraryScanSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = "__all__"


class IndexerViewSet(SearchViewSet):
    queryset = Indexer.objects.all()
    serializer_class = IndexerSerializer
    search_fields = ["name", "base_url"]
    filterset_fields = ["protocol", "enabled"]
    required_scope = ApiKey.Scope.ADMIN


class DownloadClientViewSet(SearchViewSet):
    queryset = DownloadClient.objects.all()
    serializer_class = DownloadClientSerializer
    search_fields = ["name", "host"]
    filterset_fields = ["protocol", "enabled"]
    required_scope = ApiKey.Scope.ADMIN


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
    required_scope = ApiKey.Scope.ADMIN

    def get_object(self):
        return AppSetting.get_solo()


class ApiKeyViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ApiKey.objects.all()
    serializer_class = ApiKeySerializer
    search_fields = ["name"]
    required_scope = ApiKey.Scope.ADMIN


def _api_event(request, title: str, message: str, url: str = "") -> None:
    from django.contrib.auth import get_user_model

    from apps.core.models import Notification
    from apps.core.tasks import notify

    recipient = request.user
    if recipient is None or not getattr(recipient, "is_authenticated", False):
        recipient = (
            get_user_model()
            .objects.filter(is_active=True)
            .order_by("-is_superuser", "-is_staff", "pk")
            .first()
        )
    notify(
        recipient,
        title,
        message,
        level=Notification.Level.INFO,
        url=url,
        category="api",
    )


class ScanActionView(APIView):
    required_scope = ApiKey.Scope.WRITE

    def post(self, request, version=None):
        from apps.core.tasks import (
            start_library_scan,
            start_library_scan_all,
        )

        platform_id = request.data.get("platform")
        full = bool(request.data.get("full"))
        if platform_id:
            platform = get_object_or_404(
                Platform.objects.managed(), pk=platform_id
            )
            job, _started = start_library_scan(
                platform, request.user, full=full
            )
            jobs = [job]
        else:
            jobs = start_library_scan_all(request.user)
        _api_event(
            request,
            "Library scan requested through the API",
            f"{len(jobs)} scan job(s) queued.",
            "/library/scans/",
        )
        return Response(
            {
                "jobs": [
                    {
                        "id": job.pk,
                        "status": job.status,
                        "platform": job.platform_id,
                    }
                    for job in jobs
                ]
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ImportActionView(APIView):
    required_scope = ApiKey.Scope.WRITE

    def post(self, request, version=None):
        from apps.core.tasks import start_folder_import

        path = str(request.data.get("path") or "").strip()
        if not path or not Path(path).is_dir():
            return Response(
                {"error": "The import folder does not exist."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        mode = request.data.get("mode") or "copy"
        if mode not in {"copy", "move", "hardlink"}:
            return Response(
                {"error": "Invalid import mode."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        job = start_folder_import(
            path,
            request.user,
            mode=mode,
            dry_run=bool(request.data.get("dry_run")),
        )
        _api_event(
            request,
            "Import requested through the API",
            f"Import of {path} queued.",
            "/import/",
        )
        return Response(
            {"job": {"id": job.pk, "status": job.status}},
            status=status.HTTP_202_ACCEPTED,
        )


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
                "indexers": f"{base}indexers/",
                "downloadclients": f"{base}downloadclients/",
                "downloadqueue": f"{base}downloadqueue/",
                "history": f"{base}history/",
                "settings": f"{base}settings/",
                "apikeys": f"{base}apikeys/",
                "status": f"{base}status/",
                "actions": f"{base}actions/",
                "schema": f"{base}schema/",
                "docs": f"{base}docs/",
            },
        }
    )


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
def system_status(request, version=None, **kwargs):
    """Aggregated library counters, useful for dashboards."""
    return Response(
        {
            "version": request.version,
            "games": Game.objects.count(),
            "monitored": Game.objects.filter(monitored=True).count(),
            "platforms": Platform.objects.managed().count(),
            "files": GameFile.objects.count(),
            "library_size": GameFile.objects.aggregate(total=Sum("size_bytes"))["total"]
            or 0,
            "queue": DownloadItem.objects.exclude(
                status=DownloadItem.Status.COMPLETED
            ).count(),
            "indexers": Indexer.objects.filter(enabled=True).count(),
            "download_clients": DownloadClient.objects.filter(enabled=True).count(),
            "games_by_status": {
                row["status"]: row["total"]
                for row in Game.objects.values("status").annotate(total=Count("id"))
            },
        }
    )
