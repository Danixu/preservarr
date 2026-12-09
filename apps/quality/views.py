from django.urls import reverse_lazy

from apps.core.mixins import (
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.quality.forms import QualityProfileForm
from apps.quality.models import QualityProfile


class QualityProfileListView(SearchListView):
    model = QualityProfile
    nav = "quality"
    page_title = "Quality profiles"
    page_subtitle = "Region, dump format and revision preferences"
    search_fields = ["name", "description"]
    add_url_name = "quality:add"
    add_label = "Add profile"
    edit_url_name = "quality:edit"
    delete_url_name = "quality:delete"
    empty_message = "No quality profiles configured yet."
    columns = [
        {"label": "Profile", "field": "name", "subfield": "description"},
        {"label": "Preferred regions", "field": "preferred_regions"},
        {"label": "Formats", "field": "preferred_formats"},
        {"label": "Cutoff", "field": "cutoff"},
        {"label": "Upgrades", "field": "upgrade_allowed", "kind": "bool"},
        {"label": "Default", "field": "is_default", "kind": "bool"},
    ]


class QualityProfileCreateView(PreservarrCreateView):
    model = QualityProfile
    form_class = QualityProfileForm
    nav = "quality"
    page_title = "Add quality profile"
    page_subtitle = "Define how releases are scored"
    cancel_url_name = "quality:list"
    success_url = reverse_lazy("quality:list")


class QualityProfileUpdateView(PreservarrUpdateView):
    model = QualityProfile
    form_class = QualityProfileForm
    nav = "quality"
    page_title = "Edit quality profile"
    cancel_url_name = "quality:list"
    success_url = reverse_lazy("quality:list")


class QualityProfileDeleteView(PreservarrDeleteView):
    model = QualityProfile
    nav = "quality"
    page_title = "Delete quality profile"
    success_url = reverse_lazy("quality:list")
    success_message = "Quality profile deleted."
