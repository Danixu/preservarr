from django.db import migrations


def remove_obsolete_3ds_digital_extras(apps, schema_editor):
    DatFile = apps.get_model("dats", "DatFile")
    DatFile.objects.filter(
        platform__slug="3ds", is_primary=False
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("dats", "0012_remove_obsolete_xbox360_extras"),
    ]

    operations = [
        migrations.RunPython(
            remove_obsolete_3ds_digital_extras, migrations.RunPython.noop
        ),
    ]
