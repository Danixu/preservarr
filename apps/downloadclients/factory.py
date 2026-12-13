"""Select the concrete implementation for a download client."""

from __future__ import annotations

from apps.downloadclients.deluge import DelugeClient
from apps.downloadclients.models import DownloadClient
from apps.downloadclients.qbittorrent import QBittorrentClient
from apps.downloadclients.transmission import TransmissionClient


def client_for(download_client: DownloadClient):
    if (
        download_client.implementation
        == DownloadClient.Implementation.TRANSMISSION
    ):
        return TransmissionClient(download_client)
    if download_client.implementation == DownloadClient.Implementation.DELUGE:
        return DelugeClient(download_client)
    return QBittorrentClient(download_client)


def test_connection(download_client: DownloadClient) -> str:
    return client_for(download_client).test_connection()


__all__ = ["client_for", "test_connection"]
