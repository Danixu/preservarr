from pathlib import Path

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledModelForm
from apps.core.models import AppSetting
from apps.core.outbound import UnsafeURLError, validate_outbound_url
from apps.dats.mame_sets import normalize_set_layout
from apps.dats.mame_source import is_mame_platform
from apps.games.regions import normalize_region_priority
from apps.platforms.formats import (
    CHD_CODEC_VALUES,
    DEFAULT_IMPORT_FORMAT,
    DISC_EXTENSIONS,
    DISC_IMPORT_FORMAT_CHOICES,
    IMPORT_FORMAT_CHOICES,
    MAX_CHD_CODECS,
    available_disc_import_formats,
    available_import_formats,
    normalize_extensions,
)
from apps.platforms.models import DOS_DAT_SOURCE_DEFAULT, Platform


class DatImportForm(forms.Form):
    """Upload a manually obtained DAT and, optionally, a clone list."""

    dat_file = forms.FileField(label=_("DAT file"))
    clone_list = forms.FileField(label=_("Clone list (optional)"), required=False)

    DAT_SUFFIXES = {".dat", ".xml", ".txt"}
    MAX_DAT_BYTES = 256 * 1024 * 1024
    MAX_CLONE_LIST_BYTES = 16 * 1024 * 1024

    @staticmethod
    def _ensure_text_upload(upload, label):
        upload.seek(0)
        sample = upload.read(4096)
        upload.seek(0)
        if b"\x00" in sample:
            raise forms.ValidationError(
                _("%(label)s is not a text file.") % {"label": label}
            )

    def clean_dat_file(self):
        upload = self.cleaned_data["dat_file"]
        if Path(upload.name).suffix.lower() not in self.DAT_SUFFIXES:
            raise forms.ValidationError(
                _("Choose a .dat, .xml or .txt DAT file.")
            )
        if not upload.size:
            raise forms.ValidationError(_("The DAT file is empty."))
        if upload.size > self.MAX_DAT_BYTES:
            raise forms.ValidationError(
                _("The DAT file is too large (maximum 256 MB).")
            )
        self._ensure_text_upload(upload, _("DAT file"))
        return upload

    def clean_clone_list(self):
        upload = self.cleaned_data.get("clone_list")
        if not upload:
            return upload
        if Path(upload.name).suffix.lower() != ".json":
            raise forms.ValidationError(
                _("The clone list must be a .json file.")
            )
        if not upload.size:
            raise forms.ValidationError(_("The clone list is empty."))
        if upload.size > self.MAX_CLONE_LIST_BYTES:
            raise forms.ValidationError(
                _("The clone list is too large (maximum 16 MB).")
            )
        self._ensure_text_upload(upload, _("Clone list"))
        return upload


class MameUrlImportForm(forms.Form):
    """Import a MAME ListXML/DAT (or another DAT) from a custom URL."""

    dat_url = forms.URLField(
        label=_("DAT URL"),
        max_length=1024,
        widget=forms.URLInput(attrs={"placeholder": "https://example.com/MAME.dat"}),
    )

    def clean_dat_url(self):
        value = (self.cleaned_data.get("dat_url") or "").strip()
        try:
            return validate_outbound_url(value)
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc


class PlatformForm(StyledModelForm):
    """User-editable settings for a predefined platform.

    Names and slugs come from the RomM catalogue and are not editable. The
    folder name defaults to the RomM folder and can be overridden here.
    """

    regions_order = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_import_priority(self):
        value = self.cleaned_data.get("import_priority")
        return 100 if value is None else value

    class Meta:
        model = Platform
        fields = [
            "folder_name",
            "extensions",
            "import_priority",
            "import_format",
            "compression_level",
            "disc_import_format",
            "disc_compression_level",
            "bios_required",
            "monitored",
            "search_missing",
            "group_variants",
            "group_game_versions",
            "use_global_one_game_one_rom",
            "set_layout",
            "mame_dat_source",
            "mame_dat_url",
            "mame_chd_deep_verify",
            "dos_dat_source",
            "dos_tdc_filter_noise",
            "auto_detect_incomplete_sets",
            "auto_complete_missing_zip_files",
            "show_romset_badge",
        ]
        labels = {
            "folder_name": _("Subfolder"),
            "extensions": _("ROM extensions"),
            "import_priority": _("Import priority"),
            "import_format": _("ROM import format"),
            "compression_level": _("Compression level"),
            "disc_import_format": _("Disc image format"),
            "disc_compression_level": _("Disc compression level"),
            "bios_required": _("BIOS required"),
            "monitored": _("Monitor all games"),
            "search_missing": _("Use unowned games as search targets"),
            "group_variants": _("Group regional variants (1G1R)"),
            "group_game_versions": _("Group game versions"),
            "use_global_one_game_one_rom": _("Use global 1G1R regions"),
            "set_layout": _("Set layout (Arcade)"),
            "mame_dat_source": _("MAME DAT source"),
            "dos_dat_source": _("DOS DAT source"),
            "dos_tdc_filter_noise": _("Filter non-game TDC entries"),
            "auto_detect_incomplete_sets": _("Detect incomplete sets"),
            "auto_complete_missing_zip_files": _(
                "Auto-complete sets from owned clones"
            ),
            "show_romset_badge": _("Show MAME set badge"),
            "mame_dat_url": _("Custom MAME DAT URL"),
            "mame_chd_deep_verify": _("Deep CHD verification"),
        }
        help_texts = {
            "folder_name": _(
                "Defaults to the folder RomM uses for this platform."
            ),
            "extensions": _(
                "Comma separated ROM extensions. ZIP and 7z are accepted "
                "automatically; CHD and ZSO are added for disc-based platforms."
            ),
            "import_priority": _(
                "Lower values win when a file matches several platforms. "
                "The platform import format still decides the stored format."
            ),
            "import_format": _(
                "Format used for regular ROM files. Only formats compatible "
                "with this platform's extensions are offered."
            ),
            "compression_level": _(
                "0 is fastest and 9 produces the smallest files. Applies to "
                "ZIP, 7z, CSO and ZSO."
            ),
            "disc_import_format": _(
                "Format used for optical disc images. Leave it as the ROM "
                "format unless this platform mixes cartridges and discs."
            ),
            "disc_compression_level": _(
                "0 is fastest and 9 produces the smallest files. Applies to "
                "disc images stored as ZIP, 7z, CSO or ZSO."
            ),
            "search_missing": _(
                "Treat unowned games as search targets for indexers."
            ),
            "group_variants": _(
                "Merge regional releases of the same game using the region "
                "priority. Disable it to keep every regional variant as a "
                "separate game."
            ),
            "group_game_versions": _(
                "Keep one catalogue entry per game, labelled with the clean "
                "title, and choose the best build: a final release over a "
                "revision, the highest revision or prototype, and a clean "
                "dump over hacks or translations. Disable it to keep every "
                "DAT release, including hacks and translations, as its own "
                "game."
            ),
            "use_global_one_game_one_rom": _(
                "Uncheck to configure a different region order for this platform."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "import_priority" in self.fields:
            self.fields["import_priority"].required = False
        if not is_mame_platform(self.instance):
            for name in (
                "set_layout",
                "mame_dat_source",
                "mame_dat_url",
                "mame_chd_deep_verify",
            ):
                self.fields.pop(name, None)
        else:
            # Keep older add/edit forms working when they omit these optional
            # MAME fields; clean methods fall back to the instance/default.
            self.fields["set_layout"].required = False
            self.fields["mame_dat_source"].required = False
            self.fields["mame_dat_url"].required = False
            self.fields["set_layout"].help_text = _(
                "Non-merged is self-contained (includes parent, BIOS and "
                "device ROMs); split expects those dependencies as separate "
                "ZIPs; merged combines parent and clone ROMs in the parent "
                "archive."
            )
            self.fields["mame_dat_source"].help_text = _(
                "Versioned progetto-SNAPS packages, a custom ListXML/DAT URL, "
                "or manual upload from the platform page."
            )
            self.fields["mame_dat_url"].help_text = _(
                "Required when the MAME DAT source is a custom URL."
            )
            self.fields["mame_chd_deep_verify"].help_text = _(
                "Optional slower full chdman verify pass for MAME CHD images. "
                "Keep it disabled for large libraries and enable it when a "
                "deep CHD integrity check is needed."
            )
        if "dos_dat_source" in self.fields:
            if self.instance.slug != "dos":
                self.fields.pop("dos_dat_source", None)
                self.fields.pop("dos_tdc_filter_noise", None)
            else:
                # Older add/edit forms may omit the source field; keep its
                # current value (or the TDC default) instead of failing
                # validation.
                self.fields["dos_dat_source"].required = False
                self.fields["dos_dat_source"].help_text = _(
                    "Total DOS Collection (TDC) is the default and has the "
                    "largest catalogue; PureDOS tracks multi-file DOSZ "
                    "packages; Libretro keeps one launchable file per game "
                    "and has a partial catalogue. Saving a different source "
                    "queues a catalogue reset and rebuild from the new DAT; "
                    "game counts can change abruptly. ROM files on disk are "
                    "not deleted."
                )
                self.fields["dos_tdc_filter_noise"].help_text = _(
                    "When the DOS source is Total DOS Collection (TDC), "
                    "exclude packages tagged as non-games (cracks, trainers, "
                    "manuals, documentation, applications, utilities, codes, "
                    "maps, walkthroughs and similar extras). Changing this "
                    "option queues a catalogue reset and rebuild; ROM files "
                    "on disk are not deleted."
                )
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

        native = set(normalize_extensions(extensions))
        if native & DISC_EXTENSIONS:
            disc_allowed = set(available_disc_import_formats(extensions))
            self.fields["disc_import_format"].choices = [
                (value, label)
                for value, label in DISC_IMPORT_FORMAT_CHOICES
                if value in disc_allowed
            ]
            self.fields["disc_import_format"].required = False
            self.fields["disc_compression_level"].required = False
        else:
            # Cartridge-only platforms have no disc images to configure.
            self.fields.pop("disc_import_format", None)
            self.fields.pop("disc_compression_level", None)
        if not self.is_bound and self.instance.pk:
            regions = normalize_region_priority(
                self.instance.one_game_one_rom_regions
            )
            if not regions:
                regions = normalize_region_priority(
                    AppSetting.get_solo().one_game_one_rom_regions
                )
            self.fields["regions_order"].initial = ",".join(regions)

    def clean_set_layout(self):
        value = self.cleaned_data.get("set_layout") or self.instance.set_layout
        try:
            return normalize_set_layout(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean_mame_dat_source(self):
        return (
            self.cleaned_data.get("mame_dat_source")
            or self.instance.mame_dat_source
            or "progetto-snaps"
        )

    def clean_dos_dat_source(self):
        return (
            self.cleaned_data.get("dos_dat_source")
            or self.instance.dos_dat_source
            or DOS_DAT_SOURCE_DEFAULT
        )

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

    def clean_disc_compression_level(self):
        value = self.cleaned_data.get("disc_compression_level")
        if value is None:
            return self.instance.disc_compression_level or 6
        if not 0 <= value <= 9:
            raise forms.ValidationError(
                "Compression level must be between 0 and 9."
            )
        return value

    def clean_disc_import_format(self):
        if "disc_import_format" not in self.data and self.instance.pk:
            return self.instance.disc_import_format
        value = self.cleaned_data.get("disc_import_format") or ""
        extensions = self.cleaned_data.get("extensions", "")
        if value and value not in available_disc_import_formats(extensions):
            raise forms.ValidationError(
                "That format is not compatible with the configured extensions."
            )
        return value

    def clean(self):
        cleaned = super().clean()
        if "mame_dat_source" in self.fields:
            source = cleaned.get("mame_dat_source") or self.instance.mame_dat_source
            url = (cleaned.get("mame_dat_url") or "").strip()
            if source == "url" and not url:
                self.add_error(
                    "mame_dat_url",
                    _("Enter a MAME DAT URL when using the custom URL source."),
                )
        if "disc_import_format" in self.fields:
            if "chd_codecs_order" not in self.data and self.instance.pk:
                cleaned["chd_codecs"] = list(
                    self.instance.chd_codecs or []
                )
            else:
                raw = self.data.get("chd_codecs_order") or ""
                codecs = [
                    codec.strip()
                    for codec in raw.split(",")
                    if codec.strip()
                ]
                if len(codecs) > MAX_CHD_CODECS:
                    self.add_error(
                        "disc_import_format",
                        _(
                            "Use at most %(count)s CHD compression "
                            "codecs."
                        )
                        % {"count": MAX_CHD_CODECS},
                    )
                if len(codecs) != len(set(codecs)):
                    self.add_error(
                        "disc_import_format",
                        _("Use each CHD compression codec only once."),
                    )
                unknown = [
                    codec
                    for codec in codecs
                    if codec not in CHD_CODEC_VALUES
                ]
                if unknown:
                    self.add_error(
                        "disc_import_format",
                        _("Unknown CHD compression codec."),
                    )
                cleaned["chd_codecs"] = codecs
        return cleaned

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
        if "disc_import_format" in self.fields:
            instance.chd_codecs = self.cleaned_data.get("chd_codecs", [])
        if commit:
            instance.save()
        return instance
