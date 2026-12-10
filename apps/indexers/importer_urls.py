from django.urls import path

from apps.indexers import views

app_name = "importer"

urlpatterns = [
    path("", views.FolderImportView.as_view(), name="index"),
    path("browse/", views.folder_browse, name="browse"),
    path(
        "<int:pk>/status/",
        views.FolderImportStatusView.as_view(),
        name="status",
    ),
    path(
        "<int:pk>/events/",
        views.folder_import_events,
        name="events",
    ),
]
