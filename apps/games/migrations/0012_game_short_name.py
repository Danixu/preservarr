from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("games", "0011_game_match_titles"),
    ]

    operations = [
        migrations.AddField(
            model_name="game",
            name="short_name",
            field=models.CharField(
                blank=True,
                db_index=True,
                help_text=(
                    "MAME machine/set short name for Arcade games. The "
                    "expected archive is <short_name>.zip."
                ),
                max_length=255,
            ),
        ),
        migrations.AddIndex(
            model_name="game",
            index=models.Index(
                fields=["platform", "short_name"],
                name="games_game_plat_short_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="game",
            constraint=models.UniqueConstraint(
                condition=models.Q(("short_name", ""), _negated=True),
                fields=("platform", "short_name"),
                name="unique_game_short_name_per_platform",
            ),
        ),
    ]
