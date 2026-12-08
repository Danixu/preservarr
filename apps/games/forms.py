from django.db.models import Q

from apps.core.forms import StyledModelForm
from apps.games.models import Game
from apps.platforms.models import Platform


class GameForm(StyledModelForm):
    class Meta:
        model = Game
        fields = [
            "title",
            "platform",
            "region",
            "release_year",
            "developer",
            "publisher",
            "genre",
            "status",
            "monitored",
            "cover_url",
            "description",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        platforms = Platform.objects.filter(managed=True)
        if self.instance and self.instance.pk:
            platforms = Platform.objects.filter(
                Q(managed=True) | Q(pk=self.instance.platform_id)
            )
        self.fields["platform"].queryset = platforms.order_by("sort_order", "name")
