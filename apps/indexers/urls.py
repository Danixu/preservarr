from django.urls import path

from apps.indexers import views

app_name = "indexers"

urlpatterns = [
    path("", views.IndexerListView.as_view(), name="list"),
    path(
        "prowlarr/",
        views.ProwlarrImportView.as_view(),
        name="prowlarr_import",
    ),
    path(
        "importer/",
        views.FolderImportView.as_view(),
        name="folder_import",
    ),
    path(
        "importer/<int:pk>/status/",
        views.FolderImportStatusView.as_view(),
        name="folder_import_status",
    ),
    path(
        "importer/<int:pk>/events/",
        views.folder_import_events,
        name="folder_import_events",
    ),
    path("add/", views.IndexerCreateView.as_view(), name="add"),
    path("<int:pk>/edit/", views.IndexerUpdateView.as_view(), name="edit"),
    path("<int:pk>/delete/", views.IndexerDeleteView.as_view(), name="delete"),
]
