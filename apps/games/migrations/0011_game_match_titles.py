from django.db import migrations, models


def populate_match_titles(apps, schema_editor):
    from apps.games.titles import (
        normalize_loose_title,
        normalize_release_title,
        normalize_variant_title,
    )

    Game = apps.get_model("games", "Game")
    batch = []
    for game in Game.objects.only("pk", "title").iterator(chunk_size=1000):
        game.match_variant_title = normalize_variant_title(game.title)
        game.match_release_title = normalize_release_title(game.title)
        game.match_loose_title = normalize_loose_title(game.title)
        batch.append(game)
        if len(batch) >= 1000:
            Game.objects.bulk_update(
                batch,
                [
                    "match_variant_title",
                    "match_release_title",
                    "match_loose_title",
                ],
                batch_size=1000,
            )
            batch.clear()
    if batch:
        Game.objects.bulk_update(
            batch,
            [
                "match_variant_title",
                "match_release_title",
                "match_loose_title",
            ],
            batch_size=1000,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("games", "0010_game_games_game_status_9948bc_idx"),
    ]

    operations = [
        migrations.AddField(
            model_name="game",
            name="match_variant_title",
            field=models.CharField(blank=True, editable=False, max_length=512),
        ),
        migrations.AddField(
            model_name="game",
            name="match_release_title",
            field=models.CharField(blank=True, editable=False, max_length=512),
        ),
        migrations.AddField(
            model_name="game",
            name="match_loose_title",
            field=models.CharField(blank=True, editable=False, max_length=512),
        ),
        migrations.AddIndex(
            model_name="game",
            index=models.Index(
                fields=["platform", "match_variant_title"],
                name="games_game_plat_variant_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="game",
            index=models.Index(
                fields=["platform", "match_release_title"],
                name="games_game_plat_release_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="game",
            index=models.Index(
                fields=["platform", "match_loose_title"],
                name="games_game_plat_loose_idx",
            ),
        ),
        migrations.RunPython(populate_match_titles, migrations.RunPython.noop),
    ]
