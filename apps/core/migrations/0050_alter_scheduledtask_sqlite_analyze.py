from datetime import timedelta

from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def create_sqlite_analyze_task(apps, schema_editor):
    if schema_editor.connection.vendor != "sqlite":
        return
    ScheduledTask = apps.get_model("core", "ScheduledTask")
    enabled = bool(getattr(settings, "PRESERVARR_SQLITE_ANALYZE", True))
    interval = max(
        1,
        int(
            getattr(
                settings, "PRESERVARR_SQLITE_ANALYZE_INTERVAL_HOURS", 168
            )
        ),
    )
    now = timezone.now()
    ScheduledTask.objects.get_or_create(
        kind="sqlite_analyze",
        defaults={
            "enabled": enabled,
            "interval_hours": interval,
            "next_run_at": (
                now + timedelta(minutes=80) if enabled else None
            ),
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0049_delete_legacy_import_jobs"),
    ]

    operations = [
        migrations.AlterField(
            model_name="scheduledtask",
            name="kind",
            field=models.CharField(
                choices=[
                    ("dat_sync", "DAT update"),
                    ("library_scan", "Library scan"),
                    ("backup", "Instance backup"),
                    ("health", "Health checks"),
                    ("metrics", "Metrics snapshot"),
                    ("sqlite_analyze", "SQLite ANALYZE"),
                    ("integrity", "Library integrity"),
                ],
                max_length=30,
                unique=True,
            ),
        ),
        migrations.RunPython(
            create_sqlite_analyze_task, migrations.RunPython.noop
        ),
    ]
