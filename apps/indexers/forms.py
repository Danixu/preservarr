from urllib.parse import urlsplit

from django import forms

from apps.core.forms import StyledModelForm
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
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise forms.ValidationError(
                "Enter a full URL, for example http://prowlarr:9696."
            )
        return value


class IndexerForm(StyledModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["implementation"].help_text = (
            "Internet Archive and Myrient download directly. MiNERVA returns "
            "torrents for qBittorrent. Prowlarr indexers are imported from "
            "the Prowlarr button on the indexer list."
        )
        self.fields["base_url"].help_text = (
            "Provider root URL. Use https://archive.org/ for Internet Archive, "
            "https://minerva-archive.org/ for MiNERVA, or your Prowlarr URL."
        )
        self.fields["categories"].help_text = (
            "Only used by Torznab/Newznab indexers."
        )

    def clean(self):
        cleaned = super().clean()
        implementation = cleaned.get("implementation")
        if implementation in {
            self._meta.model.Implementation.MYRIENT,
            self._meta.model.Implementation.ARCHIVE_ORG,
        }:
            cleaned["protocol"] = self._meta.model.Protocol.DIRECT
        elif implementation == self._meta.model.Implementation.MINERVA:
            cleaned["protocol"] = self._meta.model.Protocol.TORRENT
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
            "enabled",
            "priority",
        ]
        widgets = {
            "api_key": forms.PasswordInput(render_value=True),
        }
