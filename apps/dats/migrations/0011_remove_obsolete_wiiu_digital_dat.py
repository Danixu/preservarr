from django.db import migrations
from django.db.models import Q


def remove_obsolete_wiiu_digital_dat(apps, schema_editor):
    DatFile = apps.get_model("dats", "DatFile")
    Platform = apps.get_model("platforms", "Platform")
    DatFile.objects.filter(
        platform__in=Platform.objects.filter(slug="wiiu"),
        is_primary=False,
    ).filter(
        Q(source_url__contains="Nintendo%20-%20Wii%20U%20(Digital).dat")
        | Q(source_url__contains="Nintendo - Wii U (Digital).dat")
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("dats", "0010_alter_datfile_source"),
        ("platforms", "0026_add_psp_minis_pkg_extension"),
    ]

    operations = [
        migrations.RunPython(
            remove_obsolete_wiiu_digital_dat, migrations.RunPython.noop
        ),
    ]
