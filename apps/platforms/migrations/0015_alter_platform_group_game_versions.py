from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("platforms", "0014_platform_disc_compression_level"),
    ]

    operations = [
        migrations.AlterField(
            model_name="platform",
            name="group_game_versions",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Keep a single catalogue entry per game, labelled with the "
                    "clean title, and pick the best build: a final release "
                    "over a revision, the highest revision (Rev 3 over Rev 1), "
                    "the highest prototype (Proto 3 over Proto 1) and a clean "
                    "dump over hacks or translations. Disable it to keep every "
                    "DAT release, including hacks and translations, as its own "
                    "game."
                ),
                verbose_name="Group game versions",
            ),
        ),
    ]
