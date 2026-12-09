from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.downloadclients.models import DownloadClient
from apps.downloadclients.qbittorrent import (
    QBittorrentClient,
    QBittorrentError,
)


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
