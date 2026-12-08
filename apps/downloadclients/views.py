from django.db.models import Count
from django.urls import reverse_lazy

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.downloadclients.forms import DownloadClientForm, DownloadItemForm
from apps.downloadclients.models import DownloadClient, DownloadItem


class DownloadClientListView(SearchListView):
    model = DownloadClient
    nav = "downloads"
    page_title = "Download clients"
    page_subtitle = "Torrent and Usenet clients used by Preservarr"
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


class DownloadClientCreateView(PreservarrCreateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = "Add download client"
    page_subtitle = "Connect a torrent or Usenet client"
    cancel_url_name = "downloads:clients"


class DownloadClientUpdateView(PreservarrUpdateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = "Edit download client"
    cancel_url_name = "downloads:clients"


class DownloadClientDeleteView(PreservarrDeleteView):
    model = DownloadClient
    nav = "downloads"
    page_title = "Delete download client"
    success_url = reverse_lazy("downloads:clients")
    success_message = "Download client deleted."


class DownloadQueueListView(SearchListView):
    model = DownloadItem
    nav = "downloads"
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
        {"label": "Added", "field": "added_at", "kind": "datetime"},
    ]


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
