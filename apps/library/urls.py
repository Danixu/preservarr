from django.urls import path

from apps.library import views

app_name = "library"

urlpatterns = [
    path("files/", views.GameFileListView.as_view(), name="files"),
    path("files/<int:pk>/delete/", views.GameFileDeleteView.as_view(), name="file_delete"),
    path("scans/", views.LibraryScanListView.as_view(), name="scans"),
]
