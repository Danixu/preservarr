from django.urls import path

from apps.games import views

app_name = "games"

urlpatterns = [
    path("", views.GamePlatformIndexView.as_view(), name="list"),
    path(
        "events/",
        views.platform_index_events,
        name="platform_index_events",
    ),
    path("search/", views.GameSearchView.as_view(), name="search"),
    path("platform/<int:pk>/", views.PlatformGamesView.as_view(), name="platform"),
    path(
        "platform/<int:pk>/events/",
        views.platform_games_events,
        name="platform_events",
    ),
    path(
        "platform/<int:pk>/auto-search/",
        views.PlatformAutoSearchView.as_view(),
        name="platform_auto_search",
    ),
    path(
        "platform/<int:pk>/covers/",
        views.PlatformCoverUpdateView.as_view(),
        name="platform_covers",
    ),
    path(
        "platform/<int:pk>/scan/",
        views.PlatformScanView.as_view(),
        name="platform_scan",
    ),
    path(
        "platform/<int:pk>/metadata/",
        views.PlatformMetadataUpdateView.as_view(),
        name="platform_metadata",
    ),
    path(
        "platform/<int:pk>/rename/",
        views.PlatformRenameApplyView.as_view(),
        name="platform_rename",
    ),
    path(
        "platform/<int:pk>/rename/preview/",
        views.PlatformRenamePreviewView.as_view(),
        name="platform_rename_preview",
    ),
    path(
        "platform/<int:pk>/duplicates/",
        views.PlatformDuplicatesApplyView.as_view(),
        name="platform_duplicates",
    ),
    path(
        "platform/<int:pk>/duplicates/preview/",
        views.PlatformDuplicatesPreviewView.as_view(),
        name="platform_duplicates_preview",
    ),
    path(
        "platform/<int:pk>/duplicates/ignore/",
        views.PlatformDuplicatesIgnoreView.as_view(),
        name="platform_duplicates_ignore",
    ),
    path(
        "bulk-monitor/",
        views.GameBulkMonitorView.as_view(),
        name="bulk_monitor",
    ),
    path(
        "bulk-status/",
        views.GameBulkStatusView.as_view(),
        name="bulk_status",
    ),
    path(
        "bulk-delete-files/",
        views.GameBulkDeleteFilesView.as_view(),
        name="bulk_delete_files",
    ),
    path(
        "bulk-delete/",
        views.GameBulkDeleteView.as_view(),
        name="bulk_delete",
    ),
    path("<int:pk>/", views.GameDetailView.as_view(), name="detail"),
    path(
        "<int:pk>/files/<int:file_pk>/delete/",
        views.GameFileDeleteFromDiskView.as_view(),
        name="file_delete",
    ),
    path(
        "<int:pk>/auto-search/",
        views.GameAutoSearchView.as_view(),
        name="auto_search",
    ),
    path(
        "<int:pk>/releases/",
        views.GameReleaseSearchView.as_view(),
        name="releases",
    ),
    path(
        "<int:pk>/releases/start/",
        views.GameReleaseSearchStartView.as_view(),
        name="release_search_start",
    ),
    path(
        "<int:pk>/releases/<int:job_id>/status/",
        views.GameReleaseSearchStatusView.as_view(),
        name="release_search_status",
    ),
    path(
        "<int:pk>/releases/<int:job_id>/events/",
        views.release_search_events,
        name="release_search_events",
    ),
    path(
        "<int:pk>/releases/download/",
        views.GameReleaseDownloadView.as_view(),
        name="release_download",
    ),
    path("<int:pk>/edit/", views.GameUpdateView.as_view(), name="edit"),
    path(
        "<int:pk>/monitor/",
        views.GameMonitorToggleView.as_view(),
        name="monitor",
    ),
    path(
        "<int:pk>/cover/",
        views.GameCoverUpdateView.as_view(),
        name="cover",
    ),
    path("<int:pk>/delete/", views.GameDeleteView.as_view(), name="delete"),
]
