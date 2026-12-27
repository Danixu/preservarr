from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View

from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.models import BackgroundJob, ImportItem
from apps.core.sse import cached_snapshot, snapshot_stream, sse_response
from apps.core.tasks import resume_background_workers, start_folder_import
from apps.indexers.browser import BrowseError, allowed_roots, browse
from apps.indexers.forms import (
    FolderImportForm,
    IndexerForm,
    ProwlarrImportForm,
)
from apps.indexers.models import Indexer
from apps.indexers.prowlarr import ProwlarrError, import_indexers


class IndexerListView(SearchListView):
    model = Indexer
    nav = "indexers"
    template_name = "indexers/list.html"
    page_title = gettext_lazy("Indexers")
    page_subtitle = gettext_lazy("Sources searched when a game is monitored")
    search_fields = ["name", "base_url"]
    add_url_name = "indexers:add"
    add_label = gettext_lazy("Add indexer")
    edit_url_name = "indexers:edit"
    delete_url_name = "indexers:delete"
    empty_message = gettext_lazy("No indexers configured yet.")
    columns = [
        {"label": gettext_lazy("Indexer"), "field": "name", "subfield": "base_url"},
        {"label": gettext_lazy("Protocol"), "field": "protocol", "kind": "badge"},
        {"label": gettext_lazy("Implementation"), "field": "implementation"},
        {"label": gettext_lazy("Priority"), "field": "priority", "kind": "number"},
        {"label": gettext_lazy("Enabled"), "field": "enabled", "kind": "bool"},
    ]


class ProwlarrImportView(PageMixin, View):
    template_name = "indexers/prowlarr_import.html"
    nav = "indexers"
    page_title = gettext_lazy("Import from Prowlarr")
    page_subtitle = gettext_lazy("Create Preservarr indexers from your Prowlarr instance")

    def get(self, request):
        return render(
            request, self.template_name, {"form": ProwlarrImportForm()}
        )

    def post(self, request):
        form = ProwlarrImportForm(request.POST)
        if form.is_valid():
            try:
                result = import_indexers(
                    form.cleaned_data["base_url"],
                    form.cleaned_data["api_key"],
                )
            except ProwlarrError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _(
                        "Imported %(created)s new and updated "
                        "%(updated)s Prowlarr indexers."
                    )
                    % {
                        "created": result["created"],
                        "updated": result["updated"],
                    },
                )
                return redirect("indexers:list")
        return render(request, self.template_name, {"form": form})


class FolderImportView(PageMixin, View):
    template_name = "indexers/folder_import.html"
    nav = "importer"
    page_title = gettext_lazy("Importer")
    page_subtitle = gettext_lazy("Import a mixed folder into its matching platforms")

    def _jobs(self, request):
        jobs = BackgroundJob.objects.filter(kind=BackgroundJob.Kind.IMPORT)
        if not request.user.is_staff:
            jobs = jobs.filter(user=request.user)
        return jobs.order_by("-created_at")

    def _job(self, request):
        jobs = self._jobs(request)
        job_id = request.GET.get("job")
        if str(job_id or "").isdigit():
            # An explicit job link always shows that run, even when finished.
            return jobs.filter(pk=int(job_id)).first()
        # Otherwise only show live progress; completed runs stay in history
        # until the user opens them with "View".
        return jobs.filter(
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ]
        ).first()

    def get(self, request):
        job = self._job(request)
        item_page = _page_number(request.GET.get("item_page"))
        query, status_filter, platform_filter = _import_filters(
            request.GET
        )
        items = []
        item_pages = 1
        item_count = 0
        platforms = []
        if job is not None:
            items, item_page, item_pages, item_count = _import_items(
                job,
                item_page,
                query,
                status_filter,
                platform_filter,
            )
            platforms = _import_platforms(job)
        return render(
            request,
            self.template_name,
            {
                "form": FolderImportForm(),
                "import_job": job,
                "import_jobs": list(self._jobs(request)[:20]),
                "import_items": items,
                "item_page": item_page,
                "item_pages": item_pages,
                "item_count": item_count,
                "import_q": query,
                "import_status": status_filter,
                "import_platform": platform_filter,
                "import_status_choices": IMPORT_STATUS_CHOICES,
                "import_platforms": platforms,
                "import_counts": _import_counts(job)
                if job is not None
                else {},
            },
        )

    def post(self, request):
        # Revive the queue and requeue interrupted jobs first: after a restart
        # or a long suspend an old "running" import used to block this view
        # forever because no worker thread was alive to recover it.
        resume_background_workers()
        active = BackgroundJob.objects.filter(
            kind=BackgroundJob.Kind.IMPORT,
            user=request.user,
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ],
        ).first()
        if active is not None:
            messages.info(request, _("An import is already running."))
            return redirect(
                f"{reverse('importer:index')}?job={active.pk}"
            )

        form = FolderImportForm(request.POST)
        if form.is_valid():
            dry_run = request.POST.get("action") == "preview"
            options = {
                "mode": form.cleaned_data.get("mode") or "copy",
            }
            if dry_run:
                options["dry_run"] = True
            job = start_folder_import(
                form.cleaned_data["path"],
                request.user,
                **options,
            )
            messages.success(
                request,
                _(
                    "Import preview queued. You will be notified when it "
                    "finishes."
                )
                if dry_run
                else _(
                    "Import queued. You will be notified when it finishes."
                ),
            )
            return redirect(
                f"{reverse('importer:index')}?job={job.pk}"
            )
        return render(
            request,
            self.template_name,
            {"form": form, "import_job": None},
        )


IMPORT_ITEMS_PER_PAGE = 100
IMPORT_STATUS_CHOICES = [
    ("imported", gettext_lazy("Imported")),
    ("skipped", gettext_lazy("Skipped")),
    ("failed", gettext_lazy("Failed")),
    ("moved", gettext_lazy("Moved")),
    ("renamed", gettext_lazy("Renamed")),
]
IMPORT_STATUS_VALUES = {value for value, _label in IMPORT_STATUS_CHOICES}
IMPORT_COUNT_KEYS = (
    "ready",
    "imported",
    "skipped",
    "duplicates",
    "unmatched",
    "failed",
    "auto_completed",
)


def _import_counts(job: BackgroundJob) -> dict[str, int]:
    data = job.data if isinstance(job.data, dict) else {}
    return {
        key: int(data.get(key) or 0) for key in IMPORT_COUNT_KEYS
    }


def _page_number(value) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1


def _import_filters(params) -> tuple[str, str, str]:
    query = (params.get("q") or "").strip()[:200]
    status = (params.get("status") or "").strip()
    if status not in IMPORT_STATUS_VALUES:
        status = ""
    platform = (params.get("platform") or "").strip()[:200]
    return query, status, platform


def _import_platforms(job: BackgroundJob) -> list[str]:
    values = (
        ImportItem.objects.filter(job=job)
        .exclude(platform="")
        .values_list("platform", flat=True)
        .distinct()
    )
    return sorted(
        {
            str(value or "").strip()
            for value in values
            if str(value or "").strip()
        },
        key=str.casefold,
    )


def _import_items(
    job: BackgroundJob,
    page: int = 1,
    query: str = "",
    status: str = "",
    platform: str = "",
):
    queryset = ImportItem.objects.filter(job=job)
    if status:
        queryset = queryset.filter(status=status)
    if platform:
        queryset = queryset.filter(platform__iexact=platform)
    if query:
        queryset = queryset.filter(
            Q(file_name__icontains=query)
            | Q(path__icontains=query)
            | Q(destination__icontains=query)
            | Q(game__icontains=query)
            | Q(platform__icontains=query)
            | Q(message__icontains=query)
        )
    count = queryset.count()
    pages = max(
        1,
        (count + IMPORT_ITEMS_PER_PAGE - 1) // IMPORT_ITEMS_PER_PAGE,
    )
    page = min(max(1, page), pages)
    start = (page - 1) * IMPORT_ITEMS_PER_PAGE
    rows = queryset.order_by("pk")[start : start + IMPORT_ITEMS_PER_PAGE].values(
        "file_name",
        "path",
        "destination",
        "game",
        "platform",
        "status",
        "message",
        "processed",
    )
    items = [
        {
            "file": row["file_name"],
            "path": row["path"],
            "destination": row["destination"],
            "game": row["game"],
            "platform": row["platform"],
            "status": row["status"],
            "message": row["message"],
            "processed": row["processed"],
        }
        for row in rows
    ]
    return items, page, pages, count


def _import_job_payload(
    job: BackgroundJob,
    page: int = 1,
    query: str = "",
    status: str = "",
    platform: str = "",
) -> dict:
    items, page, pages, count = _import_items(
        job, page, query, status, platform
    )
    return {
        "id": job.pk,
        "status": job.status,
        "status_label": job.get_status_display(),
        "message": job.message,
        "current": job.progress_current,
        "total": job.progress_total,
        "percent": job.percent,
        "counts": _import_counts(job),
        "items": items,
        "item_page": page,
        "item_pages": pages,
        "item_count": count,
        "finished": job.status
        in {
            BackgroundJob.Status.SUCCESS,
            BackgroundJob.Status.ERROR,
            BackgroundJob.Status.CANCELLED,
        },
    }


class FolderImportStatusView(View):
    http_method_names = ["get"]

    def get(self, request, pk):
        job = get_object_or_404(
            BackgroundJob, pk=pk, kind=BackgroundJob.Kind.IMPORT
        )
        query, status_filter, platform_filter = _import_filters(
            request.GET
        )
        return JsonResponse(
            _import_job_payload(
                job,
                _page_number(request.GET.get("item_page")),
                query,
                status_filter,
                platform_filter,
            )
        )


@login_required
def folder_browse(request):
    """List subfolders for the import path picker."""
    try:
        payload = browse(request.GET.get("path"))
    except BrowseError as exc:
        return JsonResponse(
            {"error": str(exc), "roots": allowed_roots()}, status=400
        )
    return JsonResponse(payload)


@login_required
def folder_import_events(request, pk):
    job = get_object_or_404(
        BackgroundJob, pk=pk, kind=BackgroundJob.Kind.IMPORT
    )

    page = _page_number(request.GET.get("item_page"))
    query, status_filter, platform_filter = _import_filters(request.GET)
    key = (
        "import",
        job.pk,
        page,
        query,
        status_filter,
        platform_filter,
    )

    def snapshot():
        def build():
            job.refresh_from_db()
            return _import_job_payload(
                job, page, query, status_filter, platform_filter
            )

        return cached_snapshot(key, build, timeout=1.5)

    return sse_response(snapshot_stream(snapshot, interval=2.0))


class IndexerCreateView(PreservarrCreateView):
    model = Indexer
    form_class = IndexerForm
    nav = "indexers"
    page_title = gettext_lazy("Add indexer")
    page_subtitle = gettext_lazy("Register a ROM source")
    cancel_url_name = "indexers:list"
    success_url = reverse_lazy("indexers:list")


class IndexerUpdateView(PreservarrUpdateView):
    model = Indexer
    form_class = IndexerForm
    nav = "indexers"
    page_title = gettext_lazy("Edit indexer")
    cancel_url_name = "indexers:list"
    success_url = reverse_lazy("indexers:list")


class IndexerDeleteView(PreservarrDeleteView):
    model = Indexer
    nav = "indexers"
    page_title = gettext_lazy("Delete indexer")
    success_url = reverse_lazy("indexers:list")
    success_message = gettext_lazy("Indexer deleted.")
