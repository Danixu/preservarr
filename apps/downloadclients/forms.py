from django import forms

from apps.core.forms import StyledModelForm
from apps.core.outbound import (
    UnsafeURLError,
    validate_host,
    validate_outbound_url,
)
from apps.downloadclients.models import DownloadClient, DownloadItem


class DownloadClientForm(StyledModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["implementation"].required = False
        self.fields["implementation"].help_text = (
            "qBittorrent, Transmission or Deluge. All use the host, port "
            "and optional HTTP credentials below."
        )
        self.fields["api_key"].help_text = (
            "Optional qBittorrent API key (v5.2+). Not used by Transmission "
            "or Deluge."
        )
        self.fields["category"].help_text = (
            "Optional qBittorrent category. Transmission and Deluge ignore it."
        )

    class Meta:
        model = DownloadClient
        fields = [
            "name",
            "implementation",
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

    def clean_implementation(self):
        return (
            self.cleaned_data.get("implementation")
            or DownloadClient.Implementation.QBITTORRENT
        )

    def clean_host(self):
        try:
            return validate_host(self.cleaned_data.get("host") or "")
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        cleaned = super().clean()
        host = cleaned.get("host")
        port = cleaned.get("port")
        if host and port:
            scheme = "https" if cleaned.get("use_ssl") else "http"
            try:
                validate_outbound_url(f"{scheme}://{host}:{port}")
            except UnsafeURLError as exc:
                self.add_error("host", str(exc))
        remote = (cleaned.get("remote_path") or "").strip()
        local = (cleaned.get("local_path") or "").strip()
        if bool(remote) != bool(local):
            raise forms.ValidationError(
                "Fill in both path mapping fields, or leave both empty if "
                "the download client and Preservarr use the same path."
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
