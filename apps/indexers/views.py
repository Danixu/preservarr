from django.utils.translation import gettext as _
from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.views import View

from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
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
    page_title = "Indexers"
    page_subtitle = "Sources searched when a game is monitored"
    search_fields = ["name", "base_url"]
    add_url_name = "indexers:add"
    add_label = "Add indexer"
    edit_url_name = "indexers:edit"
    delete_url_name = "indexers:delete"
    empty_message = "No indexers configured yet."
    columns = [
        {"label": "Indexer", "field": "name", "subfield": "base_url"},
        {"label": "Protocol", "field": "protocol", "kind": "badge"},
        {"label": "Implementation", "field": "implementation"},
        {"label": "Priority", "field": "priority", "kind": "number"},
        {"label": "Enabled", "field": "enabled", "kind": "bool"},
    ]


class ProwlarrImportView(PageMixin, View):
    template_name = "indexers/prowlarr_import.html"
    nav = "indexers"
    page_title = "Import from Prowlarr"
    page_subtitle = "Create Preservarr indexers from your Prowlarr instance"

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
    nav = "indexers"
    page_title = "Importer"
    page_subtitle = "Import a mixed folder into its matching platforms"

    def get(self, request):
        return render(
            request, self.template_name, {"form": FolderImportForm()}
        )

    def post(self, request):
        form = FolderImportForm(request.POST)
        if form.is_valid():
            start_folder_import(form.cleaned_data["path"], request.user)
            messages.success(
                request,
                _(
                    "Import queued. You will be notified when it finishes."
                ),
            )
            return redirect("indexers:list")
        return render(request, self.template_name, {"form": form})


class IndexerCreateView(PreservarrCreateView):
    model = Indexer
    form_class = IndexerForm
    nav = "indexers"
    page_title = "Add indexer"
    page_subtitle = "Register a ROM source"
    cancel_url_name = "indexers:list"
    success_url = reverse_lazy("indexers:list")


class IndexerUpdateView(PreservarrUpdateView):
    model = Indexer
    form_class = IndexerForm
    nav = "indexers"
    page_title = "Edit indexer"
    cancel_url_name = "indexers:list"
    success_url = reverse_lazy("indexers:list")


class IndexerDeleteView(PreservarrDeleteView):
    model = Indexer
    nav = "indexers"
    page_title = "Delete indexer"
    success_url = reverse_lazy("indexers:list")
    success_message = "Indexer deleted."
