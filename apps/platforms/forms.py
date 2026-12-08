from django import forms

from apps.core.forms import StyledModelForm
from apps.platforms.models import Platform


class PlatformForm(StyledModelForm):
    """User-editable settings for a predefined platform.

    Names and slugs come from the RomM catalogue and are not editable. The
    folder name defaults to the RomM folder and can be overridden here.
    """

    class Meta:
        model = Platform
        fields = [
            "folder_name",
            "extensions",
            "bios_required",
            "monitored",
        ]
        labels = {
            "folder_name": "Subfolder",
        }
        help_texts = {
            "folder_name": "Defaults to the folder RomM uses for this platform.",
        }

    def clean_folder_name(self):
        value = (self.cleaned_data.get("folder_name") or "").strip()
        value = value.strip("/\\")
        if not value:
            return self.instance.slug
        if value in {".", ".."} or "/" in value or "\\" in value:
            raise forms.ValidationError("Use a single folder name without slashes.")
        if (
            Platform.objects.filter(managed=True, folder_name=value)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError(
                "Another managed platform already uses this subfolder."
            )
        return value
