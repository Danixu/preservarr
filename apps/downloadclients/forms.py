from django import forms

from apps.core.forms import StyledModelForm
from apps.downloadclients.models import DownloadClient, DownloadItem


class DownloadClientForm(StyledModelForm):
    class Meta:
        model = DownloadClient
        fields = [
            "name",
            "protocol",
            "implementation",
            "host",
            "port",
            "use_ssl",
            "username",
            "password",
            "category",
            "enabled",
            "priority",
        ]
        widgets = {
            "password": forms.PasswordInput(render_value=True),
        }


class DownloadItemForm(StyledModelForm):
    class Meta:
        model = DownloadItem
        fields = [
            "client",
            "game",
            "title",
            "external_id",
            "status",
            "progress",
            "size_bytes",
        ]
