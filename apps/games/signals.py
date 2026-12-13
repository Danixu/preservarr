from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.games.models import Game


@receiver(post_save, sender=Game)
def update_game_search_document(sender, instance, **kwargs):
    from apps.core.search import (
        reindex_files_for_game,
        reindex_game,
        search_document_signals_suspended,
    )

    if search_document_signals_suspended():
        return
    update_fields = kwargs.get("update_fields")
    search_fields = {
        "title",
        "sort_title",
        "developer",
        "publisher",
        "genre",
        "description",
        "platform",
        "platform_id",
    }
    if not update_fields or update_fields & search_fields:
        reindex_game(instance)
    if not update_fields or update_fields & {
        "title",
        "platform",
        "platform_id",
    }:
        reindex_files_for_game(instance)


@receiver(post_delete, sender=Game)
def delete_game_search_document(sender, instance, **kwargs):
    from apps.core.search import (
        delete_game_document,
        search_document_signals_suspended,
    )

    if not search_document_signals_suspended():
        delete_game_document(instance.pk)
