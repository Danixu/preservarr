from apps.core.forms import StyledModelForm
from apps.games.models import Game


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
