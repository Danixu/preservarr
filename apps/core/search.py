"""Full-text search helpers with SQLite FTS5 and PostgreSQL backends."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import DatabaseError, connection
from django.utils import timezone

from apps.core.models import SearchDocument

FTS_TABLE = "core_searchdocument_fts"
BATCH_SIZE = 1000
_suspend_signals: ContextVar[bool] = ContextVar(
    "preservarr_suspend_search_signals", default=False
)


@contextmanager
def suspend_search_document_signals():
    """Batch search updates during scans instead of writing one per file."""
    token = _suspend_signals.set(True)
    try:
        yield
    finally:
        _suspend_signals.reset(token)


def search_document_signals_suspended() -> bool:
    return _suspend_signals.get()


def begin_search_document_suspension():
    return _suspend_signals.set(True)


def end_search_document_suspension(token) -> None:
    _suspend_signals.reset(token)


def _game_text(game) -> str:
    parts = [
        game.title,
        game.sort_title,
        game.developer,
        game.publisher,
        game.genre,
        game.description,
        getattr(game.platform, "name", ""),
    ]
    return "\n".join(part for part in parts if part)


def _file_text(game_file) -> str:
    game = game_file.game
    root = game_file.root
    parts = [
        game_file.file_name,
        game_file.relative_path,
        game_file.archive_member,
        game.title if game else "",
        getattr(game.platform, "name", "") if game else "",
        root.path if root else "",
    ]
    return "\n".join(part for part in parts if part)


def _save_documents(documents) -> None:
    documents = list(documents)
    if not documents:
        return
    now = timezone.now()
    for document in documents:
        document.updated_at = now
    SearchDocument.objects.bulk_create(
        documents,
        batch_size=BATCH_SIZE,
        update_conflicts=True,
        unique_fields=["kind", "object_id"],
        update_fields=["text", "updated_at"],
    )


def reindex_game(game) -> None:
    SearchDocument.objects.update_or_create(
        kind=SearchDocument.KIND_GAME,
        object_id=game.pk,
        defaults={"text": _game_text(game)},
    )


def delete_game_document(game_id: int) -> None:
    SearchDocument.objects.filter(
        kind=SearchDocument.KIND_GAME, object_id=game_id
    ).delete()


def reindex_file(game_file) -> None:
    SearchDocument.objects.update_or_create(
        kind=SearchDocument.KIND_FILE,
        object_id=game_file.pk,
        defaults={"text": _file_text(game_file)},
    )


def delete_file_document(file_id: int) -> None:
    SearchDocument.objects.filter(
        kind=SearchDocument.KIND_FILE, object_id=file_id
    ).delete()


def reindex_games_for_platform(platform) -> None:
    from apps.games.models import Game

    games = (
        Game.objects.filter(platform=platform)
        .select_related("platform")
        .only(
            "id",
            "title",
            "sort_title",
            "developer",
            "publisher",
            "genre",
            "description",
            "platform__name",
        )
        .iterator()
    )
    batch = []
    for game in games:
        batch.append(
            SearchDocument(
                kind=SearchDocument.KIND_GAME,
                object_id=game.pk,
                text=_game_text(game),
            )
        )
        if len(batch) >= BATCH_SIZE:
            _save_documents(batch)
            batch = []
    _save_documents(batch)


def reindex_files_for_platform(platform) -> None:
    from apps.library.models import GameFile

    files = (
        GameFile.objects.filter(root__platform=platform)
        .select_related("root", "game", "game__platform")
        .only(
            "id",
            "file_name",
            "relative_path",
            "archive_member",
            "root__path",
            "game__title",
            "game__platform__name",
        )
        .iterator()
    )
    batch = []
    for game_file in files:
        batch.append(
            SearchDocument(
                kind=SearchDocument.KIND_FILE,
                object_id=game_file.pk,
                text=_file_text(game_file),
            )
        )
        if len(batch) >= BATCH_SIZE:
            _save_documents(batch)
            batch = []
    _save_documents(batch)


def reindex_file_ids(file_ids) -> None:
    from apps.library.models import GameFile

    ids = list(dict.fromkeys(file_ids))
    if not ids:
        return
    files = (
        GameFile.objects.filter(pk__in=ids)
        .select_related("root", "game", "game__platform")
        .only(
            "id",
            "file_name",
            "relative_path",
            "archive_member",
            "root__path",
            "game__title",
            "game__platform__name",
        )
        .iterator()
    )
    batch = []
    for game_file in files:
        batch.append(
            SearchDocument(
                kind=SearchDocument.KIND_FILE,
                object_id=game_file.pk,
                text=_file_text(game_file),
            )
        )
        if len(batch) >= BATCH_SIZE:
            _save_documents(batch)
            batch = []
    _save_documents(batch)


def reindex_files_for_game(game) -> None:
    from apps.library.models import GameFile

    files = (
        GameFile.objects.filter(game=game)
        .select_related("root", "game", "game__platform")
        .only(
            "id",
            "file_name",
            "relative_path",
            "archive_member",
            "root__path",
            "game__title",
            "game__platform__name",
        )
        .iterator()
    )
    batch = []
    for game_file in files:
        batch.append(
            SearchDocument(
                kind=SearchDocument.KIND_FILE,
                object_id=game_file.pk,
                text=_file_text(game_file),
            )
        )
        if len(batch) >= BATCH_SIZE:
            _save_documents(batch)
            batch = []
    _save_documents(batch)


def reindex_platform(platform) -> None:
    reindex_games_for_platform(platform)
    reindex_files_for_platform(platform)


def rebuild_search_index() -> int:
    """Rebuild every search document, returning the number of documents."""
    from apps.games.models import Game
    from apps.library.models import GameFile

    SearchDocument.objects.all().delete()
    for game in Game.objects.select_related("platform").iterator():
        reindex_game(game)
    for game_file in GameFile.objects.select_related(
        "root", "game", "game__platform"
    ).iterator():
        reindex_file(game_file)
    return SearchDocument.objects.count()


def _sqlite_terms(query: str) -> str:
    terms = re.findall(r"[^\W_]+", query.casefold(), re.UNICODE)
    return " ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)


def search_object_ids(kind: str, query: str) -> list[int]:
    """Return matching object IDs using the best index for the database."""
    if not query:
        return []
    if connection.vendor == "sqlite":
        terms = _sqlite_terms(query)
        if terms:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"SELECT object_id FROM {FTS_TABLE} "
                        f"WHERE {FTS_TABLE} MATCH %s AND kind = %s",
                        [terms, kind],
                    )
                    return [row[0] for row in cursor.fetchall()]
            except DatabaseError:
                pass
    elif connection.vendor == "postgresql":
        from django.contrib.postgres.search import SearchQuery, SearchVector

        documents = SearchDocument.objects.filter(kind=kind).annotate(
            search=SearchVector("text", config="simple")
        )
        documents = documents.filter(
            search=SearchQuery(
                query, search_type="websearch", config="simple"
            )
        )
        return list(documents.values_list("object_id", flat=True))
    return list(
        SearchDocument.objects.filter(
            kind=kind, text__icontains=query
        ).values_list("object_id", flat=True)
    )


__all__ = [
    "begin_search_document_suspension",
    "delete_file_document",
    "delete_game_document",
    "end_search_document_suspension",
    "rebuild_search_index",
    "reindex_file",
    "reindex_file_ids",
    "reindex_files_for_game",
    "reindex_files_for_platform",
    "reindex_game",
    "reindex_games_for_platform",
    "reindex_platform",
    "search_document_signals_suspended",
    "search_object_ids",
    "suspend_search_document_signals",
]
