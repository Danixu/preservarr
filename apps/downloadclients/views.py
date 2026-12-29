import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views import View

from apps.core.db import close_old_connections
from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.sse import cached_snapshot, snapshot_stream, sse_response
from apps.downloadclients.factory import client_for, test_connection
from apps.downloadclients.forms import DownloadClientForm, DownloadItemForm
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    QBittorrentClient as QBittorrentClient,
)
from apps.downloadclients.qbittorrent import (
    QBittorrentError,
)
from apps.downloadclients.sync import reconcile_game_statuses, sync_all


class DownloadClientListView(SearchListView):
    model = DownloadClient
    nav = "downloads"
    page_title = gettext_lazy("Download clients")
    page_subtitle = gettext_lazy("Download clients used by Preservarr")
    search_fields = ["name", "host", "implementation"]
    add_url_name = "downloads:client_add"
    add_label = gettext_lazy("Add client")
    edit_url_name = "downloads:client_edit"
    delete_url_name = "downloads:client_delete"
    empty_message = gettext_lazy("No download clients configured yet.")
    columns = [
        {"label": gettext_lazy("Client"), "field": "name", "subfield": "base_url"},
        {"label": gettext_lazy("Protocol"), "field": "protocol", "kind": "badge"},
        {"label": gettext_lazy("Implementation"), "field": "implementation"},
        {"label": gettext_lazy("Queue"), "field": "item_count", "kind": "number"},
        {"label": gettext_lazy("Priority"), "field": "priority", "kind": "number"},
        {"label": gettext_lazy("Enabled"), "field": "enabled", "kind": "bool"},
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
                    self.request,
                    _("Could not connect to %(client)s: %(error)s")
                    % {
                        "client": self.object.get_implementation_display(),
                        "error": exc,
                    },
                )
            else:
                messages.success(
                    self.request,
                    _("Connected to %(client)s %(version)s.")
                    % {
                        "client": self.object.get_implementation_display(),
                        "version": version,
                    },
                )
            return redirect("downloads:client_edit", pk=self.object.pk)
        return response


class DownloadClientCreateView(DownloadClientTestMixin, PreservarrCreateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = gettext_lazy("Add download client")
    page_subtitle = gettext_lazy("Connect a torrent client")
    template_name = "downloadclients/form.html"
    cancel_url_name = "downloads:clients"
    success_url = reverse_lazy("downloads:clients")


class DownloadClientUpdateView(DownloadClientTestMixin, PreservarrUpdateView):
    model = DownloadClient
    form_class = DownloadClientForm
    nav = "downloads"
    page_title = gettext_lazy("Edit download client")
    template_name = "downloadclients/form.html"
    cancel_url_name = "downloads:clients"
    success_url = reverse_lazy("downloads:clients")


class DownloadClientDeleteView(PreservarrDeleteView):
    model = DownloadClient
    nav = "downloads"
    page_title = gettext_lazy("Delete download client")
    success_url = reverse_lazy("downloads:clients")
    success_message = gettext_lazy("Download client deleted.")


def queue_redirect(request, default="downloads:queue"):
    """Return to the queue with its current search, filter and page."""
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(target)
    return redirect(default)


def queue_queryset(request):
    queryset = DownloadItem.objects.select_related("client", "game")
    query = request.GET.get("q", "").strip()
    if query:
        queryset = queryset.filter(
            Q(title__icontains=query)
            | Q(game__title__icontains=query)
            | Q(client__name__icontains=query)
        )
    status = request.GET.get("status", "").strip()
    if status in DownloadItem.Status.values:
        queryset = queryset.filter(status=status)
    else:
        queryset = queryset.exclude(
            status__in=[
                DownloadItem.Status.COMPLETED,
                DownloadItem.Status.SKIPPED,
            ]
        )
    status_order = Case(
        When(status=DownloadItem.Status.IMPORTING, then=Value(0)),
        When(status=DownloadItem.Status.WAITING_IMPORT, then=Value(1)),
        When(status=DownloadItem.Status.DOWNLOADING, then=Value(2)),
        When(status=DownloadItem.Status.QUEUED, then=Value(3)),
        When(status=DownloadItem.Status.FAILED, then=Value(4)),
        default=Value(5),
        output_field=IntegerField(),
    )
    progress_order = Case(
        When(status=DownloadItem.Status.FAILED, then=Value(0)),
        default=F("progress"),
        output_field=IntegerField(),
    )
    return queryset.annotate(
        _queue_status_order=status_order,
        _queue_progress_order=progress_order,
    ).order_by(
        "_queue_status_order",
        "-_queue_progress_order",
        "-updated_at",
        "-pk",
    )


def queue_snapshot(request) -> dict:
    close_old_connections()
    queryset = queue_queryset(request)
    paginator = Paginator(queryset, 50)
    page_obj = paginator.get_page(request.GET.get("page") or 1)
    items = list(page_obj.object_list)

    def retry_label(item):
        if (
            item.status == DownloadItem.Status.FAILED
            and item.next_retry_at
        ):
            return _("Retry %(count)s scheduled for %(when)s") % {
                "count": item.retry_count,
                "when": f"{item.next_retry_at:%Y-%m-%d %H:%M}",
            }
        return ""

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
                "retry_label": retry_label(item),
                "retry_url": (
                    reverse("downloads:queue_retry", args=[item.pk])
                    if item.status == DownloadItem.Status.FAILED
                    else ""
                ),
                "delete_url": reverse(
                    "downloads:queue_delete", args=[item.pk]
                ),
            }
            for item in items
        ],
    }


@login_required
def download_queue_events(request):
    key = ("queue", request.get_full_path())

    def snapshot():
        return cached_snapshot(
            key,
            lambda: queue_snapshot(request),
            timeout=2.0,
        )

    return sse_response(snapshot_stream(snapshot, interval=2.0))


class DownloadQueueListView(SearchListView):
    model = DownloadItem
    nav = "downloads"
    template_name = "downloads/queue.html"
    page_title = gettext_lazy("Queue")
    page_subtitle = gettext_lazy("Active downloads and imports")
    search_fields = ["title", "game__title", "client__name"]
    select_related = ["client", "game"]
    delete_url_name = "downloads:queue_delete"
    empty_message = gettext_lazy("The download queue is empty.")
    columns = [
        {"label": gettext_lazy("Release"), "field": "title", "subfield": "game.title"},
        {"label": gettext_lazy("Client"), "field": "client.name"},
        {"label": gettext_lazy("Status"), "field": "status", "kind": "badge"},
        {"label": gettext_lazy("Progress"), "field": "progress", "kind": "progress"},
        {"label": gettext_lazy("Size"), "field": "size_bytes", "kind": "bytes"},
        {"label": gettext_lazy("Imported"), "field": "imported_at", "kind": "datetime"},
        {"label": gettext_lazy("Error"), "field": "error"},
    ]

    def get_queryset(self):
        return queue_queryset(self.request)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["failed_count"] = DownloadItem.objects.filter(
            status=DownloadItem.Status.FAILED
        ).count()
        context["status_filter"] = self.request.GET.get("status", "").strip()
        context["status_choices"] = DownloadItem.Status.choices
        return context


class DownloadItemRetryView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        from apps.games.models import Game

        item = get_object_or_404(DownloadItem, pk=pk)
        if item.status != DownloadItem.Status.FAILED:
            messages.info(request, _("Only failed downloads can be retried."))
            return queue_redirect(request)

        DownloadItem.objects.filter(pk=item.pk).update(
            status=DownloadItem.Status.QUEUED,
            error="",
            progress=0,
            imported_at=None,
            retry_count=0,
            next_retry_at=None,
            updated_at=timezone.now(),
        )
        if item.game_id:
            Game.objects.filter(pk=item.game_id).update(
                status=Game.Status.DOWNLOADING
            )
        from apps.downloadclients.wakeup import wake_download_sync

        wake_download_sync()
        messages.success(
            request, _("Retrying %(title)s.") % {"title": item.title}
        )
        return queue_redirect(request)


class DownloadQueueRetryAllView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.games.models import Game

        failed = DownloadItem.objects.filter(
            status=DownloadItem.Status.FAILED
        )
        count = failed.count()
        if not count:
            messages.info(
                request, _("There are no failed downloads to retry.")
            )
            return queue_redirect(request)

        game_ids = list(
            failed.exclude(game_id=None).values_list("game_id", flat=True)
        )
        failed.update(
            status=DownloadItem.Status.QUEUED,
            error="",
            progress=0,
            imported_at=None,
            retry_count=0,
            next_retry_at=None,
            updated_at=timezone.now(),
        )
        if game_ids:
            Game.objects.filter(pk__in=game_ids).update(
                status=Game.Status.DOWNLOADING
            )
        from apps.downloadclients.wakeup import wake_download_sync

        wake_download_sync()
        messages.success(
            request,
            ngettext(
                "Retrying %(count)s failed download.",
                "Retrying %(count)s failed downloads.",
                count,
            ) % {"count": count},
        )
        return queue_redirect(request)


class DownloadQueueBulkDeleteView(View):
    http_method_names = ["post"]

    def post(self, request):
        ids = []
        for value in request.POST.getlist("ids"):
            if str(value).isdigit():
                ids.append(int(value))
        items = list(
            DownloadItem.objects.select_related("client").filter(pk__in=ids)
        )
        if not items:
            messages.info(request, _("Select at least one queue item."))
            return queue_redirect(request)

        game_ids = {item.game_id for item in items if item.game_id}
        deleted_hashes = set()
        torrent_errors = 0
        for item in items:
            torrent_hash = (item.external_id or "").lower()
            if not item.client_id or not re.fullmatch(
                r"[a-f0-9]{40}", torrent_hash
            ):
                continue
            key = (item.client_id, torrent_hash)
            if key in deleted_hashes:
                continue
            deleted_hashes.add(key)
            try:
                client_for(item.client).delete_torrent(
                    torrent_hash, delete_files=True
                )
            except QBittorrentError:
                torrent_errors += 1

        count = len(items)
        DownloadItem.objects.filter(pk__in=[item.pk for item in items]).delete()
        if game_ids:
            reconcile_game_statuses(game_ids)
        messages.success(
            request,
            ngettext(
                "Deleted %(count)s queue item.",
                "Deleted %(count)s queue items.",
                count,
            ) % {"count": count},
        )
        if torrent_errors:
            messages.warning(
                request,
                ngettext(
                    "%(count)s torrent could not be deleted from the download client.",
                    "%(count)s torrents could not be deleted from the download client.",
                    torrent_errors,
                ) % {"count": torrent_errors},
            )
        return queue_redirect(request)


class DownloadQueueSyncView(View):
    http_method_names = ["post"]

    def post(self, request):
        # A manual refresh bypasses the cache so the user can reconcile the
        # queue immediately; the periodic sync keeps using the cached listing.
        result = sync_all(force=True)
        if result.get("errors"):
            messages.warning(
                request,
                _("Queue refreshed with errors: %(errors)s")
                % {"errors": "; ".join(result["errors"])},
            )
        else:
            messages.success(
                request,
                _(
                    "Queue refreshed: %(updated)s updated, "
                    "%(imported)s imported, %(failed)s failed."
                )
                % {
                    "updated": result["updated"],
                    "imported": result["imported"],
                    "failed": result["failed"],
                },
            )
        return queue_redirect(request)


class DownloadItemCreateView(PreservarrCreateView):
    model = DownloadItem
    form_class = DownloadItemForm
    nav = "downloads"
    page_title = gettext_lazy("Add queue item")
    page_subtitle = gettext_lazy("Track a download manually")
    cancel_url_name = "downloads:queue"


class DownloadItemDeleteView(PreservarrDeleteView):
    model = DownloadItem
    nav = "downloads"
    page_title = gettext_lazy("Remove queue item")
    success_url = reverse_lazy("downloads:queue")
    success_message = gettext_lazy("Queue item removed.")

    def form_valid(self, form):
        item = self.object
        game_id = item.game_id
        torrent_hash = (item.external_id or "").lower()
        if item.client_id and re.fullmatch(r"[a-f0-9]{40}", torrent_hash):
            try:
                client_for(item.client).delete_torrent(
                    torrent_hash, delete_files=True
                )
            except QBittorrentError as exc:
                messages.warning(
                    self.request,
                    _(
                        "Removed from the queue, but the download client could not "
                        "delete the torrent: %(error)s"
                    )
                    % {"error": exc},
                )
        response = super().form_valid(form)
        if game_id:
            reconcile_game_statuses([game_id])
        if self.request.POST.get("next"):
            return queue_redirect(self.request)
        return response
