from django.db import migrations


def add_headerless_nes(apps, schema_editor):
    Platform = apps.get_model("platforms", "Platform")
    for platform in Platform.objects.filter(slug="nes"):
        extensions = [
            value.strip()
            for value in (platform.extensions or "").split(",")
            if value.strip()
        ]
        if ".nes" not in extensions or ".unh" in extensions:
            continue
        extensions.append(".unh")
        platform.extensions = ",".join(extensions)
        platform.save(update_fields=["extensions"])


class Migration(migrations.Migration):
    dependencies = [
        ("platforms", "0007_import_format"),
    ]

    operations = [
        migrations.RunPython(add_headerless_nes, migrations.RunPython.noop),
    ]
