from django.urls import path

from apps.games import views

app_name = "games"

urlpatterns = [
    path("", views.GameListView.as_view(), name="list"),
    path("add/", views.GameCreateView.as_view(), name="add"),
    path("<int:pk>/", views.GameDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", views.GameUpdateView.as_view(), name="edit"),
    path("<int:pk>/delete/", views.GameDeleteView.as_view(), name="delete"),
]
