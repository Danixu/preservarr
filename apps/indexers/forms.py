from django import forms

from apps.core.forms import StyledModelForm
from apps.indexers.models import Indexer


class IndexerForm(StyledModelForm):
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
