from django import forms

from apps.core.models import AppSetting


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


class AppSettingForm(StyledModelForm):
    class Meta:
        model = AppSetting
        fields = [
            "instance_name",
            "url_base",
            "language",
            "theme",
            "log_level",
            "rename_files",
            "unmonitor_deleted",
            "delete_empty_folders",
        ]
