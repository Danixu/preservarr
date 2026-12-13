from django.db import DatabaseError, migrations
from django.utils import timezone


def _batches(rows, size=1000):
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def _build_search_index(apps, schema_editor):
    SearchDocument = apps.get_model("core", "SearchDocument")
    Game = apps.get_model("games", "Game")
    GameFile = apps.get_model("library", "GameFile")
    now = timezone.now()

    if schema_editor.connection.vendor == "sqlite":
        try:
            with schema_editor.connection.cursor() as cursor:
                cursor.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS "
                    "core_searchdocument_fts USING fts5("
                    "text, kind UNINDEXED, object_id UNINDEXED, "
                    "content='core_searchdocument', content_rowid='id')"
                )
                cursor.execute(
                    "CREATE TRIGGER IF NOT EXISTS core_searchdocument_ai "
                    "AFTER INSERT ON core_searchdocument BEGIN "
                    "INSERT INTO core_searchdocument_fts"
                    "(rowid, text, kind, object_id) "
                    "VALUES (new.id, new.text, new.kind, new.object_id); END"
                )
                cursor.execute(
                    "CREATE TRIGGER IF NOT EXISTS core_searchdocument_ad "
                    "AFTER DELETE ON core_searchdocument BEGIN "
                    "INSERT INTO core_searchdocument_fts"
                    "(core_searchdocument_fts, rowid, text, kind, object_id) "
                    "VALUES ('delete', old.id, old.text, old.kind, "
                    "old.object_id); END"
                )
                cursor.execute(
                    "CREATE TRIGGER IF NOT EXISTS core_searchdocument_au "
                    "AFTER UPDATE ON core_searchdocument BEGIN "
                    "INSERT INTO core_searchdocument_fts"
                    "(core_searchdocument_fts, rowid, text, kind, object_id) "
                    "VALUES ('delete', old.id, old.text, old.kind, "
                    "old.object_id); "
                    "INSERT INTO core_searchdocument_fts"
                    "(rowid, text, kind, object_id) "
                    "VALUES (new.id, new.text, new.kind, new.object_id); END"
                )
        except DatabaseError:
            # SQLite builds without FTS5 fall back to contains() searches.
            pass
    elif schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS core_searchdocument_fts_idx "
                "ON core_searchdocument "
                "USING GIN (to_tsvector('simple', text))"
            )

    game_rows = Game.objects.select_related("platform").values_list(
        "id",
        "title",
        "sort_title",
        "developer",
        "publisher",
        "genre",
        "description",
        "platform__name",
    )
    for rows in _batches(game_rows.iterator()):
        documents = []
        for (
            game_id,
            title,
            sort_title,
            developer,
            publisher,
            genre,
            description,
            platform_name,
        ) in rows:
            text = "\n".join(
                part
                for part in (
                    title,
                    sort_title,
                    developer,
                    publisher,
                    genre,
                    description,
                    platform_name,
                )
                if part
            )
            documents.append(
                SearchDocument(
                    kind="game",
                    object_id=game_id,
                    text=text,
                    updated_at=now,
                )
            )
        SearchDocument.objects.bulk_create(documents, batch_size=1000)

    file_rows = GameFile.objects.select_related(
        "root", "game", "game__platform"
    ).values_list(
        "id",
        "file_name",
        "relative_path",
        "archive_member",
        "root__path",
        "game__title",
        "game__platform__name",
    )
    for rows in _batches(file_rows.iterator()):
        documents = []
        for (
            file_id,
            file_name,
            relative_path,
            archive_member,
            root_path,
            game_title,
            platform_name,
        ) in rows:
            text = "\n".join(
                part
                for part in (
                    file_name,
                    relative_path,
                    archive_member,
                    game_title,
                    platform_name,
                    root_path,
                )
                if part
            )
            documents.append(
                SearchDocument(
                    kind="file",
                    object_id=file_id,
                    text=text,
                    updated_at=now,
                )
            )
        SearchDocument.objects.bulk_create(documents, batch_size=1000)


def _drop_search_index(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        try:
            with schema_editor.connection.cursor() as cursor:
                cursor.execute("DROP TRIGGER IF EXISTS core_searchdocument_au")
                cursor.execute("DROP TRIGGER IF EXISTS core_searchdocument_ad")
                cursor.execute("DROP TRIGGER IF EXISTS core_searchdocument_ai")
                cursor.execute("DROP TABLE IF EXISTS core_searchdocument_fts")
        except DatabaseError:
            pass
    elif schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("DROP INDEX IF EXISTS core_searchdocument_fts_idx")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0035_searchdocument"),
        ("games", "0009_game_games_game_platfor_9f184d_idx_and_more"),
        ("library", "0006_gamefile_library_gam_game_id_f345c2_idx_and_more"),
    ]

    operations = [
        migrations.RunPython(_build_search_index, _drop_search_index),
    ]
