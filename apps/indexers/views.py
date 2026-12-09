from django.contrib import messages
from django.contrib.auth.decorators import login_required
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
from apps.core.models import BackgroundJob
from apps.core.sse import snapshot_stream, sse_response
from apps.core.tasks import start_folder_import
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
            return jobs.filter(pk=int(job_id)).first()
        return jobs.first()

    def get(self, request):
        job = self._job(request)
        item_page = _page_number(request.GET.get("item_page"))
        items = []
        item_pages = 1
        item_count = 0
        if job is not None:
            items, item_page, item_pages, item_count = _import_items(
                job, item_page
            )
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
            },
        )

    def post(self, request):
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
            job = start_folder_import(
                form.cleaned_data["path"], request.user
            )
            messages.success(
                request,
                _(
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


def _page_number(value) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1


def _import_items(job: BackgroundJob, page: int = 1):
    data = job.data or {}
    items = [
        item
        for item in data.get("items", [])
        if not (
            item.get("status") == "unmatched"
            and item.get("message") == "No DAT match"
        )
    ]
    pages = max(1, (len(items) + IMPORT_ITEMS_PER_PAGE - 1) // IMPORT_ITEMS_PER_PAGE)
    page = min(max(1, page), pages)
    start = (page - 1) * IMPORT_ITEMS_PER_PAGE
    return (
        items[start : start + IMPORT_ITEMS_PER_PAGE],
        page,
        pages,
        len(items),
    )


def _import_job_payload(job: BackgroundJob, page: int = 1) -> dict:
    items, page, pages, count = _import_items(job, page)
    return {
        "id": job.pk,
        "status": job.status,
        "status_label": job.get_status_display(),
        "message": job.message,
        "current": job.progress_current,
        "total": job.progress_total,
        "percent": job.percent,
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
        return JsonResponse(
            _import_job_payload(
                job, _page_number(request.GET.get("item_page"))
            )
        )


@login_required
def folder_import_events(request, pk):
    job = get_object_or_404(
        BackgroundJob, pk=pk, kind=BackgroundJob.Kind.IMPORT
    )

    page = _page_number(request.GET.get("item_page"))

    def snapshot():
        job.refresh_from_db()
        return _import_job_payload(job, page)

    return sse_response(snapshot_stream(snapshot, interval=1.0))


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
