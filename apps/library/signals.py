from django.db.models.signals import post_delete, post_migrate, post_save
from django.dispatch import receiver


@receiver(post_save, sender="library.GameFile")
def update_file_search_document(sender, instance, **kwargs):
    from apps.core.search import (
        reindex_file,
        search_document_signals_suspended,
    )

    if not search_document_signals_suspended():
        reindex_file(instance)


@receiver(post_delete, sender="library.GameFile")
def delete_file_search_document(sender, instance, **kwargs):
    from apps.core.search import (
        delete_file_document,
        search_document_signals_suspended,
    )

    if not search_document_signals_suspended():
        delete_file_document(instance.pk)


@receiver(post_save, sender="library.RootFolder")
def update_root_search_documents(sender, instance, **kwargs):
    if instance.platform_id:
        from apps.core.search import (
            reindex_files_for_platform,
            search_document_signals_suspended,
        )

        if not search_document_signals_suspended():
            reindex_files_for_platform(instance.platform)


@receiver(post_migrate)
def sync_library_roots(sender, app_config, **kwargs):
    """Keep root folders aligned with the configured destination folder."""
    if app_config.name != "apps.library":
        return

    from apps.library.services import sync_platform_roots

    sync_platform_roots()
