from django.db import migrations


def drop_quality_profiles(apps, schema_editor):
    tables = schema_editor.connection.introspection.table_names()
    if "quality_qualityprofile" in tables:
        schema_editor.execute("DROP TABLE quality_qualityprofile")


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0012_download_job_kind"),
    ]

    operations = [
        migrations.RunPython(drop_quality_profiles, migrations.RunPython.noop),
    ]
