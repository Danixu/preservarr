from unittest.mock import patch

from django.test import TestCase

from apps.downloadclients.deluge import DelugeClient
from apps.downloadclients.factory import client_for
from apps.downloadclients.models import DownloadClient


class DelugeTests(TestCase):
    def setUp(self):
        self.client = DownloadClient.objects.create(
            name="Deluge",
            implementation=DownloadClient.Implementation.DELUGE,
            host="localhost",
            port=8112,
            password="secret",
        )

    def test_factory_returns_a_deluge_client(self):
        self.assertIsInstance(client_for(self.client), DelugeClient)

    def test_connection_tests_the_daemon(self):
        client = DelugeClient(self.client)
        with patch.object(
            client, "_rpc", side_effect=[True, "2.1.1"]
        ):
            self.assertEqual(client.test_connection(), "2.1.1")

    def test_torrent_list_is_mapped_to_the_shared_shape(self):
        client = DelugeClient(self.client)
        client._logged_in = True
        with patch.object(
            client,
            "_rpc",
            return_value={
                "torrents": {
                    "ABC123": {
                        "name": "Game.zip",
                        "progress": 25,
                        "state": "Downloading",
                        "total_size": 1024,
                        "total_done": 256,
                        "download_payload_rate": 100,
                        "ratio": 0.5,
                        "save_path": "/downloads",
                        "time_added": 123,
                    }
                }
            },
        ):
            torrents = client.torrents(hashes=["abc123"])

        self.assertEqual(len(torrents), 1)
        torrent = torrents[0]
        self.assertEqual(torrent["hash"], "abc123")
        self.assertEqual(torrent["name"], "Game.zip")
        self.assertEqual(torrent["size"], 1024)
        self.assertEqual(torrent["progress"], 0.25)
        self.assertEqual(torrent["state"], "downloading")
        self.assertEqual(torrent["content_path"], "/downloads/Game.zip")

    def test_selecting_a_file_sets_priorities(self):
        client = DelugeClient(self.client)
        client._logged_in = True
        with patch.object(
            client,
            "torrent_files",
            return_value=[
                {"index": 0, "name": "Game.zip", "priority": 1},
                {"index": 1, "name": "Other.zip", "priority": 1},
            ],
        ), patch.object(client, "_rpc") as rpc:
            client.set_file_priorities("abc", [1], 0)

        rpc.assert_called_once_with(
            "core.set_torrent_file_priorities",
            ["abc", [1, 0]],
        )

    def test_magnet_is_added_through_the_magnet_method(self):
        client = DelugeClient(self.client)
        client._logged_in = True
        with patch.object(client, "_rpc") as rpc:
            client.add_torrent("magnet:?xt=urn:btih:abc")

        rpc.assert_called_once_with(
            "core.add_torrent_magnet",
            ["magnet:?xt=urn:btih:abc", {"add_paused": False}],
        )
