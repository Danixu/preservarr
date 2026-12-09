import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
)
from apps.downloadclients.sync import sync_client
from apps.games.models import Game
from apps.platforms.models import Platform


class FakeResponse:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None

    def read(self):
        return self.body


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return FakeResponse(self.responses.pop(0))


class QBittorrentTests(TestCase):
    def setUp(self):
        self.client = DownloadClient.objects.create(
            name="qBittorrent",
            host="localhost",
            port=8080,
            username="admin",
            password="secret",
        )

    def test_only_qbittorrent_is_a_valid_client(self):
        self.assertEqual(
            list(DownloadClient.Implementation.choices),
            [("qbittorrent", "qBittorrent")],
        )
        self.assertEqual(
            list(DownloadClient.Protocol.choices), [("torrent", "Torrent")]
        )

    def test_test_connection_logs_in_and_reads_version(self):
        opener = FakeOpener([b"Ok.", b"v5.0.2"])
        version = QBittorrentClient(self.client, opener=opener).test_connection()

        self.assertEqual(version, "v5.0.2")
        self.assertEqual(len(opener.requests), 2)
        self.assertEqual(
            opener.requests[0].full_url,
            "http://localhost:8080/api/v2/auth/login",
        )
        self.assertEqual(
            opener.requests[1].full_url,
            "http://localhost:8080/api/v2/app/version",
        )

    def test_empty_login_response_is_success_for_newer_qbittorrent(self):
        opener = FakeOpener([b"", b"v5.1.0"])
        version = QBittorrentClient(self.client, opener=opener).test_connection()

        self.assertEqual(version, "v5.1.0")

    def test_bad_login_raises(self):
        opener = FakeOpener([b"Fails."])
        with self.assertRaises(QBittorrentError):
            QBittorrentClient(self.client, opener=opener).login()

    def test_add_torrent_uses_category(self):
        opener = FakeOpener([b"Ok.", b""])
        client = QBittorrentClient(self.client, opener=opener)
        client.add_torrent("magnet:?xt=urn:btih:abc", category="preservarr")

        self.assertEqual(len(opener.requests), 2)
        self.assertIn(
            "category=preservarr",
            opener.requests[1].data.decode(),
        )

    def test_client_has_a_safe_absolute_url(self):
        self.assertEqual(self.client.get_absolute_url(), "/downloads/")

    @patch("apps.downloadclients.views.test_connection", return_value="v5.0.2")
    def test_connection_button_saves_and_tests(self, connection):
        user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        browser = Client()
        browser.force_login(user)
        response = browser.post(
            reverse("downloads:client_edit", args=[self.client.pk]),
            {
                "name": "qBittorrent",
                "host": "localhost",
                "port": "8080",
                "username": "admin",
                "password": "secret",
                "category": "preservarr",
                "enabled": "on",
                "priority": "1",
                "_test_connection": "1",
            },
        )

        self.assertRedirects(
            response,
            reverse("downloads:client_edit", args=[self.client.pk]),
        )
        connection.assert_called_once()


class DownloadSyncTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.downloads = Path(self.tmp.name) / "downloads"
        self.library = Path(self.tmp.name) / "library"
        self.downloads.mkdir()
        self.library.mkdir()
        self.platform = Platform.objects.create(
            name="Sync SNES", extensions=".sfc,.zip"
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        self.client = DownloadClient.objects.create(
            name="qBittorrent",
            host="localhost",
            port=8080,
            remote_path="/downloads",
            local_path=str(self.downloads),
        )
        self.item = DownloadItem.objects.create(
            client=self.client,
            game=self.game,
            title="Super Mario World (USA).zip",
            external_id="abc123",
            status=DownloadItem.Status.QUEUED,
        )

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_sync_updates_progress_and_states(self, torrents):
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "downloading",
                "progress": 0.42,
                "size": 1234,
                "content_path": "/downloads/Super Mario World (USA).zip",
            }
        ]

        result = sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(result["updated"], 1)
        self.assertEqual(self.item.status, DownloadItem.Status.DOWNLOADING)
        self.assertEqual(self.item.progress, 42)
        self.assertEqual(self.item.size_bytes, 1234)
        self.assertEqual(
            self.item.content_path,
            str(self.downloads / "Super Mario World (USA).zip"),
        )

    @patch("apps.library.services.scan_root")
    @patch("apps.library.services.ensure_platform_root")
    @patch("apps.library.services.platform_library_path")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_completed_torrent_is_copied_to_the_library(
        self, torrents, library_path, ensure_root, scan
    ):
        source = self.downloads / "Super Mario World (USA).zip"
        source.write_bytes(b"rom")
        library_path.return_value = self.library
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "uploading",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/Super Mario World (USA).zip",
            }
        ]

        result = sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(result["imported"], 1)
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)
        self.assertIsNotNone(self.item.imported_at)
        self.assertEqual(
            (self.library / "Super Mario World (USA).zip").read_bytes(),
            b"rom",
        )
        ensure_root.assert_called_once_with(self.platform)
        scan.assert_called_once()
