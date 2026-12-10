from django import forms

from apps.core.forms import StyledModelForm
from apps.core.models import AppSetting
from apps.games.regions import normalize_region_priority
from apps.platforms.formats import (
    DEFAULT_IMPORT_FORMAT,
    IMPORT_FORMAT_CHOICES,
    available_import_formats,
)
from apps.platforms.models import Platform


class PlatformForm(StyledModelForm):
    """User-editable settings for a predefined platform.

    Names and slugs come from the RomM catalogue and are not editable. The
    folder name defaults to the RomM folder and can be overridden here.
    """

    regions_order = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Platform
        fields = [
            "folder_name",
            "extensions",
            "import_format",
            "compression_level",
            "bios_required",
            "monitored",
            "search_missing",
            "group_variants",
            "use_global_one_game_one_rom",
        ]
        labels = {
            "folder_name": "Subfolder",
            "monitored": "Monitor all games",
            "search_missing": "Use unowned games as search targets",
            "group_variants": "Group game versions (1G1R)",
            "use_global_one_game_one_rom": "Use global 1G1R regions",
        }
        help_texts = {
            "folder_name": "Defaults to the folder RomM uses for this platform.",
            "extensions": (
                "Comma separated ROM extensions. ZIP and 7z are accepted "
                "automatically; CHD and ZSO are added for disc-based platforms."
            ),
            "import_format": (
                "Format used when importing downloads. Only formats compatible "
                "with this platform's extensions are offered."
            ),
            "compression_level": (
                "0 is fastest and 9 produces the smallest files. Disc formats "
                "may use their own encoder defaults."
            ),
            "use_global_one_game_one_rom": (
                "Uncheck to configure a different region order for this platform."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        extensions = (
            self.data.get("extensions", "")
            if self.is_bound
            else self.instance.extensions
        )
        allowed = set(available_import_formats(extensions))
        self.fields["import_format"].choices = [
            (value, label)
            for value, label in IMPORT_FORMAT_CHOICES
            if value in allowed
        ]
        self.fields["import_format"].required = False
        self.fields["compression_level"].required = False
        if not self.is_bound and self.instance.pk:
            regions = normalize_region_priority(
                self.instance.one_game_one_rom_regions
            )
            if not regions:
                regions = normalize_region_priority(
                    AppSetting.get_solo().one_game_one_rom_regions
                )
            self.fields["regions_order"].initial = ",".join(regions)

    def clean_import_format(self):
        value = self.cleaned_data.get("import_format")
        if not value:
            value = self.instance.import_format or DEFAULT_IMPORT_FORMAT
        extensions = self.cleaned_data.get("extensions", "")
        if value not in available_import_formats(extensions):
            raise forms.ValidationError(
                "That format is not compatible with the configured extensions."
            )
        return value

    def clean_compression_level(self):
        value = self.cleaned_data.get("compression_level")
        if value is None:
            return self.instance.compression_level or 6
        if not 0 <= value <= 9:
            raise forms.ValidationError(
                "Compression level must be between 0 and 9."
            )
        return value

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

    def save(self, commit=True):
        instance = super().save(commit=False)
        if "regions_order" in self.data:
            instance.one_game_one_rom_regions = normalize_region_priority(
                self.cleaned_data.get("regions_order", "")
            )
        if commit:
            instance.save()
        return instance
