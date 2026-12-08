from apps.core.forms import StyledModelForm
from apps.quality.models import QualityProfile


class QualityProfileForm(StyledModelForm):
    class Meta:
        model = QualityProfile
        fields = [
            "name",
            "description",
            "preferred_regions",
            "preferred_formats",
            "preferred_revisions",
            "upgrade_allowed",
            "cutoff",
            "is_default",
        ]
