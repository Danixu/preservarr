import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import close_old_connections
from django.db.models import Count, Q
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.views import View

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.sse import snapshot_stream, sse_response
from apps.downloadclients.forms import DownloadClientForm, DownloadItemForm
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
    test_connection,
)
from apps.downloadclients.sync import reconcile_game_statuses, sync_all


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


def queue_queryset(request):
    queryset = DownloadItem.objects.select_related("client", "game").order_by(
        "-added_at"
    )
    query = request.GET.get("q", "").strip()
    if query:
        queryset = queryset.filter(
            Q(title__icontains=query)
            | Q(game__title__icontains=query)
            | Q(client__name__icontains=query)
        )
    return queryset


def queue_snapshot(request) -> dict:
    close_old_connections()
    queryset = queue_queryset(request)
    paginator = Paginator(queryset, 50)
    page_obj = paginator.get_page(request.GET.get("page") or 1)
    items = list(page_obj.object_list)
    return {
        "version": max(
            (item.updated_at for item in items), default=None
        ),
        "count": paginator.count,
        "page": page_obj.number,
        "pages": paginator.num_pages,
        "items": [
            {
                "id": item.pk,
                "title": item.title,
                "game": item.game.title if item.game else "",
                "client": item.client.name,
                "status": item.status,
                "status_label": item.get_status_display(),
                "progress": item.progress,
                "size_bytes": item.size_bytes,
                "imported_at": item.imported_at,
                "error": item.error,
                "delete_url": reverse(
                    "downloads:queue_delete", args=[item.pk]
                ),
            }
            for item in items
        ],
    }


@login_required
def download_queue_events(request):
    return sse_response(
        snapshot_stream(lambda: queue_snapshot(request), interval=1.0)
    )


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

    def form_valid(self, form):
        item = self.object
        game_id = item.game_id
        torrent_hash = (item.external_id or "").lower()
        if item.client_id and re.fullmatch(r"[a-f0-9]{40}", torrent_hash):
            try:
                QBittorrentClient(item.client).delete_torrent(
                    torrent_hash, delete_files=True
                )
            except QBittorrentError as exc:
                messages.warning(
                    self.request,
                    "Removed from the queue, but qBittorrent could not "
                    f"delete the torrent: {exc}",
                )
        response = super().form_valid(form)
        if game_id:
            reconcile_game_statuses([game_id])
        return response
