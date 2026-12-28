from django.db import migrations


def add_playstation_extensions(apps, schema_editor):
    Platform = apps.get_model("platforms", "Platform")
    additions = {
        "psp": ".pbp",
        "psvita": ".pkg",
    }
    for slug, extension in additions.items():
        for platform in Platform.objects.filter(slug=slug):
            extensions = [
                value.strip()
                for value in (platform.extensions or "").split(",")
                if value.strip()
            ]
            if extension in {value.lower() for value in extensions}:
                continue
            extensions.append(extension)
            platform.extensions = ",".join(extensions)
            platform.save(update_fields=["extensions"])


class Migration(migrations.Migration):
    dependencies = [
        ("platforms", "0023_platform_auto_complete_missing_zip_files_and_more"),
    ]

    operations = [
        migrations.RunPython(
            add_playstation_extensions, migrations.RunPython.noop
        ),
    ]
