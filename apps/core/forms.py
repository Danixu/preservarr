from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext_lazy as _

from apps.core.models import ApiKey, AppSetting, UserProfile, Webhook
from apps.core.outbound import UnsafeURLError, validate_outbound_url
from apps.games.regions import normalize_region_priority


class StyledModelForm(forms.ModelForm):
    """Apply the Preservarr CSS classes to every generated widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "checkbox")
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "select")
            elif isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("class", "textarea")
                widget.attrs.setdefault("rows", 4)
            else:
                widget.attrs.setdefault("class", "input")


class PreservarrAuthenticationForm(AuthenticationForm):
    """Login form with the same widget styling used by the rest of the UI."""

    remember_me = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Keep me signed in"),
        help_text=_(
            "Stay signed in on this browser after closing it. Uncheck it on "
            "shared computers."
        ),
        widget=forms.CheckboxInput(attrs={"class": "checkbox"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"class": "input", "placeholder": "Username", "autofocus": True}
        )
        self.fields["password"].widget.attrs.update(
            {"class": "input", "placeholder": "Password"}
        )


class AppSettingForm(StyledModelForm):
    regions_order = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["metadata_language"].required = False
        self.fields["metadata_provider"].required = False
        for name in (
            "import_naming",
            "watch_folder_mode",
            "watch_folder_processed",
            "password_min_length",
        ):
            if name in self.fields:
                self.fields[name].required = False
        if not settings.DEBUG:
            self.fields["metadata_provider"].choices = [
                choice
                for choice in self.fields["metadata_provider"].choices
                if choice[0] != "demo"
            ]
        for name in (
            "screenscraper_devpassword",
            "screenscraper_password",
            "romm_api_key",
            "igdb_client_secret",
            "thegamesdb_api_key",
            "mobygames_api_key",
        ):
            if name in self.fields:
                self.fields[name].widget = forms.PasswordInput(
                    render_value=True,
                    attrs={"class": "input", "autocomplete": "new-password"},
                )
        field_help = {
            "metadata_provider": _(
                "Choose ScreenScraper, IGDB, TheGamesDB, MobyGames, an "
                "existing RomM instance, or the local demo provider."
            ),
            "screenscraper_devid": _(
                "Application developer ID issued by ScreenScraper. It is not "
                "your member username and is not shown on the member page."
            ),
            "screenscraper_devpassword": _(
                "Application developer password. It is not your member password."
            ),
            "screenscraper_softname": _(
                "Name registered for the application. Usually supplied by the "
                "Preservarr build."
            ),
            "screenscraper_username": _(
                "Optional ScreenScraper member account. Signing in with your "
                "own account raises the request quota."
            ),
            "screenscraper_password": _(
                "Password of the optional ScreenScraper member account."
            ),
            "igdb_client_id": _(
                "Client ID of a Twitch application with IGDB access. Create "
                "it at dev.twitch.tv/console/apps."
            ),
            "igdb_client_secret": _(
                "Client secret of the same Twitch application. Stored as a "
                "secret and used to obtain an app token automatically."
            ),
            "thegamesdb_api_key": _(
                "API key from your TheGamesDB account. Create or view it at "
                "api.thegamesdb.net/key.php."
            ),
            "mobygames_api_key": _(
                "API key from your MobyGames account. Request access at "
                "mobygames.com/api/."
            ),
            "romm_url": _(
                "Base URL of your RomM instance. Preservarr reads metadata "
                "from its API instead of calling ScreenScraper directly."
            ),
            "romm_api_key": _(
                "RomM API key with read access. Stored as a secret and sent "
                "as a Bearer token."
            ),
            "romm_ignore_ssl": _(
                "Skip certificate verification when connecting to RomM. "
                "Useful for a self-signed certificate on a trusted local "
                "server."
            ),
            "romm_library_path": _(
                "Optional path to RomM's library as seen by Preservarr. "
                "Leave it empty when RomM file paths already match the "
                "Preservarr library."
            ),
        }
        for name, text in field_help.items():
            if name in self.fields:
                self.fields[name].help_text = text
        if not settings.DEBUG:
            self.fields["metadata_provider"].help_text = _(
                "Choose ScreenScraper, IGDB, TheGamesDB, MobyGames or an "
                "existing RomM instance."
            )
        if not self.is_bound and self.instance.pk:
            self.fields["regions_order"].initial = ",".join(
                normalize_region_priority(self.instance.one_game_one_rom_regions)
            )

    def clean_url_base(self):
        value = (self.cleaned_data.get("url_base") or "").strip()
        if not value:
            return ""
        try:
            return validate_outbound_url(value, max_length=255)
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean_romm_url(self):
        value = (self.cleaned_data.get("romm_url") or "").strip()
        if not value:
            return ""
        try:
            return validate_outbound_url(value, max_length=255).rstrip("/")
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def save(self, commit=True):
        instance = super().save(commit=False)
        if not instance.metadata_language:
            instance.metadata_language = "en"
        if not instance.metadata_provider:
            instance.metadata_provider = "screenscraper"
        if not instance.import_naming:
            instance.import_naming = AppSetting.ImportNaming.DAT
        if not instance.watch_folder_mode:
            instance.watch_folder_mode = AppSetting.WatchMode.COPY
        if not instance.watch_folder_processed:
            instance.watch_folder_processed = "_processed"
        if not instance.password_min_length:
            instance.password_min_length = 8
        if "regions_order" in self.data:
            instance.one_game_one_rom_regions = normalize_region_priority(
                self.cleaned_data.get("regions_order", "")
            )
        if commit:
            instance.save()
        return instance

    class Meta:
        model = AppSetting
        fields = [
            "instance_name",

            "url_base",
            "library_path",
            "language",
            "theme",
            "log_level",
            "rename_files",
            "import_naming",
            "import_name_pattern",
            "recompress_zip_on_add",
            "watch_folder_enabled",
            "watch_folder_path",
            "watch_folder_mode",
            "watch_folder_processed",
            "password_min_length",
            "password_require_upper",
            "password_require_lower",
            "password_require_digit",
            "password_require_symbol",
            "require_2fa_admins",
            "unmonitor_deleted",
            "delete_empty_folders",
            "read_only_mode",
            "one_game_one_rom_enabled",
            "metadata_provider",
            "metadata_language",
            "screenscraper_devid",
            "screenscraper_devpassword",
            "screenscraper_softname",
            "screenscraper_username",
            "screenscraper_password",
            "igdb_client_id",
            "igdb_client_secret",
            "thegamesdb_api_key",
            "mobygames_api_key",
            "romm_url",
            "romm_api_key",
            "romm_ignore_ssl",
            "romm_library_path",
        ]


class WebhookForm(StyledModelForm):
    # Accept internal service names (e.g. http://gluetun:8088/hook); the
    # shared validator checks scheme, host and port.
    url = forms.CharField(
        label=_("URL"),
        max_length=1024,
        required=False,
    )
    alert_types = forms.MultipleChoiceField(
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label=_("Health alert types"),
        help_text=_(
            "Choose which health alerts this webhook receives. Leave all "
            "unchecked to receive every alert type."
        ),
    )

    def __init__(self, *args, **kwargs):
        from apps.core.health import ALERT_TYPES

        super().__init__(*args, **kwargs)
        self.fields["alert_types"].choices = list(ALERT_TYPES.items())
        if self.instance.pk:
            self.fields["alert_types"].initial = self.instance.alert_types or []

    class Meta:
        model = Webhook
        fields = [
            "name",
            "kind",
            "url",
            "email",
            "secret",
            "chat_id",
            "min_level",
            "alert_types",
            "enabled",
        ]

    def clean_url(self):
        value = (self.cleaned_data.get("url") or "").strip()
        if not value:
            return ""
        try:
            return validate_outbound_url(value, max_length=1024)
        except UnsafeURLError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if kind == Webhook.Kind.TELEGRAM and not cleaned.get("chat_id"):
            self.add_error(
                "chat_id",
                _("Telegram webhooks require a chat ID."),
            )
        if kind == Webhook.Kind.EMAIL:
            if not cleaned.get("email"):
                self.add_error(
                    "email", _("Email webhooks require an address.")
                )
        elif not cleaned.get("url"):
            self.add_error("url", _("This field is required."))
        return cleaned


class UserAdminForm(forms.ModelForm):
    """Create and edit users, their role and their password."""

    role = forms.ChoiceField(
        choices=UserProfile.Role.choices,
        label=_("Role"),
        help_text=(
            "Administrators manage settings and users, editors manage the "
            "library and downloads, and viewers have read-only access."
        ),
    )
    password1 = forms.CharField(
        required=False,
        label=_("Password"),
        widget=forms.PasswordInput(attrs={"class": "input", "autocomplete": "new-password"}),
        help_text=_("Leave empty to keep the current password when editing."),
    )
    password2 = forms.CharField(
        required=False,
        label=_("Confirm password"),
        widget=forms.PasswordInput(attrs={"class": "input", "autocomplete": "new-password"}),
    )

    class Meta:
        model = get_user_model()
        fields = ["username", "first_name", "last_name", "email", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "checkbox")
            elif isinstance(widget, forms.Select):
                widget.attrs.setdefault("class", "select")
            else:
                widget.attrs.setdefault("class", "input")
        if self.instance.pk:
            try:
                self.fields["role"].initial = self.instance.preservarr_profile.role
            except UserProfile.DoesNotExist:
                self.fields["role"].initial = UserProfile.Role.EDITOR
        else:
            self.fields["role"].initial = UserProfile.Role.VIEWER
            self.fields["password1"].required = True
            self.fields["password2"].required = True
        self.fields["password1"].help_text = (
            _("Leave empty to keep the current password when editing.")
            if self.instance.pk
            else _("Set the initial password for this user.")
        )

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 or password2:
            if password1 != password2:
                self.add_error("password2", _("The passwords do not match."))
            elif password1:
                try:
                    validate_password(password1, self.instance)
                except forms.ValidationError as exc:
                    self.add_error("password1", exc)
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get("password1")
        if password:
            user.set_password(password)
        if commit:
            user.save()
            profile, _created = UserProfile.objects.get_or_create(user=user)
            profile.role = self.cleaned_data["role"]
            profile.save(update_fields=["role"])
        return user


class ApiKeyCreateForm(forms.Form):
    name = forms.CharField(max_length=100, label=_("Name"))
    scope = forms.ChoiceField(
        choices=ApiKey.Scope.choices,
        initial=ApiKey.Scope.READ,
        label=_("Scope"),
    )
    expires_days = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=3650,
        label=_("Expires in days"),
        help_text=_("Leave empty for a key that never expires."),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if ApiKey.objects.filter(name=name).exists():
            raise forms.ValidationError(_("An API key with this name already exists."))
        return name
