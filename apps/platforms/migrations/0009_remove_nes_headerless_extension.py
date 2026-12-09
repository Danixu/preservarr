from django.db import migrations


def remove_headerless_nes(apps, schema_editor):
    Platform = apps.get_model("platforms", "Platform")
    for platform in Platform.objects.filter(slug="nes"):
        extensions = [
            value.strip()
            for value in (platform.extensions or "").split(",")
            if value.strip() and value.strip() != ".unh"
        ]
        if extensions == (platform.extensions or "").split(","):
            continue
        platform.extensions = ",".join(extensions)
        platform.save(update_fields=["extensions"])


class Migration(migrations.Migration):
    dependencies = [
        ("platforms", "0008_nes_headerless_extension"),
    ]

    operations = [
        migrations.RunPython(remove_headerless_nes, migrations.RunPython.noop),
    ]
