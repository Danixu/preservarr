from django.db import migrations
from django.db.models import Q


def enable_version_grouping(apps, schema_editor):
    """Adopt the new one-entry-per-game catalogue for TOSEC systems.

    TOSEC lists the same game once per format, dump and hack, so without
    version grouping its catalogue is unusable. Existing non-TOSEC platforms
    keep whatever the user had configured.
    """
    Platform = apps.get_model("platforms", "Platform")
    Platform.objects.filter(
        Q(dat_file__source="tosec")
        | Q(slug__in=["zxs", "amstrad-gx4000"])
    ).update(group_game_versions=True)


class Migration(migrations.Migration):

    dependencies = [
        ("platforms", "0015_alter_platform_group_game_versions"),
        ("dats", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            enable_version_grouping, migrations.RunPython.noop
        ),
    ]
