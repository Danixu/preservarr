from django.db import migrations


def add_psp_minis_pkg(apps, schema_editor):
    Platform = apps.get_model("platforms", "Platform")
    for platform in Platform.objects.filter(slug="psp-minis"):
        extensions = [
            value.strip()
            for value in (platform.extensions or "").split(",")
            if value.strip()
        ]
        if ".pkg" not in {value.lower() for value in extensions}:
            extensions.append(".pkg")
            platform.extensions = ",".join(extensions)
            platform.save(update_fields=["extensions"])


class Migration(migrations.Migration):
    dependencies = [
        ("platforms", "0025_align_platform_dat_extensions"),
    ]

    operations = [
        migrations.RunPython(add_psp_minis_pkg, migrations.RunPython.noop),
    ]
