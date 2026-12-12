import json
from unittest.mock import patch
from urllib.error import HTTPError

from django.test import TestCase

from apps.downloadclients.factory import client_for
from apps.downloadclients.models import DownloadClient
from apps.downloadclients.transmission import TransmissionClient


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class TransmissionTests(TestCase):
    def setUp(self):
        self.client = DownloadClient.objects.create(
            name="Transmission",
            implementation=DownloadClient.Implementation.TRANSMISSION,
            host="localhost",
            port=9091,
            username="admin",
            password="secret",
        )

    def test_factory_returns_a_transmission_client(self):
        self.assertIsInstance(client_for(self.client), TransmissionClient)

    def test_connection_handles_the_session_id_handshake(self):
        conflict = HTTPError(
            "http://localhost:9091/transmission/rpc",
            409,
            "Conflict",
            {"X-Transmission-Session-Id": "session-1"},
            None,
        )
        success = _Response(
            {"result": "success", "arguments": {"version": "4.0.5"}}
        )
        with patch(
            "apps.downloadclients.transmission.urlopen",
            side_effect=[conflict, success],
        ) as urlopen:
            version = TransmissionClient(
                self.client
            ).test_connection()

        self.assertEqual(version, "4.0.5")
        retry = urlopen.call_args_list[1].args[0]
        self.assertEqual(
            retry.get_header("X-transmission-session-id"), "session-1"
        )

    def test_torrent_list_is_mapped_to_the_shared_shape(self):
        client = TransmissionClient(self.client)
        with patch.object(
            client,
            "_rpc",
            return_value={
                "torrents": [
                    {
                        "hashString": "ABC123",
                        "name": "Game.zip",
                        "totalSize": 1024,
                        "percentDone": 0.25,
                        "status": 4,
                        "error": 0,
                        "downloadDir": "/downloads",
                        "leftUntilDone": 768,
                        "isFinished": False,
                    }
                ]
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

    def test_file_selection_uses_wanted_and_unwanted_indices(self):
        client = TransmissionClient(self.client)
        with patch.object(
            client,
            "_rpc",
            return_value={
                "torrents": [
                    {
                        "files": [
                            {"name": "Game.zip", "length": 100, "bytesCompleted": 0},
                            {"name": "Other.zip", "length": 100, "bytesCompleted": 0},
                        ],
                        "fileStats": [
                            {"wanted": True},
                            {"wanted": False},
                        ],
                    }
                ]
            },
        ):
            files = client.torrent_files("abc123")

        self.assertEqual([item["index"] for item in files], [0, 1])
        self.assertEqual([item["priority"] for item in files], [1, 0])

        with patch.object(client, "_rpc") as rpc:
            client.set_file_priorities("abc123", [1], 0)
            client.set_file_priorities("abc123", [0], 1)

        unwanted = rpc.call_args_list[0].args[1]
        wanted = rpc.call_args_list[1].args[1]
        self.assertEqual(unwanted["files-unwanted"], [1])
        self.assertEqual(wanted["files-wanted"], [0])
        self.assertEqual(wanted["priority-high"], [0])
