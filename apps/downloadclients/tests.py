import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
)
from apps.downloadclients.sync import sync_client
from apps.downloadclients.views import queue_snapshot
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

    def test_selective_torrent_enables_only_the_requested_file(self):
        files = [
            {"index": 0, "name": "extras/readme.txt"},
            {"index": 1, "name": "roms/Super Mario World (USA).zip"},
        ]
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_info", return_value=[]
        ), patch.object(client, "add_torrent") as add, patch.object(
            client, "torrent_files", return_value=files
        ), patch.object(client, "set_file_priorities") as priorities, patch.object(
            client, "stop"
        ) as stop, patch.object(client, "start") as start:
            client.add_torrent_selective(
                "magnet:?xt=urn:btih:ABCDEF",
                "Super Mario World (USA).zip",
                category="preservarr",
            )

        add.assert_called_once_with(
            "magnet:?xt=urn:btih:ABCDEF",
            category="preservarr",
        )
        priorities.assert_any_call("abcdef", [0], 0)
        priorities.assert_any_call("abcdef", [1], 1)
        stop.assert_called_once_with("abcdef")
        start.assert_called_once_with("abcdef")

    def test_select_file_reenables_only_the_requested_file(self):
        files = [
            {"index": 0, "name": "extras/readme.txt"},
            {"index": 1, "name": "roms/Super Mario World (Europe).zip"},
        ]
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_files", return_value=files
        ), patch.object(client, "set_file_priorities") as priorities, patch.object(
            client, "start"
        ) as start:
            client.select_file("abcdef", "Super Mario World (Europe).zip")

        priorities.assert_called_once_with("abcdef", [1], 1)
        start.assert_called_once_with("abcdef")

    def test_add_selective_reuses_an_existing_torrent(self):
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_info", return_value=[{"hash": "abcdef"}]
        ), patch.object(client, "add_torrent") as add, patch.object(
            client, "select_file"
        ) as select:
            client.add_torrent_selective(
                "magnet:?xt=urn:btih:ABCDEF",
                "Super Mario World (USA).zip",
            )

        add.assert_not_called()
        select.assert_called_once_with(
            "abcdef", "Super Mario World (USA).zip"
        )

    def test_delete_torrent_asks_qbittorrent_to_remove_files(self):
        client = QBittorrentClient(self.client)
        with patch.object(client, "_request") as request, patch.object(
            client, "login"
        ):
            client.delete_torrent("abcdef", delete_files=True)

        request.assert_called_once_with(
            "/api/v2/torrents/delete",
            data={"hashes": "abcdef", "deleteFiles": "true"},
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


class QueueDeleteTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.browser = Client()
        self.browser.force_login(self.user)
        self.client_obj = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        self.item = DownloadItem.objects.create(
            client=self.client_obj,
            title="Game.zip",
            external_id="a" * 40,
        )

    @patch("apps.downloadclients.views.QBittorrentClient.delete_torrent")
    def test_deleting_queue_item_deletes_the_torrent(self, delete_torrent):
        response = self.browser.post(
            reverse("downloads:queue_delete", args=[self.item.pk])
        )

        self.assertRedirects(response, reverse("downloads:queue"))
        self.assertFalse(
            DownloadItem.objects.filter(pk=self.item.pk).exists()
        )
        delete_torrent.assert_called_once_with("a" * 40, delete_files=True)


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

    def test_reconcile_clears_stuck_downloading_game(self):
        from apps.downloadclients.sync import reconcile_game_statuses

        self.item.delete()
        self.game.status = Game.Status.DOWNLOADING
        self.game.save(update_fields=["status"])

        changed = reconcile_game_statuses([self.game.pk])

        self.game.refresh_from_db()
        self.assertEqual(changed, 1)
        self.assertEqual(self.game.status, Game.Status.MISSING)

    def test_reconcile_keeps_game_with_active_download(self):
        from apps.downloadclients.sync import reconcile_game_statuses

        self.game.status = Game.Status.DOWNLOADING
        self.game.save(update_fields=["status"])

        reconcile_game_statuses([self.game.pk])

        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.DOWNLOADING)

    def test_queue_snapshot_reflects_state_changes(self):
        request = RequestFactory().get("/downloads/queue/events/")

        initial = queue_snapshot(request)
        self.assertEqual(initial["items"][0]["status"], "queued")

        self.item.status = DownloadItem.Status.DOWNLOADING
        self.item.progress = 42
        self.item.error = ""
        self.item.save()

        updated = queue_snapshot(request)
        self.assertEqual(updated["items"][0]["status"], "downloading")
        self.assertEqual(updated["items"][0]["progress"], 42)
        self.assertGreaterEqual(updated["version"], initial["version"])

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_missing_torrent_is_removed_after_grace_period(self, torrents):
        from datetime import timedelta

        from django.utils import timezone

        DownloadItem.objects.filter(pk=self.item.pk).update(
            added_at=timezone.now() - timedelta(minutes=5)
        )
        torrents.return_value = []

        sync_client(self.client)

        self.assertFalse(DownloadItem.objects.filter(pk=self.item.pk).exists())

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_recent_missing_torrent_waits_for_qbittorrent(self, torrents):
        torrents.return_value = []

        sync_client(self.client)

        self.assertTrue(DownloadItem.objects.filter(pk=self.item.pk).exists())

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_unprepared_item_is_not_imported_or_purged(self, torrents):
        self.item.prepared = False
        self.item.save(update_fields=["prepared"])
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]

        result = sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(result["updated"], 0)
        self.assertEqual(self.item.status, DownloadItem.Status.QUEUED)

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_previously_imported_item_is_marked_completed(self, torrents):
        from django.utils import timezone

        self.item.imported_at = timezone.now()
        self.item.status = DownloadItem.Status.DOWNLOADING
        self.item.progress = 100
        self.item.save()
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)

    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_completed_torrent_is_imported(self, torrents, import_source):
        from types import SimpleNamespace

        source = self.downloads / "Super Mario World (USA).zip"
        source.write_bytes(b"rom")
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/Super Mario World (USA).zip",
            }
        ]
        import_source.return_value = SimpleNamespace(
            written=[self.library / "Super Mario World (USA).zip"],
            errors=[],
        )

        result = sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(result["imported"], 1)
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)
        self.assertIsNotNone(self.item.imported_at)
        import_source.assert_called_once_with(source, self.game)

    @patch("apps.downloadclients.sync._rescan_platforms")
    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_existing_destination_counts_as_imported(
        self, torrents, import_source, rescan_platforms
    ):
        from types import SimpleNamespace

        (self.downloads / "file.zip").write_bytes(b"x")
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "uploading",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]
        import_source.return_value = SimpleNamespace(
            written=[],
            skipped=[self.library / "Super Mario World (USA).zip"],
            errors=[],
        )

        result = sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(self.item.status, DownloadItem.Status.SKIPPED)
        self.assertIsNotNone(self.item.imported_at)
        rescan_platforms.assert_called_once_with({self.platform.pk})
