from django import forms

from apps.core.forms import StyledModelForm
from apps.indexers.models import Indexer


class IndexerForm(StyledModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["implementation"].help_text = (
            "Myrient and Internet Archive are built-in direct-download "
            "providers. Torznab, Newznab, RSS and HTML are not implemented."
        )
        self.fields["base_url"].help_text = (
            "Provider root URL. Use https://archive.org/ for Internet Archive "
            "or a working Myrient mirror."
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
