from django.db import migrations


def set_default_states(apps, schema_editor):
    Indexer = apps.get_model("indexers", "Indexer")
    for indexer in Indexer.objects.all():
        url = (indexer.base_url or "").lower()
        if "myrient.erista.me" in url:
            indexer.enabled = False
        elif url.rstrip("/") == "https://archive.org":
            indexer.enabled = True
        else:
            continue
        indexer.save(update_fields=["enabled"])


class Migration(migrations.Migration):
    dependencies = [
        ("indexers", "0002_qbittorrent_only_and_builtin_indexers"),
    ]

    operations = [
        migrations.RunPython(set_default_states, migrations.RunPython.noop),
    ]
