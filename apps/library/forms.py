from apps.core.forms import StyledModelForm
from apps.library.models import RootFolder


class RootFolderForm(StyledModelForm):
    class Meta:
        model = RootFolder
        fields = ["path", "platform", "accessible"]
