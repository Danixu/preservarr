from apps.core.forms import StyledModelForm
from apps.platforms.models import Platform


class PlatformForm(StyledModelForm):
    """User-editable settings for a predefined platform.

    Names, slugs and folder names come from the RomM catalogue and are not
    editable, which keeps library paths predictable.
    """

    class Meta:
        model = Platform
        fields = [
            "extensions",
            "bios_required",
            "monitored",
        ]
