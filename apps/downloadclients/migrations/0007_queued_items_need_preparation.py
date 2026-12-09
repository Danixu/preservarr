from django.db import migrations


def unprepare_queued_torrents(apps, schema_editor):
    DownloadItem = apps.get_model("downloadclients", "DownloadItem")
    for item in DownloadItem.objects.filter(status="queued"):
        value = (item.external_id or "").lower()
        if len(value) == 40 and all(c in "0123456789abcdef" for c in value):
            item.prepared = False
            item.save(update_fields=["prepared"])


class Migration(migrations.Migration):
    dependencies = [
        ("downloadclients", "0006_downloaditem_prepared"),
    ]

    operations = [
        migrations.RunPython(
            unprepare_queued_torrents, migrations.RunPython.noop
        ),
    ]
