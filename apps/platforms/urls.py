from django.urls import path

from apps.platforms import views

app_name = "platforms"

urlpatterns = [
    path("", views.PlatformListView.as_view(), name="list"),
    path("add/", views.PlatformCreateView.as_view(), name="add"),
    path("<int:pk>/", views.PlatformDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", views.PlatformUpdateView.as_view(), name="edit"),
    path("<int:pk>/delete/", views.PlatformDeleteView.as_view(), name="delete"),
]
