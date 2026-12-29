import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.downloadclients.qbittorrent import (
    STOP_AFTER_METADATA,
    QBittorrentClient,
    QBittorrentError,
)
from apps.downloadclients.sync import (
    process_waiting_imports,
    sync_client,
)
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

    def test_supported_download_clients(self):
        self.assertEqual(
            list(DownloadClient.Implementation.choices),
            [
                ("qbittorrent", "qBittorrent"),
                ("transmission", "Transmission"),
                ("deluge", "Deluge"),
            ],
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

    def test_api_key_skips_login_and_uses_a_bearer_header(self):
        self.client.api_key = "qbt_test_key"
        self.client.save(update_fields=["api_key"])
        opener = FakeOpener([b"v5.3.0"])

        version = QBittorrentClient(
            self.client, opener=opener
        ).test_connection()

        self.assertEqual(version, "v5.3.0")
        self.assertEqual(len(opener.requests), 1)
        self.assertEqual(
            opener.requests[0].get_header("Authorization"),
            "Bearer qbt_test_key",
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

    @override_settings(PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES=1024 * 1024)
    def test_large_response_uses_qbittorrent_specific_limit(self):
        opener = FakeOpener(
            [b"Ok.", b"x" * (1024 * 1024 + 1)]
        )
        client = QBittorrentClient(self.client, opener=opener)

        with self.assertRaises(QBittorrentError) as error:
            client.torrents()

        self.assertIn("1048576", str(error.exception))

    def test_qbittorrent_response_limit_is_larger_by_default(self):
        from django.conf import settings

        self.assertGreater(
            settings.PRESERVARR_QBITTORRENT_MAX_RESPONSE_BYTES,
            settings.PRESERVARR_MAX_RESPONSE_BYTES,
        )

    def test_login_is_reused_for_each_client_instance(self):
        opener = FakeOpener([b"Ok.", b"[]", b"[]"])
        client = QBittorrentClient(self.client, opener=opener)

        client.torrents()
        client.torrents()

        self.assertEqual(len(opener.requests), 3)
        self.assertTrue(
            opener.requests[0].full_url.endswith("/api/v2/auth/login")
        )

    def test_torrents_can_request_only_specific_hashes(self):
        opener = FakeOpener([b"Ok.", b"[]"])
        client = QBittorrentClient(self.client, opener=opener)

        client.torrents(hashes=["a" * 40, "b" * 40])

        self.assertIn("hashes=", opener.requests[1].full_url)
        self.assertIn("a" * 40, opener.requests[1].full_url)
        self.assertIn("b" * 40, opener.requests[1].full_url)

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
            stop_condition=STOP_AFTER_METADATA,
        )
        priorities.assert_any_call("abcdef", [0], 0)
        priorities.assert_any_call("abcdef", [1], 1)
        # qBittorrent stops the torrent itself at MetadataReceived; Preservarr
        # must never pause it manually before selecting the file.
        stop.assert_not_called()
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

    def test_select_file_now_matches_the_stem_when_the_extension_differs(self):
        files = [{"index": 0, "name": "roms/Super Mario World (USA).nes"}]
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_files", return_value=files
        ), patch.object(client, "set_file_priorities") as priorities, patch.object(
            client, "start"
        ) as start:
            selected = client.select_file_now(
                "abcdef", "Super Mario World (USA).zip"
            )

        self.assertEqual(selected, "roms/Super Mario World (USA).nes")
        priorities.assert_called_once_with("abcdef", [0], 1)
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
        select.assert_called_once()
        self.assertEqual(
            select.call_args.args, ("abcdef", "Super Mario World (USA).zip")
        )
        self.assertFalse(select.call_args.kwargs["disable_others"])

    def test_add_selective_reuses_a_torrent_that_conflicts(self):
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_info", return_value=[]
        ), patch.object(
            client,
            "add_torrent",
            side_effect=QBittorrentError("Conflict"),
        ), patch.object(
            client, "select_file", return_value="Super Mario World.zip"
        ) as select:
            selected = client.add_torrent_selective(
                "magnet:?xt=urn:btih:ABCDEF",
                "Super Mario World.zip",
            )

        self.assertEqual(selected, "Super Mario World.zip")
        select.assert_called_once()
        self.assertEqual(
            select.call_args.args, ("abcdef", "Super Mario World.zip")
        )
        self.assertFalse(select.call_args.kwargs["disable_others"])

    def test_new_torrent_uses_the_metadata_stop_condition(self):
        client = QBittorrentClient(self.client)
        with patch.object(
            client, "torrent_info", return_value=[]
        ), patch.object(client, "add_torrent") as add:
            added = client.ensure_torrent(
                "magnet:?xt=urn:btih:ABCDEF",
                "abcdef",
                category="preservarr",
            )

        self.assertTrue(added)
        # qBittorrent must be allowed to run until the metadata arrives; the
        # stop condition pauses it then. Adding it stopped would never resolve
        # the magnet.
        add.assert_called_once_with(
            "magnet:?xt=urn:btih:ABCDEF",
            category="preservarr",
            stop_condition=STOP_AFTER_METADATA,
        )

    def test_add_torrent_sends_the_stop_condition(self):
        client = QBittorrentClient(self.client)
        with patch.object(client, "login"), patch.object(
            client, "_request"
        ) as request:
            client.add_torrent(
                "magnet:?xt=urn:btih:ABCDEF",
                category="preservarr",
                stop_condition=STOP_AFTER_METADATA,
            )

        data = request.call_args.kwargs["data"]
        self.assertEqual(data["stopCondition"], "MetadataReceived")
        # Explicitly override the global "add torrents stopped" preference so
        # the magnet can resolve its metadata.
        self.assertEqual(data["stopped"], "false")
        self.assertEqual(data["paused"], "false")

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


class DownloadClientPathMappingTests(TestCase):
    def _form(self, **overrides):
        from apps.downloadclients.forms import DownloadClientForm

        data = {
            "name": "qBittorrent",
            "host": "localhost",
            "port": "8080",
            "username": "admin",
            "password": "secret",
            "api_key": "",
            "category": "preservarr",
            "remote_path": "/downloads",
            "local_path": "/data/downloads",
            "priority": "1",
        }
        data.update(overrides)
        return DownloadClientForm(data=data)

    def test_mapping_requires_both_paths(self):
        form = self._form(local_path="")

        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)

    def test_mapping_can_be_left_empty(self):
        form = self._form(remote_path="", local_path="")

        self.assertTrue(form.is_valid(), form.errors)

    def test_mapping_paths_are_saved(self):
        form = self._form()

        self.assertTrue(form.is_valid(), form.errors)
        client = form.save()
        self.assertEqual(client.remote_path, "/downloads")
        self.assertEqual(client.local_path, "/data/downloads")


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


class QueueRetryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="retry-user", password="secret"
        )
        self.browser = Client()
        self.browser.force_login(self.user)
        self.client_obj = DownloadClient.objects.create(
            name="Retry qBittorrent", host="localhost", port=8080
        )

    def _item(self, title, status):
        return DownloadItem.objects.create(
            client=self.client_obj,
            title=title,
            status=status,
            error="old error" if status == DownloadItem.Status.FAILED else "",
            progress=90,
        )

    def test_retry_one_resets_only_that_failed_item(self):
        from datetime import timedelta

        from django.utils import timezone

        failed = self._item("Failed.zip", DownloadItem.Status.FAILED)
        failed.retry_count = 2
        failed.next_retry_at = timezone.now() + timedelta(hours=1)
        failed.save(update_fields=["retry_count", "next_retry_at"])
        other = self._item("Working.zip", DownloadItem.Status.DOWNLOADING)

        response = self.browser.post(
            reverse("downloads:queue_retry", args=[failed.pk])
        )

        self.assertRedirects(response, reverse("downloads:queue"))
        failed.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(failed.status, DownloadItem.Status.QUEUED)
        self.assertEqual(failed.error, "")
        self.assertEqual(failed.progress, 0)
        self.assertEqual(failed.retry_count, 0)
        self.assertIsNone(failed.next_retry_at)
        self.assertEqual(other.status, DownloadItem.Status.DOWNLOADING)

    def test_retry_all_only_resets_failed_items(self):
        failed = self._item("Failed.zip", DownloadItem.Status.FAILED)
        completed = self._item("Done.zip", DownloadItem.Status.COMPLETED)

        response = self.browser.post(reverse("downloads:queue_retry_all"))

        self.assertRedirects(response, reverse("downloads:queue"))
        failed.refresh_from_db()
        completed.refresh_from_db()
        self.assertEqual(failed.status, DownloadItem.Status.QUEUED)
        self.assertEqual(failed.error, "")
        self.assertEqual(completed.status, DownloadItem.Status.COMPLETED)

    def test_retry_one_rejects_a_non_failed_item(self):
        item = self._item("Working.zip", DownloadItem.Status.DOWNLOADING)

        response = self.browser.post(
            reverse("downloads:queue_retry", args=[item.pk])
        )

        self.assertRedirects(response, reverse("downloads:queue"))
        item.refresh_from_db()
        self.assertEqual(item.status, DownloadItem.Status.DOWNLOADING)

    def test_queue_actions_return_to_the_current_filter(self):
        failed = self._item("Failed.zip", DownloadItem.Status.FAILED)
        target = "/downloads/queue/?status=failed&page=2"

        response = self.browser.post(
            reverse("downloads:queue_retry", args=[failed.pk]),
            {"next": target},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, target)
        failed.refresh_from_db()
        self.assertEqual(failed.status, DownloadItem.Status.QUEUED)

    def test_queue_delete_returns_to_the_current_filter(self):
        item = self._item("Old.zip", DownloadItem.Status.FAILED)
        target = "/downloads/queue/?status=failed&page=2"

        response = self.browser.post(
            reverse("downloads:queue_delete", args=[item.pk]),
            {"next": target},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, target)
        self.assertFalse(DownloadItem.objects.filter(pk=item.pk).exists())

    def test_bulk_delete_removes_selected_items_and_keeps_filter(self):
        first = self._item("First.zip", DownloadItem.Status.FAILED)
        second = self._item("Second.zip", DownloadItem.Status.FAILED)
        target = "/downloads/queue/?status=failed&page=2"

        response = self.browser.post(
            reverse("downloads:queue_bulk_delete"),
            {"ids": [first.pk, second.pk], "next": target},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, target)
        self.assertFalse(
            DownloadItem.objects.filter(
                pk__in=[first.pk, second.pk]
            ).exists()
        )

    def test_queue_actions_ignore_external_redirects(self):
        failed = self._item("Failed.zip", DownloadItem.Status.FAILED)

        response = self.browser.post(
            reverse("downloads:queue_retry", args=[failed.pk]),
            {"next": "https://example.com/phishing"},
        )

        self.assertRedirects(response, reverse("downloads:queue"))


class QueueVisibilityAndOrderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="queue-order-user", password="secret"
        )
        self.browser = Client()
        self.browser.force_login(self.user)
        self.client_obj = DownloadClient.objects.create(
            name="Order qBittorrent", host="localhost", port=8080
        )

    def _item(self, title, status, progress=0, **extra):
        return DownloadItem.objects.create(
            client=self.client_obj,
            title=title,
            status=status,
            progress=progress,
            **extra,
        )

    def test_default_queue_hides_completed_and_skipped(self):
        self._item("Queued.zip", DownloadItem.Status.QUEUED)
        self._item(
            "Waiting.zip", DownloadItem.Status.WAITING_IMPORT, 100
        )
        self._item(
            "Importing.zip", DownloadItem.Status.IMPORTING, 100
        )
        self._item(
            "Failed.zip", DownloadItem.Status.FAILED, 50, error="boom"
        )
        self._item(
            "Completed.zip", DownloadItem.Status.COMPLETED, 100
        )
        self._item("Skipped.zip", DownloadItem.Status.SKIPPED, 100)

        response = self.browser.get(reverse("downloads:queue"))

        titles = [
            item.title for item in response.context["object_list"]
        ]
        self.assertEqual(
            set(titles),
            {"Queued.zip", "Waiting.zip", "Importing.zip", "Failed.zip"},
        )

    def test_explicit_status_filter_can_show_completed(self):
        self._item(
            "Completed.zip", DownloadItem.Status.COMPLETED, 100
        )
        response = self.browser.get(
            reverse("downloads:queue"), {"status": "completed"}
        )
        self.assertEqual(
            [
                item.title
                for item in response.context["object_list"]
            ],
            ["Completed.zip"],
        )

    def test_queue_order_puts_importing_first_and_failed_last(self):
        from datetime import timedelta

        from django.utils import timezone

        now = timezone.now()
        importing = self._item(
            "Importing.zip", DownloadItem.Status.IMPORTING, 100
        )
        waiting = self._item(
            "Waiting.zip", DownloadItem.Status.WAITING_IMPORT, 100
        )
        low = self._item(
            "Low.zip", DownloadItem.Status.DOWNLOADING, 20
        )
        high = self._item(
            "High.zip", DownloadItem.Status.DOWNLOADING, 80
        )
        queued = self._item(
            "Queued.zip", DownloadItem.Status.QUEUED, 0
        )
        failed_old = self._item(
            "Failed old.zip", DownloadItem.Status.FAILED, 10
        )
        failed_new = self._item(
            "Failed new.zip", DownloadItem.Status.FAILED, 90
        )
        DownloadItem.objects.filter(pk__in=[importing.pk, waiting.pk, low.pk, high.pk, queued.pk]).update(
            updated_at=now
        )
        DownloadItem.objects.filter(pk=failed_old.pk).update(
            updated_at=now - timedelta(minutes=5)
        )
        DownloadItem.objects.filter(pk=failed_new.pk).update(
            updated_at=now - timedelta(minutes=1)
        )

        response = self.browser.get(reverse("downloads:queue"))

        self.assertEqual(
            [
                item.title
                for item in response.context["object_list"]
            ],
            [
                "Importing.zip",
                "Waiting.zip",
                "High.zip",
                "Low.zip",
                "Queued.zip",
                "Failed new.zip",
                "Failed old.zip",
            ],
        )

    def test_live_snapshot_uses_the_same_order_and_statuses(self):
        self._item(
            "Waiting.zip", DownloadItem.Status.WAITING_IMPORT, 100
        )
        self._item(
            "Importing.zip", DownloadItem.Status.IMPORTING, 100
        )
        request = RequestFactory().get("/downloads/queue/events/")

        snapshot = queue_snapshot(request)

        self.assertEqual(
            [item["status"] for item in snapshot["items"]],
            ["importing", "waiting_import"],
        )


class QueueFilterTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="filter-user", password="secret"
        )
        self.browser = Client()
        self.browser.force_login(self.user)
        client = DownloadClient.objects.create(
            name="Filter qBittorrent", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client,
            title="Failed.zip",
            status=DownloadItem.Status.FAILED,
        )
        DownloadItem.objects.create(
            client=client,
            title="Downloading.zip",
            status=DownloadItem.Status.DOWNLOADING,
        )

    def test_queue_can_be_filtered_by_status(self):
        response = self.browser.get(
            reverse("downloads:queue"), {"status": "failed"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item.title for item in response.context["object_list"]],
            ["Failed.zip"],
        )
        self.assertEqual(response.context["status_filter"], "failed")

    def test_live_snapshot_respects_the_status_filter(self):
        request = RequestFactory().get(
            "/downloads/queue/events/", {"status": "failed"}
        )

        snapshot = queue_snapshot(request)

        self.assertEqual(snapshot["count"], 1)
        self.assertEqual(snapshot["items"][0]["title"], "Failed.zip")

    def test_queue_no_longer_offers_manual_add(self):
        response = self.browser.get(reverse("downloads:queue"))

        self.assertNotContains(response, reverse("downloads:queue_add"))

    def test_queue_delete_uses_an_inline_modal(self):
        response = self.browser.get(reverse("downloads:queue"))

        self.assertContains(response, "data-queue-delete-modal")
        self.assertContains(response, "data-queue-delete-open")
        self.assertContains(response, "data-queue-retry-all-modal")
        self.assertContains(response, "data-queue-retry-all-open")
        self.assertNotContains(response, "data-confirm")

    def test_queue_page_has_bulk_selection_controls(self):
        response = self.browser.get(reverse("downloads:queue"))

        self.assertContains(response, "data-queue-select-all")
        self.assertContains(response, "data-queue-select")
        self.assertContains(response, "data-queue-bulk-bar")
        self.assertContains(response, "data-queue-bulk-delete-modal")

    def test_live_queue_snapshot_translates_retry_label(self):
        from datetime import timedelta

        from django.utils import timezone, translation

        item = DownloadItem.objects.get(title="Failed.zip")
        item.error = "no importable ROM files were found"
        item.retry_count = 2
        item.next_retry_at = timezone.now() + timedelta(hours=1)
        item.save(
            update_fields=["error", "retry_count", "next_retry_at"]
        )
        request = RequestFactory().get("/downloads/queue/events/")

        with translation.override("es"):
            snapshot = queue_snapshot(request)

        row = next(
            row for row in snapshot["items"] if row["id"] == item.pk
        )
        self.assertEqual(row["error"], item.error)
        self.assertIn("Reintento 2 programado para", row["retry_label"])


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

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_sync_requests_only_tracked_hashes_and_reuses_the_cache(
        self, torrents
    ):
        self.item.external_id = "a" * 40
        self.item.save(update_fields=["external_id"])
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "downloading",
                "progress": 0.1,
                "size": 3,
            }
        ]

        sync_client(self.client)
        torrents.assert_called_once_with(hashes=["a" * 40])

        # A second poll inside the cache window does not touch qBittorrent.
        torrents.reset_mock()
        sync_client(self.client)
        torrents.assert_not_called()

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_failed_item_with_future_retry_is_skipped(self, torrents):
        from datetime import timedelta

        from django.utils import timezone

        self.item.status = DownloadItem.Status.FAILED
        self.item.next_retry_at = timezone.now() + timedelta(hours=1)
        self.item.retry_count = 1
        self.item.save(
            update_fields=["status", "next_retry_at", "retry_count"]
        )

        torrents.return_value = []

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertIsNotNone(self.item.next_retry_at)
        self.assertTrue(DownloadItem.objects.filter(pk=self.item.pk).exists())

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_failed_item_without_retry_schedule_is_not_retried(
        self, torrents
    ):
        self.item.record_failure("Permanent failure", retryable=False)
        self.item.save(
            update_fields=["status", "error", "next_retry_at"]
        )
        torrents.return_value = []

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertEqual(self.item.error, "Permanent failure")
        self.assertEqual(self.item.retry_count, 0)
        self.assertIsNone(self.item.next_retry_at)

    def test_retry_schedule_stops_after_the_configured_limit(self):
        self.item.retry_count = self.item.MAX_RETRIES

        self.assertIsNone(self.item.schedule_retry())
        self.assertEqual(self.item.retry_count, self.item.MAX_RETRIES)
        self.assertIsNone(self.item.next_retry_at)

    @patch("apps.downloadclients.sync.import_completed")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_permanent_import_failure_is_not_retried(
        self, torrents, import_completed
    ):
        from apps.library.importing import ImportFailed

        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]
        (self.downloads / "file.zip").write_bytes(b"x")
        import_completed.side_effect = ImportFailed(
            "Bad ROM: CRC does not match any DAT entry.",
            retryable=False,
        )

        sync_client(self.client)
        self.item.refresh_from_db()
        self.assertEqual(
            self.item.status, DownloadItem.Status.WAITING_IMPORT
        )
        process_waiting_imports()
        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertEqual(self.item.retry_count, 0)
        self.assertIsNone(self.item.next_retry_at)
        self.assertIn("CRC does not match", self.item.error)
        import_completed.assert_called_once()

    @patch("apps.downloadclients.sync.import_completed")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_missing_file_schedules_an_automatic_retry(
        self, torrents, import_completed
    ):
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]
        (self.downloads / "file.zip").write_bytes(b"x")
        import_completed.side_effect = FileNotFoundError(
            "Path /downloads/file.zip is not visible to Preservarr."
        )

        sync_client(self.client)
        process_waiting_imports()

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertEqual(self.item.retry_count, 1)
        self.assertIsNotNone(self.item.next_retry_at)

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_damaged_archive_retries_until_limit(self, torrents):
        from datetime import timedelta

        from django.utils import timezone

        (self.downloads / "file.zip").write_bytes(b"not a zip")
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]

        for attempt in range(1, self.item.MAX_RETRIES + 2):
            if attempt > 1:
                DownloadItem.objects.filter(pk=self.item.pk).update(
                    next_retry_at=timezone.now() - timedelta(seconds=1)
                )
            sync_client(self.client)
            process_waiting_imports()
            self.item.refresh_from_db()
            self.assertEqual(
                self.item.status, DownloadItem.Status.FAILED
            )
            self.assertEqual(
                self.item.retry_count,
                min(attempt, self.item.MAX_RETRIES),
            )
            if attempt <= self.item.MAX_RETRIES:
                self.assertIsNotNone(self.item.next_retry_at)
            else:
                self.assertIsNone(self.item.next_retry_at)

        sync_client(self.client)
        self.item.refresh_from_db()
        self.assertEqual(self.item.retry_count, self.item.MAX_RETRIES)
        self.assertIsNone(self.item.next_retry_at)

    @patch("apps.downloadclients.sync.QBittorrentClient.select_file_now")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_missing_target_file_in_torrent_is_not_retried(
        self, torrents, select_file_now
    ):
        self.item.external_id = "a" * 40
        self.item.target_file = "Missing.sfc"
        self.item.prepared = False
        self.item.save(
            update_fields=["external_id", "target_file", "prepared"]
        )
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "downloading",
                "progress": 0.1,
                "size": 3,
            }
        ]
        select_file_now.side_effect = QBittorrentError(
            "The torrent does not contain Missing.sfc."
        )

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertEqual(self.item.retry_count, 0)
        self.assertIsNone(self.item.next_retry_at)

    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_failed_item_due_for_retry_is_processed(self, torrents):
        from datetime import timedelta

        from django.utils import timezone

        self.item.status = DownloadItem.Status.FAILED
        self.item.next_retry_at = timezone.now() - timedelta(minutes=1)
        self.item.retry_count = 1
        self.item.save(
            update_fields=["status", "next_retry_at", "retry_count"]
        )
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "downloading",
                "progress": 0.25,
                "size": 3,
            }
        ]

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.DOWNLOADING)
        self.assertEqual(self.item.progress, 25)

    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_import_failure_schedules_an_automatic_retry(
        self, torrents, import_source
    ):
        (self.downloads / "file.zip").write_bytes(b"x")
        torrents.return_value = [
            {
                "hash": "abc123",
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]
        import_source.side_effect = ValueError("File is not a zip file")

        sync_client(self.client)
        process_waiting_imports()

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.FAILED)
        self.assertEqual(self.item.retry_count, 1)
        self.assertIsNotNone(self.item.next_retry_at)

    @patch("apps.downloadclients.sync.import_completed")
    def test_process_marks_item_importing_while_converting(
        self, import_completed
    ):
        from types import SimpleNamespace

        source = self.downloads / "Super Mario World (USA).zip"
        source.write_bytes(b"rom")
        self.item.status = DownloadItem.Status.WAITING_IMPORT
        self.item.progress = 100
        self.item.content_path = str(source)
        self.item.save(
            update_fields=["status", "progress", "content_path"]
        )
        observed = []

        def run_import(item, torrent=None, indexes=None):
            observed.append(
                DownloadItem.objects.get(pk=item.pk).status
            )
            return SimpleNamespace(written=[source], skipped=[], errors=[])

        import_completed.side_effect = run_import

        result = process_waiting_imports()

        self.assertEqual(observed, [DownloadItem.Status.IMPORTING])
        self.assertEqual(result["imported"], 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)
        self.assertEqual(self.item.progress, 100)

    @patch("apps.downloadclients.sync.import_completed")
    def test_process_recovers_item_left_importing_by_previous_process(
        self, import_completed
    ):
        from types import SimpleNamespace

        source = self.downloads / "Super Mario World (USA).zip"
        source.write_bytes(b"rom")
        self.item.status = DownloadItem.Status.IMPORTING
        self.item.progress = 100
        self.item.content_path = str(source)
        self.item.save(
            update_fields=["status", "progress", "content_path"]
        )
        import_completed.return_value = SimpleNamespace(
            written=[source], skipped=[], errors=[]
        )

        result = process_waiting_imports()

        self.assertEqual(result["recovered"], 1)
        self.assertEqual(result["imported"], 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)
        import_completed.assert_called_once()

    @patch("apps.downloadclients.sync.import_completed")
    def test_process_does_nothing_while_import_lock_is_held(
        self, import_completed
    ):
        self.item.status = DownloadItem.Status.WAITING_IMPORT
        self.item.save(update_fields=["status"])
        with patch(
            "apps.downloadclients.sync._download_import_lock"
        ) as lock:
            lock.return_value.__enter__.return_value = False
            lock.return_value.__exit__.return_value = False
            result = process_waiting_imports()

        self.assertEqual(result["imported"], 0)
        self.item.refresh_from_db()
        self.assertEqual(
            self.item.status, DownloadItem.Status.WAITING_IMPORT
        )
        import_completed.assert_not_called()

    def test_reconcile_keeps_game_while_waiting_or_importing(self):
        from apps.downloadclients.sync import reconcile_game_statuses

        self.game.status = Game.Status.DOWNLOADING
        self.game.save(update_fields=["status"])
        for status in (
            DownloadItem.Status.WAITING_IMPORT,
            DownloadItem.Status.IMPORTING,
        ):
            DownloadItem.objects.filter(pk=self.item.pk).update(
                status=status
            )
            reconcile_game_statuses([self.game.pk])
            self.game.refresh_from_db()
            self.assertEqual(
                self.game.status, Game.Status.DOWNLOADING, status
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

    @patch("apps.downloadclients.sync.QBittorrentClient.add_torrent")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_missing_pending_torrent_is_readded_instead_of_failed(
        self, torrents, add_torrent
    ):
        self.item.external_id = "a" * 40
        self.item.release_url = f"magnet:?xt=urn:btih:{'a' * 40}"
        self.item.prepared = False
        self.item.save(
            update_fields=["external_id", "release_url", "prepared"]
        )
        torrents.return_value = []

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.QUEUED)
        self.assertTrue(DownloadItem.objects.filter(pk=self.item.pk).exists())
        add_torrent.assert_called_once()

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

    @patch("apps.downloadclients.sync.QBittorrentClient.select_file_now")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_pending_item_is_prepared_once_metadata_is_available(
        self, torrents, select_file_now
    ):
        self.item.external_id = "a" * 40
        self.item.target_file = "Super Mario World (USA).zip"
        self.item.prepared = False
        self.item.save(
            update_fields=["external_id", "target_file", "prepared"]
        )
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "downloading",
                "progress": 0.1,
                "size": 3,
            }
        ]
        select_file_now.return_value = (
            "roms/Super Mario World (USA).zip"
        )

        sync_client(self.client)

        self.item.refresh_from_db()
        self.assertTrue(self.item.prepared)
        self.assertEqual(
            self.item.target_file, "roms/Super Mario World (USA).zip"
        )
        select_file_now.assert_called_once_with(
            "a" * 40,
            "Super Mario World (USA).zip",
            disable_others=False,
        )

    @patch("apps.downloadclients.sync.QBittorrentClient.select_file_now")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_selective_item_disables_unused_files(
        self, torrents, select_file_now
    ):
        self.item.external_id = "a" * 40
        self.item.target_file = "Super Mario World (USA).zip"
        self.item.prepared = False
        self.item.selective = True
        self.item.save(
            update_fields=[
                "external_id",
                "target_file",
                "prepared",
                "selective",
            ]
        )
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "stoppedDL",
                "progress": 0,
                "size": 3,
            }
        ]
        select_file_now.return_value = (
            "roms/Super Mario World (USA).zip"
        )

        sync_client(self.client)

        select_file_now.assert_called_once_with(
            "a" * 40,
            "Super Mario World (USA).zip",
            disable_others=True,
        )

    @patch("apps.downloadclients.sync.QBittorrentClient.start")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_waiting_magnet_is_not_resumed_repeatedly(
        self, torrents, start
    ):
        self.item.external_id = "a" * 40
        self.item.prepared = False
        self.item.selective = True
        self.item.save(
            update_fields=["external_id", "prepared", "selective"]
        )
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "downloading",
                "progress": 0,
                "size": 0,
            }
        ]

        sync_client(self.client)

        start.assert_not_called()

    @patch("apps.downloadclients.sync.import_completed")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_unverified_torrent_is_not_imported(self, torrents, import_completed):
        self.item.external_id = "a" * 40
        self.item.prepared = True
        self.item.save(update_fields=["external_id", "prepared"])
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "uploading",
                "progress": 1.0,
                "amount_left": 42,
                "size": 3,
                "content_path": "/downloads/file.zip",
            }
        ]

        sync_client(self.client)

        import_completed.assert_not_called()
        self.item.refresh_from_db()
        self.assertEqual(
            self.item.status, DownloadItem.Status.DOWNLOADING
        )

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
    def test_shared_torrent_imports_only_the_selected_file(
        self, torrents, import_source
    ):
        from types import SimpleNamespace

        root = self.downloads / "Minerva_Myrient"
        target = root / "No-Intro" / "Super Mario World (USA).zip"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"rom")
        self.item.external_id = "a" * 40
        self.item.target_file = "No-Intro/Super Mario World (USA).zip"
        self.item.save(update_fields=["external_id", "target_file"])
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": str(root),
            }
        ]
        import_source.return_value = SimpleNamespace(
            written=[self.library / target.name], errors=[], skipped=[]
        )

        sync_client(self.client)
        process_waiting_imports()

        import_source.assert_called_once_with(target, self.game)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)

    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_shared_torrent_strips_a_duplicated_root_folder(
        self, torrents, import_source
    ):
        from types import SimpleNamespace

        root = self.downloads / "Minerva_Myrient"
        target = (
            root
            / "No-Intro"
            / "13 Spook Hollow Road (World).zip"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(b"rom")
        self.item.external_id = "a" * 40
        self.item.target_file = (
            "Minerva_Myrient/No-Intro/13 Spook Hollow Road (World).zip"
        )
        self.item.save(update_fields=["external_id", "target_file"])
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": str(root),
            }
        ]
        import_source.return_value = SimpleNamespace(
            written=[self.library / target.name], errors=[], skipped=[]
        )

        sync_client(self.client)
        process_waiting_imports()

        import_source.assert_called_once_with(target, self.game)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, DownloadItem.Status.COMPLETED)

    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_shared_torrent_resolves_a_basename_in_a_nested_folder(
        self, torrents, import_source
    ):
        from types import SimpleNamespace

        root = self.downloads / "Minerva_Myrient"
        target = (
            root
            / "No-Intro"
            / "Nintendo - Nintendo Entertainment System"
            / "Super Mario World (USA).zip"
        )
        target.parent.mkdir(parents=True)
        target.write_bytes(b"rom")
        self.item.external_id = "a" * 40
        self.item.target_file = "Super Mario World (USA).zip"
        self.item.save(update_fields=["external_id", "target_file"])
        torrents.return_value = [
            {
                "hash": "a" * 40,
                "state": "stoppedUP",
                "progress": 1.0,
                "size": 3,
                "content_path": str(root),
            }
        ]
        import_source.return_value = SimpleNamespace(
            written=[self.library / target.name], errors=[], skipped=[]
        )

        sync_client(self.client)
        process_waiting_imports()

        import_source.assert_called_once_with(target, self.game)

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
        self.assertEqual(result["imported"], 0)
        self.assertEqual(
            self.item.status, DownloadItem.Status.WAITING_IMPORT
        )

        result = process_waiting_imports()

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
            skip_reason=lambda path: "The destination file already exists.",
            errors=[],
        )

        sync_client(self.client)
        result = process_waiting_imports()

        self.item.refresh_from_db()
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(self.item.status, DownloadItem.Status.SKIPPED)
        self.assertEqual(
            self.item.error, "The destination file already exists."
        )
        self.assertIsNotNone(self.item.imported_at)
        rescan_platforms.assert_called_once_with({self.platform.pk})

    @patch("apps.downloadclients.sync._rescan_platforms")
    @patch("apps.library.importing.import_source")
    @patch("apps.downloadclients.sync.QBittorrentClient.torrents")
    def test_skipped_destination_keeps_each_unique_reason(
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
        first = self.library / "Super Mario World (USA).zip"
        second = self.library / "Super Mario World (USA).sfc"
        reasons = {
            first: "The destination file already exists.",
            second: "The ROM member already exists in the set.",
        }
        import_source.return_value = SimpleNamespace(
            written=[],
            skipped=[first, second],
            skip_reason=lambda path: reasons[path],
            errors=[],
        )

        sync_client(self.client)
        process_waiting_imports()

        self.item.refresh_from_db()
        self.assertEqual(
            self.item.error,
            "The destination file already exists.; "
            "The ROM member already exists in the set.",
        )


class DownloadHistoryCleanupTests(TestCase):
    def setUp(self):
        self.client = DownloadClient.objects.create(
            name="Cleanup qBittorrent", host="localhost", port=8080
        )

    def _item(self, title, status, *, imported_at=None, updated_at=None):
        item = DownloadItem.objects.create(
            client=self.client,
            title=title,
            status=status,
            imported_at=imported_at,
        )
        if updated_at is not None:
            DownloadItem.objects.filter(pk=item.pk).update(
                updated_at=updated_at
            )
        return item

    def test_prune_removes_only_old_completed_and_skipped_rows(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.downloadclients.cleanup import prune_download_history

        now = timezone.now()
        old = now - timedelta(days=120)
        recent = now - timedelta(days=10)
        old_completed = self._item(
            "Old completed.zip",
            DownloadItem.Status.COMPLETED,
            imported_at=old,
            updated_at=old,
        )
        old_skipped = self._item(
            "Old skipped.zip",
            DownloadItem.Status.SKIPPED,
            imported_at=old,
            updated_at=old,
        )
        old_completed_no_date = self._item(
            "Old completed no date.zip",
            DownloadItem.Status.COMPLETED,
            updated_at=old,
        )
        recent_completed = self._item(
            "Recent completed.zip",
            DownloadItem.Status.COMPLETED,
            imported_at=recent,
            updated_at=recent,
        )
        old_failed = self._item(
            "Old failed.zip",
            DownloadItem.Status.FAILED,
            imported_at=old,
            updated_at=old,
        )
        old_waiting = self._item(
            "Old waiting.zip",
            DownloadItem.Status.WAITING_IMPORT,
            imported_at=old,
            updated_at=old,
        )
        old_importing = self._item(
            "Old importing.zip",
            DownloadItem.Status.IMPORTING,
            imported_at=old,
            updated_at=old,
        )

        removed = prune_download_history(now=now)

        self.assertEqual(removed, 3)
        remaining = set(
            DownloadItem.objects.values_list("pk", flat=True)
        )
        self.assertNotIn(old_completed.pk, remaining)
        self.assertNotIn(old_skipped.pk, remaining)
        self.assertNotIn(old_completed_no_date.pk, remaining)
        self.assertIn(recent_completed.pk, remaining)
        self.assertIn(old_failed.pk, remaining)
        self.assertIn(old_waiting.pk, remaining)
        self.assertIn(old_importing.pk, remaining)

    def test_prune_respects_custom_days_and_zero_disables(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.downloadclients.cleanup import (
            download_history_cutoff,
            prune_download_history,
        )

        now = timezone.now()
        item = self._item(
            "Recent completed.zip",
            DownloadItem.Status.COMPLETED,
            imported_at=now - timedelta(days=5),
            updated_at=now - timedelta(days=5),
        )
        self.assertEqual(prune_download_history(days=3, now=now), 1)
        self.assertFalse(DownloadItem.objects.filter(pk=item.pk).exists())
        self.assertIsNone(download_history_cutoff(days=0, now=now))


class SyncDownloadsCommandTests(TestCase):
    def test_sync_all_without_clients_returns_ok(self):
        from apps.downloadclients.sync import sync_all

        result = sync_all()

        self.assertEqual(
            result,
            {
                "tracked": 0,
                "updated": 0,
                "imported": 0,
                "failed": 0,
                "errors": [],
            },
        )

    def _run(self, result, *, debug):
        stdout = StringIO()
        stderr = StringIO()
        with override_settings(DEBUG=debug), patch(
            "apps.downloadclients.management.commands.sync_downloads.sync_all",
            return_value=result,
        ):
            call_command("sync_downloads", stdout=stdout, stderr=stderr)
        return stdout.getvalue(), stderr.getvalue()

    def test_debug_always_prints_the_summary(self):
        stdout, _ = self._run(
            {"tracked": 110, "updated": 0, "imported": 0, "failed": 0},
            debug=True,
        )

        self.assertIn("Tracked 110 items", stdout)

    def test_production_stays_quiet_without_changes(self):
        stdout, stderr = self._run(
            {"tracked": 110, "updated": 0, "imported": 0, "failed": 0},
            debug=False,
        )

        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "")

    def test_production_prints_when_something_changes(self):
        stdout, _ = self._run(
            {"tracked": 110, "updated": 2, "imported": 1, "failed": 0},
            debug=False,
        )

        self.assertIn("Tracked 110 items", stdout)
        self.assertIn("2 updated, 1 imported", stdout)

    def test_production_still_reports_errors(self):
        stdout, stderr = self._run(
            {
                "tracked": 110,
                "updated": 0,
                "imported": 0,
                "failed": 0,
                "errors": ["qBittorrent: down"],
            },
            debug=False,
        )

        self.assertIn("Tracked 110 items", stdout)
        self.assertIn("qBittorrent: down", stderr)
