from datetime import timedelta

from django.db import migrations
from django.utils import timezone


def prepare_import_history(apps, schema_editor):
    ImportItem = apps.get_model("core", "ImportItem")
    ImportItem.objects.filter(
        status__in=["ready", "duplicate", "unmatched"]
    ).delete()

    ScheduledTask = apps.get_model("core", "ScheduledTask")
    ScheduledTask.objects.get_or_create(
        kind="import_history_cleanup",
        defaults={
            "enabled": True,
            "interval_hours": 24,
            "next_run_at": timezone.now() + timedelta(minutes=95),
        },
    )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0051_import_history_retention"),
    ]

    operations = [
        migrations.RunPython(prepare_import_history, migrations.RunPython.noop),
    ]
