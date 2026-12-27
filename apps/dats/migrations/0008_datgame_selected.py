from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("dats", "0007_dat_lookup_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="datgame",
            name="selected",
            field=models.BooleanField(
                default=True,
                db_index=True,
                help_text=(
                    "Whether the entry survived the platform catalogue "
                    "filters (1G1R and version grouping)."
                ),
            ),
        ),
    ]
