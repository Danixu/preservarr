from django.db import migrations
from django.db.models import Q


def remove_obsolete_xbox360_extras(apps, schema_editor):
    DatFile = apps.get_model("dats", "DatFile")
    DatFile.objects.filter(
        platform__slug="xbox360", is_primary=False
    ).filter(
        Q(source_url__icontains="Xbox%20360")
        | Q(source_url__icontains="Xbox 360")
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("dats", "0011_remove_obsolete_wiiu_digital_dat"),
    ]

    operations = [
        migrations.RunPython(
            remove_obsolete_xbox360_extras, migrations.RunPython.noop
        ),
    ]
