from rest_framework import serializers

from apps.core.models import ApiKey, AppSetting
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.indexers.models import Indexer
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform


class PlatformSerializer(serializers.ModelSerializer):
    game_count = serializers.IntegerField(read_only=True, required=False, default=0)

    class Meta:
        model = Platform
        fields = "__all__"
        read_only_fields = ["slug", "created_at"]


class GameSerializer(serializers.ModelSerializer):
    platform_name = serializers.CharField(source="platform.name", read_only=True)
    status_display = serializers.SerializerMethodField()
    cover_url = serializers.SerializerMethodField()

    class Meta:
        model = Game
        fields = "__all__"
        read_only_fields = [
            "sort_title",
            "slug",
            "cover_url",
            "cover_path",
            "cover_remote_url",
            "status",
            "added_at",
            "updated_at",
        ]

    def get_status_display(self, obj) -> str:
        return obj.display_status_label

    def get_cover_url(self, obj) -> str:
        return obj.cover_url


class RootFolderSerializer(serializers.ModelSerializer):
    platform_name = serializers.CharField(
        source="platform.name", read_only=True, default=""
    )

    class Meta:
        model = RootFolder
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]


class GameFileSerializer(serializers.ModelSerializer):
    game_title = serializers.CharField(source="game.title", read_only=True, default="")
    root_path = serializers.CharField(source="root.path", read_only=True)

    class Meta:
        model = GameFile
        fields = "__all__"
        read_only_fields = ["imported_at"]


class LibraryScanSerializer(serializers.ModelSerializer):
    root_path = serializers.CharField(source="root.path", read_only=True)
    status_display = serializers.SerializerMethodField()

    class Meta:
        model = LibraryScan
        fields = "__all__"
        read_only_fields = ["started_at", "finished_at"]

    def get_status_display(self, obj) -> str:
        return obj.get_status_display()


class IndexerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Indexer
        fields = "__all__"
        read_only_fields = ["added_at", "updated_at"]
        extra_kwargs = {"api_key": {"write_only": True, "required": False}}


class DownloadClientSerializer(serializers.ModelSerializer):
    class Meta:
        model = DownloadClient
        fields = "__all__"
        read_only_fields = ["added_at", "updated_at"]
        extra_kwargs = {
            "password": {"write_only": True, "required": False},
            "api_key": {"write_only": True, "required": False},
        }


class DownloadItemSerializer(serializers.ModelSerializer):
    game_title = serializers.CharField(source="game.title", read_only=True, default="")
    client_name = serializers.CharField(source="client.name", read_only=True)

    class Meta:
        model = DownloadItem
        fields = "__all__"
        read_only_fields = ["added_at", "updated_at"]


class HistoryEventSerializer(serializers.ModelSerializer):
    game_title = serializers.CharField(source="game.title", read_only=True, default="")
    event_type_display = serializers.CharField(
        source="get_event_type_display", read_only=True
    )

    class Meta:
        model = HistoryEvent
        fields = "__all__"
        read_only_fields = ["created_at"]


class AppSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppSetting
        fields = "__all__"
        read_only_fields = ["updated_at"]
        # Never return credentials over the API. They can still be updated by
        # an administrator, but reading the resource will not leak them.
        extra_kwargs = {
            "screenscraper_devpassword": {
                "write_only": True,
                "required": False,
            },
            "screenscraper_password": {
                "write_only": True,
                "required": False,
            },
            "igdb_client_secret": {
                "write_only": True,
                "required": False,
            },
            "thegamesdb_api_key": {
                "write_only": True,
                "required": False,
            },
            "mobygames_api_key": {
                "write_only": True,
                "required": False,
            },
            "romm_api_key": {
                "write_only": True,
                "required": False,
            },
        }


class ApiKeySerializer(serializers.ModelSerializer):
    scope_labels = serializers.ListField(
        child=serializers.CharField(), read_only=True
    )

    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = ApiKey
        fields = [
            "id",
            "name",
            "masked_key",
            "scopes",
            "scope_labels",
            "expires_at",
            "is_expired",
            "enabled",
            "user",
            "created_at",
            "last_used_at",
            "last_used_ip",
            "last_used_origin",
        ]
        read_only_fields = [
            "created_at",
            "last_used_at",
            "last_used_ip",
            "last_used_origin",
            "scope_labels",
        ]
