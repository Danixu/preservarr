from django.urls import path

from apps.platforms import views

app_name = "platforms"

urlpatterns = [
    path("", views.PlatformListView.as_view(), name="list"),
    path("catalog/", views.PlatformCatalogView.as_view(), name="catalog"),
    path(
        "dat-coverage/",
        views.PlatformDatCoverageView.as_view(),
        name="dat_coverage",
    ),
    path(
        "sync-dats/",
        views.PlatformDatSyncView.as_view(),
        name="sync_dats",
    ),
    path(
        "sync-romm/",
        views.PlatformRommSyncView.as_view(),
        name="sync_romm",
    ),
    path(
        "reset-catalogue/",
        views.PlatformCatalogueResetView.as_view(),
        name="reset_catalogue",
    ),
    path("<int:pk>/", views.PlatformDetailView.as_view(), name="detail"),
    path(
        "<int:pk>/import-dat/",
        views.PlatformImportDatView.as_view(),
        name="import_dat",
    ),
    path(
        "<int:pk>/import-dat-url/",
        views.PlatformImportDatUrlView.as_view(),
        name="import_dat_url",
    ),
    path(
        "<int:pk>/mame/versions/",
        views.PlatformMameVersionsView.as_view(),
        name="mame_versions",
    ),
    path(
        "<int:pk>/mame/layout/",
        views.PlatformMameLayoutView.as_view(),
        name="mame_layout",
    ),
    path(
        "<int:pk>/mame/preview/",
        views.PlatformMamePreviewView.as_view(),
        name="mame_preview",
    ),
    path(
        "<int:pk>/mame/preview/<int:job_id>/",
        views.PlatformMamePreviewJobView.as_view(),
        name="mame_preview_job",
    ),
    path(
        "<int:pk>/add/",
        views.PlatformAddView.as_view(),
        name="add_confirm",
    ),
    path(
        "<int:pk>/reset-catalogue/",
        views.PlatformCatalogueResetView.as_view(),
        name="reset_catalogue_platform",
    ),
    path("<int:pk>/edit/", views.PlatformUpdateView.as_view(), name="edit"),
    path(
        "<int:pk>/enable/",
        views.PlatformToggleView.as_view(),
        {"action": "enable"},
        name="enable",
    ),
    path(
        "<int:pk>/disable/",
        views.PlatformToggleView.as_view(),
        {"action": "disable"},
        name="disable",
    ),
]
