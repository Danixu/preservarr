from django.urls import reverse_lazy

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.indexers.forms import IndexerForm
from apps.indexers.models import Indexer


class IndexerListView(SearchListView):
    model = Indexer
    nav = "indexers"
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
