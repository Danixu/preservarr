import tempfile
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.core.models import BackgroundJob
from apps.core.tasks import _run_game_download, start_game_download
from apps.dats.models import DatFile, DatGame
from apps.games.models import Game
from apps.indexers.downloads import download_release
from apps.indexers.models import Indexer
from apps.indexers.prowlarr import import_indexers
from apps.indexers.services import (
    IndexerError,
    Release,
    search_archive_org,
    search_minerva,
    search_myrient,
    search_prowlarr,
)
from apps.platforms.models import Platform


class IndexerSearchTests(TestCase):
    def setUp(self):
        self.platform = Platform.objects.create(
            name="Super Nintendo", extensions=".sfc,.smc,.zip"
        )
        self.dat = DatFile.objects.create(
            platform=self.platform,
            name="Nintendo - Super Nintendo Entertainment System",
            source=DatFile.Source.NO_INTRO,
        )
        DatGame.objects.create(
            dat=self.dat,
            name="Super Mario World (USA)",
            rom_name="Super Mario World (USA).sfc",
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        self.indexer = Indexer.objects.create(
            name="Myrient",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.MYRIENT,
            base_url="https://myrient.example/",
        )

    def test_myrient_uses_dat_name_and_region_variant(self):
        def fake_head(url):
            if "Super%20Mario%20World%20%28USA%29.zip" in url:
                return 200, {"Content-Length": "1234"}
            return 404, {}

        with patch(
            "apps.indexers.services._head", side_effect=fake_head
        ) as head:
            releases = search_myrient(self.indexer, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].size, 1234)
        self.assertIn(
            "Nintendo%20-%20Super%20Nintendo%20Entertainment%20System",
            releases[0].url,
        )
        self.assertIn("Super%20Mario%20World%20%28USA%29.zip", releases[0].url)
        head.assert_called()

    def test_myrient_reports_its_shutdown_page(self):
        with patch(
            "apps.indexers.services._head",
            return_value=(200, {"Content-Type": "text/html"}),
        ), self.assertRaisesMessage(IndexerError, "31 March 2026"):
            search_myrient(self.indexer, self.game)

    def test_archive_org_matches_exact_rom_names(self):
        archive = Indexer.objects.create(
            name="Internet Archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )

        def fake_json(url):
            if "advancedsearch" in url:
                return {"response": {"docs": [{"identifier": "smw-item"}]}}
            return {
                "files": [
                    {"name": "Super Mario World HD.sfc", "size": "10"},
                    {
                        "name": "Super Mario World (USA).sfc",
                        "size": "524288",
                    },
                ]
            }

        with patch("apps.indexers.services._fetch_json", side_effect=fake_json):
            releases = search_archive_org(archive, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].filename, "Super Mario World (USA).sfc")
        self.assertEqual(releases[0].size, 524288)
        self.assertIn(
            "https://archive.org/download/smw-item/", releases[0].url
        )

    def test_minerva_returns_matching_torrents(self):
        minerva = Indexer.objects.create(
            name="MiNERVA test",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        payload = [
            {
                "id": 1,
                "full_path": (
                    "./No-Intro/Nintendo - Super Nintendo Entertainment "
                    "System/Super Mario World (USA).zip"
                ),
                "magnet": "magnet:?xt=urn:btih:abc123",
            },
            {
                "id": 2,
                "full_path": "./TOSEC/Other/Super Mario World 2.zip",
                "magnet": "magnet:?xt=urn:btih:def456",
            },
        ]
        with patch(
            "apps.indexers.services._fetch_json", return_value=payload
        ):
            releases = search_minerva(minerva, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].protocol, Indexer.Protocol.TORRENT)
        self.assertEqual(releases[0].filename, "Super Mario World (USA).zip")
        self.assertTrue(releases[0].url.startswith("magnet:"))

    def test_prowlarr_search_returns_torrent_releases(self):
        prowlarr = Indexer.objects.create(
            name="Prowlarr · My tracker",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.PROWLARR,
            base_url="http://prowlarr:9696",
            api_key="secret",
            prowlarr_indexer_id=4,
        )

        def fake_json(url, headers=None):
            self.assertIn("indexerIds=4", url)
            self.assertEqual(headers["X-Api-Key"], "secret")
            return [
                {
                    "protocol": "torrent",
                    "title": "Super Mario World (USA)",
                    "magnetUrl": "magnet:?xt=urn:btih:abc",
                    "size": 1024,
                },
                {
                    "protocol": "usenet",
                    "title": "Super Mario World NZB",
                    "downloadUrl": "http://example/nzb",
                },
            ]

        with patch(
            "apps.indexers.services._fetch_json", side_effect=fake_json
        ):
            releases = search_prowlarr(prowlarr, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].url, "magnet:?xt=urn:btih:abc")
        self.assertEqual(releases[0].size, 1024)

    def test_prowlarr_import_creates_and_updates_indexers(self):
        remote = [
            {
                "id": 4,
                "name": "My tracker",
                "protocol": "torrent",
                "priority": 10,
                "enable": True,
                "capabilities": {"categories": [{"id": 1000}]},
            }
        ]
        with patch(
            "apps.indexers.prowlarr._fetch_indexers", return_value=remote
        ):
            result = import_indexers(
                "http://prowlarr:9696", "secret"
            )

        self.assertEqual(result["created"], 1)
        imported = Indexer.objects.get(name="My tracker")
        self.assertEqual(
            imported.implementation, Indexer.Implementation.PROWLARR
        )
        self.assertEqual(imported.prowlarr_indexer_id, 4)
        self.assertEqual(imported.base_url, "http://prowlarr:9696")
        self.assertEqual(imported.categories, [1000])


@override_settings(PRESERVARR_DOWNLOAD_TIMEOUT=5)
class DirectDownloadTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.platform = Platform.objects.create(
            name="Download SNES", extensions=".sfc,.zip"
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )
        self.release = Release(
            indexer_id=1,
            indexer_name="Internet Archive",
            title="Super Mario World (USA).zip",
            url="https://archive.org/download/item/Super%20Mario%20World.zip",
            filename="Super Mario World (USA).zip",
            size=12,
        )

    def test_download_streams_to_the_platform_folder(self):
        class FakeResponse:
            headers: ClassVar = {"Content-Length": "12"}

            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return None

            def read(self, _size):
                if getattr(self, "_done", False):
                    return b""
                self._done = True
                return b"rom-content!"

        with patch(
            "apps.indexers.downloads.platform_library_path",
            return_value=self.directory,
        ), patch(
            "apps.indexers.downloads.urlopen", return_value=FakeResponse()
        ):
            path = download_release(self.game, self.release)

        self.assertEqual(path.read_bytes(), b"rom-content!")
        self.assertFalse(Path(str(path) + ".part").exists())

    def test_start_download_creates_a_job_and_marks_the_game(self):
        with patch(
            "apps.core.tasks.ensure_cover_worker"
        ), patch("apps.core.tasks._worker_wakeup.set"):
            job, started = start_game_download(
                self.game, self.release, user=None
            )

        self.assertTrue(started)
        self.assertEqual(job.kind, BackgroundJob.Kind.DOWNLOAD)
        self.assertEqual(job.data["game_id"], self.game.pk)
        self.assertEqual(job.data["release"]["url"], self.release.url)
        self.game.refresh_from_db()
        self.assertEqual(self.game.status, Game.Status.DOWNLOADING)

    @patch("apps.library.services.scan_root")
    @patch("apps.library.services.ensure_platform_root")
    @patch(
        "apps.indexers.downloads.download_release",
        return_value=Path("/tmp/Super Mario World (USA).sfc"),
    )
    def test_download_job_downloads_and_rescans(
        self, download, ensure_root, scan
    ):
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DOWNLOAD,
            platform=self.platform,
            status=BackgroundJob.Status.QUEUED,
            message="Waiting…",
            data={
                "game_id": self.game.pk,
                "release": self.release.as_dict(),
            },
        )

        _run_game_download(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertIn("Downloaded", job.message)
        download.assert_called_once()
        ensure_root.assert_called_once_with(self.platform)
        scan.assert_called_once()


class IndexerViewsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret"
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_create_indexer_redirects_to_the_list(self):
        response = self.client.post(
            reverse("indexers:add"),
            {
                "name": "Myrient",
                "protocol": Indexer.Protocol.DIRECT,
                "implementation": Indexer.Implementation.MYRIENT,
                "base_url": "https://myrient.example/",
                "api_key": "",
                "categories": "[]",
                "enabled": "on",
                "priority": "1",
            },
        )

        self.assertRedirects(response, reverse("indexers:list"))
        self.assertTrue(Indexer.objects.filter(name="Myrient").exists())

    @patch("apps.indexers.views.import_indexers")
    def test_prowlarr_import_view_calls_the_importer(self, importer):
        importer.return_value = {"created": 2, "updated": 1, "total": 3}

        response = self.client.post(
            reverse("indexers:prowlarr_import"),
            {
                "base_url": "http://prowlarr:9696/",
                "api_key": "secret",
            },
        )

        self.assertRedirects(response, reverse("indexers:list"))
        importer.assert_called_once_with(
            "http://prowlarr:9696", "secret"
        )

    def test_update_indexer_redirects_to_the_list(self):
        indexer = Indexer.objects.create(
            name="Myrient",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.MYRIENT,
            base_url="https://old.example/",
        )

        response = self.client.post(
            reverse("indexers:edit", args=[indexer.pk]),
            {
                "name": "Myrient",
                "protocol": Indexer.Protocol.DIRECT,
                "implementation": Indexer.Implementation.MYRIENT,
                "base_url": "https://new.example/",
                "api_key": "",
                "categories": "[]",
                "enabled": "on",
                "priority": "1",
            },
        )

        self.assertRedirects(response, reverse("indexers:list"))
        indexer.refresh_from_db()
        self.assertEqual(indexer.base_url, "https://new.example/")
