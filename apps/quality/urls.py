from django.urls import path

from apps.quality import views

app_name = "quality"

urlpatterns = [
    path("", views.QualityProfileListView.as_view(), name="list"),
    path("add/", views.QualityProfileCreateView.as_view(), name="add"),
    path("<int:pk>/edit/", views.QualityProfileUpdateView.as_view(), name="edit"),
    path("<int:pk>/delete/", views.QualityProfileDeleteView.as_view(), name="delete"),
]
