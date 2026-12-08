from django.db.models import Q

from apps.core.forms import StyledModelForm
from apps.library.models import RootFolder
from apps.platforms.models import Platform


class RootFolderForm(StyledModelForm):
    class Meta:
        model = RootFolder
        fields = ["path", "platform", "accessible"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        platforms = Platform.objects.filter(managed=True)
        if self.instance and self.instance.pk:
            platforms = Platform.objects.filter(
                Q(managed=True) | Q(pk=self.instance.platform_id)
            )
        self.fields["platform"].queryset = platforms.order_by("sort_order", "name")
