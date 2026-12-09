from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views import View

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.downloadclients.forms import DownloadClientForm, DownloadItemForm
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import QBittorrentError, test_connection
from apps.downloadclients.sync import sync_all


class DownloadClientListView(SearchListView):
    model = DownloadClient
    nav = "downloads"
    page_title = "Download clients"
    page_subtitle = "qBittorrent used by Preservarr"
    search_fields = ["name", "host", "implementation"]
    add_url_name = "downloads:client_add"
    add_label = "Add client"
    edit_url_name = "downloads:client_edit"
    delete_url_name = "downloads:client_delete"
    empty_message = "No download clients configured yet."
    columns = [
        {"label": "Client", "field": "name", "subfield": "base_url"},
        {"label": "Protocol", "field": "protocol", "kind": "badge"},
        {"label": "Implementation", "field": "implementation"},
        {"label": "Queue", "field": "item_count", "kind": "number"},
        {"label": "Priority", "field": "priority", "kind": "number"},
        {"label": "Enabled", "field": "enabled", "kind": "bool"},
    ]

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(item_count=Count("items"))
            .order_by("priority", "name")
        )


class DownloadClientTestMixin:
    def form_valid(self, form):
        response = super().form_valid(form)
        if "_test_connection" in self.request.POST:
            try:
                version = test_connection(self.object)
            except QBittorrentError as exc:
                messages.error(
                    self.request, f"Could not connect to qBittorrent: {exc}"
                )
            else:
                messages.success(
                    self.request,
                    f"Connected to qBittorrent {version}.",
                )
            return redirect("downloads:client_edit", pk=self.object.pk)
        return response


class DownloadClientCreateView(DownloadClientTestMixin, PreservarrCreateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = "Add download client"
    page_subtitle = "Connect qBittorrent"
    template_name = "downloadclients/form.html"
    cancel_url_name = "downloads:clients"
    success_url = reverse_lazy("downloads:clients")


class DownloadClientUpdateView(DownloadClientTestMixin, PreservarrUpdateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = "Edit download client"
    template_name = "downloadclients/form.html"
    cancel_url_name = "downloads:clients"
    success_url = reverse_lazy("downloads:clients")


class DownloadClientDeleteView(PreservarrDeleteView):
    model = DownloadClient
    nav = "downloads"
    page_title = "Delete download client"
    success_url = reverse_lazy("downloads:clients")
    success_message = "Download client deleted."


class DownloadQueueListView(SearchListView):
    model = DownloadItem
    nav = "downloads"
    template_name = "downloads/queue.html"
    page_title = "Queue"
    page_subtitle = "Active and recent downloads"
    search_fields = ["title", "game__title", "client__name"]
    select_related = ["client", "game"]
    add_url_name = "downloads:queue_add"
    add_label = "Add item"
    delete_url_name = "downloads:queue_delete"
    empty_message = "The download queue is empty."
    columns = [
        {"label": "Release", "field": "title", "subfield": "game.title"},
        {"label": "Client", "field": "client.name"},
        {"label": "Status", "field": "status", "kind": "badge"},
        {"label": "Progress", "field": "progress", "kind": "progress"},
        {"label": "Size", "field": "size_bytes", "kind": "bytes"},
        {"label": "Imported", "field": "imported_at", "kind": "datetime"},
        {"label": "Error", "field": "error"},
    ]


class DownloadQueueSyncView(View):
    http_method_names = ["post"]

    def post(self, request):
        result = sync_all()
        if result.get("errors"):
            messages.warning(
                request,
                "Queue refreshed with errors: "
                + "; ".join(result["errors"]),
            )
        else:
            messages.success(
                request,
                f"Queue refreshed: {result['updated']} updated, "
                f"{result['imported']} imported, {result['failed']} failed.",
            )
        return redirect("downloads:queue")


class DownloadItemCreateView(PreservarrCreateView):
    model = DownloadItem
    form_class = DownloadItemForm
    nav = "downloads"
    page_title = "Add queue item"
    page_subtitle = "Track a download manually"
    cancel_url_name = "downloads:queue"


class DownloadItemDeleteView(PreservarrDeleteView):
    model = DownloadItem
    nav = "downloads"
    page_title = "Remove queue item"
    success_url = reverse_lazy("downloads:queue")
    success_message = "Queue item removed."
