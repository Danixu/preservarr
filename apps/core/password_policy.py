"""Password policy configurable from the application settings."""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


class ConfiguredPasswordValidator:
    """Apply the instance password rules set in Settings."""

    def validate(self, password, user=None):
        from apps.core.models import AppSetting

        try:
            setting = AppSetting.get_solo()
        except Exception:
            return
        minimum = max(1, int(setting.password_min_length or 8))
        errors = []
        if len(password or "") < minimum:
            errors.append(
                _("This password must contain at least %(count)s characters.")
                % {"count": minimum}
            )
        if setting.password_require_upper and not re.search(
            r"[A-Z]", password or ""
        ):
            errors.append(_("This password must contain an uppercase letter."))
        if setting.password_require_lower and not re.search(
            r"[a-z]", password or ""
        ):
            errors.append(_("This password must contain a lowercase letter."))
        if setting.password_require_digit and not re.search(
            r"\d", password or ""
        ):
            errors.append(_("This password must contain a digit."))
        if setting.password_require_symbol and not re.search(
            r"[^A-Za-z0-9]", password or ""
        ):
            errors.append(_("This password must contain a symbol."))
        if errors:
            raise ValidationError(errors)

    def get_help_text(self):
        from apps.core.models import AppSetting

        try:
            setting = AppSetting.get_solo()
            minimum = setting.password_min_length or 8
        except Exception:
            minimum = 8
        return _(
            "Your password must contain at least %(count)s characters."
        ) % {"count": minimum}
