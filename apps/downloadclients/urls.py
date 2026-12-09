from django.urls import path

from apps.downloadclients import views

app_name = "downloads"

urlpatterns = [
    path("", views.DownloadClientListView.as_view(), name="clients"),
    path("add/", views.DownloadClientCreateView.as_view(), name="client_add"),
    path("<int:pk>/edit/", views.DownloadClientUpdateView.as_view(), name="client_edit"),
    path("<int:pk>/delete/", views.DownloadClientDeleteView.as_view(), name="client_delete"),
    path("queue/", views.DownloadQueueListView.as_view(), name="queue"),
    path(
        "queue/events/",
        views.download_queue_events,
        name="queue_events",
    ),
    path(
        "queue/sync/",
        views.DownloadQueueSyncView.as_view(),
        name="queue_sync",
    ),
    path(
        "queue/retry-all/",
        views.DownloadQueueRetryAllView.as_view(),
        name="queue_retry_all",
    ),
    path(
        "queue/bulk-delete/",
        views.DownloadQueueBulkDeleteView.as_view(),
        name="queue_bulk_delete",
    ),
    path(
        "queue/<int:pk>/retry/",
        views.DownloadItemRetryView.as_view(),
        name="queue_retry",
    ),
    path("queue/add/", views.DownloadItemCreateView.as_view(), name="queue_add"),
    path("queue/<int:pk>/delete/", views.DownloadItemDeleteView.as_view(), name="queue_delete"),
]
