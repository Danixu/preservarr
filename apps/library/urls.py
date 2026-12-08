from django.urls import path

from apps.library import views

app_name = "library"

urlpatterns = [
    path("", views.RootFolderListView.as_view(), name="list"),
    path("add/", views.RootFolderCreateView.as_view(), name="root_add"),
    path("<int:pk>/edit/", views.RootFolderUpdateView.as_view(), name="root_edit"),
    path("<int:pk>/delete/", views.RootFolderDeleteView.as_view(), name="root_delete"),
    path("files/", views.GameFileListView.as_view(), name="files"),
    path("files/<int:pk>/delete/", views.GameFileDeleteView.as_view(), name="file_delete"),
    path("scans/", views.LibraryScanListView.as_view(), name="scans"),
]
