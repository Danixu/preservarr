from django.urls import path

from apps.library import views

app_name = "library"

urlpatterns = [
    path("files/", views.GameFileListView.as_view(), name="files"),
    path(
        "files/bulk-delete/",
        views.FileBulkDeleteView.as_view(),
        name="files_bulk_delete",
    ),
    path(
        "files/bulk-delete-disk/",
        views.FileBulkDiskDeleteView.as_view(),
        name="files_bulk_disk_delete",
    ),
    path(
        "files/unmatched/",
        views.UnmatchedFileListView.as_view(),
        name="unmatched",
    ),
    path(
        "files/unmatched/bulk-delete-record/",
        views.UnmatchedFileBulkRecordDeleteView.as_view(),
        name="unmatched_bulk_record_delete",
    ),
    path(
        "files/unmatched/bulk-delete-disk/",
        views.UnmatchedFileBulkDiskDeleteView.as_view(),
        name="unmatched_bulk_disk_delete",
    ),
    path(
        "files/unmatched/<int:pk>/ignore/",
        views.UnmatchedFileIgnoreView.as_view(),
        {"action": "ignore"},
        name="unmatched_ignore",
    ),
    path(
        "files/unmatched/<int:pk>/unignore/",
        views.UnmatchedFileIgnoreView.as_view(),
        {"action": "unignore"},
        name="unmatched_unignore",
    ),
    path(
        "files/unmatched/<int:pk>/delete-record/",
        views.UnmatchedFileRecordDeleteView.as_view(),
        name="unmatched_record_delete",
    ),
    path(
        "files/unmatched/<int:pk>/delete-disk/",
        views.UnmatchedFileDiskDeleteView.as_view(),
        name="unmatched_disk_delete",
    ),
    path(
        "files/<int:pk>/delete-disk/",
        views.GameFileDiskDeleteView.as_view(),
        name="file_disk_delete",
    ),
    path("files/<int:pk>/delete/", views.GameFileDeleteView.as_view(), name="file_delete"),
    path("scans/", views.LibraryScanListView.as_view(), name="scans"),
]
