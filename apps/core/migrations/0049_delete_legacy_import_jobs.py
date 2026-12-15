from django.db import migrations


def delete_legacy_import_jobs(apps, schema_editor):
    """Drop import jobs created before file results moved to ImportItem rows."""
    BackgroundJob = apps.get_model("core", "BackgroundJob")
    BackgroundJob.objects.filter(kind="import").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0048_importitem"),
    ]

    operations = [
        migrations.RunPython(
            delete_legacy_import_jobs, migrations.RunPython.noop
        ),
    ]
