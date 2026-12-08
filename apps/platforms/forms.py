from apps.core.forms import StyledModelForm
from apps.platforms.models import Platform


class PlatformForm(StyledModelForm):
    class Meta:
        model = Platform
        fields = [
            "name",
            "manufacturer",
            "generation",
            "release_year",
            "extensions",
            "folder_name",
            "bios_required",
            "monitored",
            "sort_order",
            "description",
        ]
