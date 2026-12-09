from django import forms

from apps.core.forms import StyledModelForm
from apps.downloadclients.models import DownloadClient, DownloadItem


class DownloadClientForm(StyledModelForm):
    class Meta:
        model = DownloadClient
        fields = [
            "name",
            "host",
            "port",
            "use_ssl",
            "username",
            "password",
            "api_key",
            "category",
            "remote_path",
            "local_path",
            "enabled",
            "priority",
        ]
        widgets = {
            "password": forms.PasswordInput(render_value=True),
            "api_key": forms.PasswordInput(render_value=True),
            "remote_path": forms.TextInput(attrs={"placeholder": "/downloads"}),
            "local_path": forms.TextInput(
                attrs={"placeholder": "/data/downloads"}
            ),
        }

    def clean(self):
        cleaned = super().clean()
        remote = (cleaned.get("remote_path") or "").strip()
        local = (cleaned.get("local_path") or "").strip()
        if bool(remote) != bool(local):
            raise forms.ValidationError(
                "Fill in both path mapping fields, or leave both empty if "
                "qBittorrent and Preservarr use the same path."
            )
        cleaned["remote_path"] = remote
        cleaned["local_path"] = local
        return cleaned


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
