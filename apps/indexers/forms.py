from pathlib import Path
from urllib.parse import urljoin

from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledModelForm
from apps.core.outbound import UnsafeURLError, validate_outbound_url
from apps.indexers.models import Indexer


class ProwlarrImportForm(forms.Form):
    base_url = forms.CharField(
        label="Prowlarr URL",
        widget=forms.TextInput(
            attrs={
                "class": "input",
                "placeholder": "http://prowlarr:9696",
            }
        ),
    )
    api_key = forms.CharField(
        label="Prowlarr API key",
        widget=forms.PasswordInput(
            render_value=True, attrs={"class": "input"}
        ),
    )

    def clean_base_url(self):
        value = self.cleaned_data["base_url"].strip().rstrip("/")
        try:
            return validate_outbound_url(value, max_length=500).rstrip("/")
        except UnsafeURLError as exc:
            raise forms.ValidationError(
                "Enter a full URL, for example http://prowlarr:9696."
            ) from exc


IMPORT_MODES = [
    ("copy", _("Copy")),
    ("move", _("Move")),
    ("hardlink", _("Hardlink")),
]


class FolderImportForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        default_path = Path(
            getattr(
                settings,
                "PRESERVARR_IMPORT_PATH",
                Path(settings.DATA_DIR) / "import",
            )
        )
        try:
            default_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not self.is_bound:
            self.fields["path"].initial = str(default_path)

    path = forms.CharField(
        label=_("Folder path"),
        max_length=1024,
        widget=forms.TextInput(
            attrs={
                "class": "input",
                "placeholder": "/downloads/incoming",
            }
        ),
        help_text=_(
            "Folder visible to Preservarr containing ROMs, archives or disc "
            "images from any managed platform."
        ),
    )

    def clean_path(self):
        value = self.cleaned_data["path"].strip()
        if not value:
            raise forms.ValidationError(_("Enter a folder path."))
        path = Path(value)
        if not path.is_dir():
            raise forms.ValidationError(_("That folder does not exist."))
        return str(path)

    mode = forms.ChoiceField(
        label=_("Import mode"),
        choices=IMPORT_MODES,
        required=False,
        initial="copy",
        widget=forms.Select(attrs={"class": "select"}),
        help_text=_(
            "Copy keeps the normal compression. Move moves the original file "
            "and Hardlink links it when the source and library are on the "
            "same filesystem. Move and Hardlink keep the original format; "
            "disc images always use the platform format."
        ),
    )


class IndexerForm(StyledModelForm):
    # Declared as CharField so internal service names such as ``gluetun`` are
    # accepted; clean_base_url applies the shared outbound URL validator.
    base_url = forms.CharField(
        label=_("Base URL"),
        max_length=500,
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["implementation"].help_text = (
            "Internet Archive downloads directly. MiNERVA, Torznab, RSS and "
            "the generic HTML scraper return torrents or direct links. "
            "Prowlarr indexers are imported from the Prowlarr button on the "
            "indexer list."
        )
        self.fields["base_url"].help_text = (
            "Provider root URL. Use https://archive.org/ for Internet Archive, "
            "https://minerva-archive.org/ for MiNERVA, or your Prowlarr URL. "
            "For an HTML scraper it resolves relative links."
        )
        self.fields["categories"].help_text = (
            "Optional Torznab/RSS category IDs."
        )

    def clean_base_url(self):
        value = (self.cleaned_data.get("base_url") or "").strip()
        if not value:
            return ""
        try:
            return validate_outbound_url(value, max_length=500)
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean_html_search_url(self):
        value = (self.cleaned_data.get("html_search_url") or "").strip()
        if not value:
            return ""
        base = self.cleaned_data.get("base_url") or ""
        candidate = urljoin(base, value.replace("{query}", "test"))
        try:
            validate_outbound_url(candidate, max_length=1024)
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc
        return value

    def clean(self):
        cleaned = super().clean()
        implementation = cleaned.get("implementation")
        if implementation == self._meta.model.Implementation.ARCHIVE_ORG:
            cleaned["protocol"] = self._meta.model.Protocol.DIRECT
        elif implementation == self._meta.model.Implementation.MINERVA:
            cleaned["protocol"] = self._meta.model.Protocol.TORRENT
        elif implementation == self._meta.model.Implementation.HTML:
            search_url = (cleaned.get("html_search_url") or "").strip()
            result_selector = (
                cleaned.get("html_result_selector") or ""
            ).strip()
            if not search_url:
                self.add_error(
                    "html_search_url",
                    "Enter the search URL with a {query} placeholder.",
                )
            elif "{query}" not in search_url:
                self.add_error(
                    "html_search_url",
                    "The search URL must contain a {query} placeholder.",
                )
            if not result_selector:
                self.add_error(
                    "html_result_selector",
                    "Enter a CSS selector for the result rows.",
                )
            cleaned["html_search_url"] = search_url
            cleaned["html_result_selector"] = result_selector
        return cleaned

    class Meta:
        model = Indexer
        fields = [
            "name",
            "protocol",
            "implementation",
            "base_url",
            "api_key",
            "categories",
            "html_search_url",
            "html_result_selector",
            "html_title_selector",
            "html_link_selector",
            "html_size_selector",
            "html_filename_selector",
            "enabled",
            "priority",
        ]
        widgets = {
            "api_key": forms.PasswordInput(render_value=True),
        }
