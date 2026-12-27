import tempfile
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.core.models import BackgroundJob
from apps.core.tasks import (
    _run_game_download,
    _run_indexer_search,
    _run_platform_auto_search,
    start_game_download,
    start_torrent_download,
)
from apps.dats.models import DatFile, DatGame
from apps.games.models import Game
from apps.indexers.auto import choose_best_release, score_release
from apps.indexers.downloads import download_release
from apps.indexers.models import Indexer
from apps.indexers.platforms import platform_match
from apps.indexers.prowlarr import import_indexers
from apps.indexers.services import (
    IndexerError,
    Release,
    expected_size,
    search_archive_org,
    search_html,
    search_indexer,
    search_minerva,
    search_prowlarr,
    search_releases,
    search_rss,
    search_torznab,
)
from apps.platforms.models import Platform


class FolderImportViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="import-user", password="secret"
        )
        self.client.force_login(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    @patch("apps.indexers.views.resume_background_workers")
    @patch("apps.indexers.views.start_folder_import")
    def test_import_view_queues_and_shows_progress(self, start, resume):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            message="Finished.",
            data={},
        )
        start.return_value = job

        response = self.client.post(
            reverse("importer:index"),
            {"path": self.tmp.name},
        )

        self.assertRedirects(
            response,
            f"{reverse('importer:index')}?job={job.pk}",
            fetch_redirect_response=False,
        )
        start.assert_called_once_with(
            self.tmp.name, self.user, mode="copy"
        )
        resume.assert_called_once_with()
        page = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )
        self.assertContains(page, "data-import-live")
        self.assertContains(page, "data-import-submit")

    @patch("apps.indexers.views.resume_background_workers")
    @patch("apps.indexers.views.start_folder_import")
    def test_import_view_passes_the_selected_mode(self, start, resume):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            data={},
        )
        start.return_value = job

        response = self.client.post(
            reverse("importer:index"),
            {"path": self.tmp.name, "mode": "hardlink"},
        )

        self.assertRedirects(
            response,
            f"{reverse('importer:index')}?job={job.pk}",
            fetch_redirect_response=False,
        )
        start.assert_called_once_with(
            self.tmp.name, self.user, mode="hardlink"
        )
        resume.assert_called_once_with()

    @patch("apps.indexers.views.resume_background_workers")
    @patch("apps.indexers.views.start_folder_import")
    def test_running_import_recovers_the_queue_before_refusing(
        self, start, resume
    ):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            data={},
        )

        response = self.client.post(
            reverse("importer:index"),
            {"path": self.tmp.name},
        )

        self.assertRedirects(
            response,
            f"{reverse('importer:index')}?job={job.pk}",
            fetch_redirect_response=False,
        )
        resume.assert_called_once_with()
        start.assert_not_called()

    def test_completed_import_progress_is_only_shown_from_history(self):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            message="Finished.",
            data={},
        )

        response = self.client.get(reverse("importer:index"))

        self.assertNotContains(response, "Import progress")
        self.assertContains(response, f"?job={job.pk}")

        response = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )

        self.assertContains(response, "Import progress")

    def test_failed_import_reason_is_visible_in_history_and_progress(self):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.ERROR,
            message="The job timed out after 24 hours without finishing.",
            data={},
        )

        history = self.client.get(reverse("importer:index"))
        self.assertContains(
            history, "The job timed out after 24 hours without finishing."
        )

        detail = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )
        self.assertContains(detail, "data-import-error")
        self.assertContains(
            detail, "The job timed out after 24 hours without finishing."
        )

    def test_active_import_progress_is_shown_without_a_job_link(self):
        from apps.core.models import BackgroundJob

        BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            message="Importing…",
            data={},
        )

        response = self.client.get(reverse("importer:index"))

        self.assertContains(response, "Import progress")

    def _filter_job(self):
        from apps.core.models import BackgroundJob, ImportItem

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            message="Finished.",
            data={},
        )
        for name, game, platform, status, message in (
            (
                "mario.zip",
                "Super Mario World",
                "snes",
                ImportItem.Status.IMPORTED,
                "",
            ),
            (
                "sonic.zip",
                "Sonic the Hedgehog",
                "genesis",
                ImportItem.Status.FAILED,
                "CRC mismatch",
            ),
            (
                "zelda.zip",
                "The Legend of Zelda",
                "snes",
                ImportItem.Status.SKIPPED,
                "",
            ),
        ):
            ImportItem.objects.create(
                job=job,
                path=f"/incoming/{name}",
                file_name=name,
                game=game,
                platform=platform,
                status=status,
                message=message,
                processed=status != ImportItem.Status.FAILED,
            )
        return job

    def test_filters_import_results_by_name(self):
        job = self._filter_job()

        response = self.client.get(
            reverse("importer:index"), {"job": job.pk, "q": "mario"}
        )

        self.assertContains(response, "mario.zip")
        self.assertNotContains(response, "sonic.zip")
        self.assertNotContains(response, "zelda.zip")

    def test_filters_import_results_by_status_and_platform(self):
        job = self._filter_job()

        response = self.client.get(
            reverse("importer:index"),
            {"job": job.pk, "status": "failed"},
        )
        self.assertContains(response, "sonic.zip")
        self.assertNotContains(response, "mario.zip")

        response = self.client.get(
            reverse("importer:index"),
            {"job": job.pk, "platform": "snes"},
        )
        self.assertContains(response, "mario.zip")
        self.assertContains(response, "zelda.zip")
        self.assertNotContains(response, "sonic.zip")

    def test_unmatched_files_are_listed(self):
        from apps.core.models import BackgroundJob, ImportItem

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            message="Importing…",
            data={},
        )
        ImportItem.objects.create(
            job=job,
            path="/incoming/unknown.nes",
            file_name="unknown.nes",
            status=ImportItem.Status.UNMATCHED,
            message="No DAT match",
            processed=True,
        )

        response = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )
        self.assertContains(response, "unknown.nes")
        payload = self.client.get(
            reverse("importer:status", args=[job.pk])
        ).json()
        self.assertEqual(payload["item_count"], 1)
        self.assertEqual(payload["items"][0]["status"], "unmatched")

    def test_status_endpoint_applies_the_same_filters(self):
        job = self._filter_job()

        response = self.client.get(
            reverse("importer:status", args=[job.pk]),
            {"q": "zelda", "status": "skipped", "platform": "snes"},
        )

        data = response.json()
        self.assertEqual(data["item_count"], 1)
        self.assertEqual(data["items"][0]["file"], "zelda.zip")

    def test_filters_import_results_by_destination_and_new_actions(self):
        from apps.core.models import BackgroundJob, ImportItem

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            message="Finished.",
            data={},
        )
        ImportItem.objects.create(
            job=job,
            path="/incoming/mario.zip",
            destination="/library/snes/mario.zip",
            file_name="mario.zip",
            game="Super Mario World",
            platform="snes",
            status=ImportItem.Status.MOVED,
            processed=True,
        )
        response = self.client.get(
            reverse("importer:index"),
            {"job": job.pk, "q": "library/snes"},
        )
        self.assertContains(response, "mario.zip")
        payload = self.client.get(
            reverse("importer:status", args=[job.pk]),
            {"status": "moved"},
        ).json()
        self.assertEqual(payload["item_count"], 1)
        self.assertEqual(
            payload["items"][0]["destination"], "/library/snes/mario.zip"
        )

    def test_progress_counter_and_summary_counters_are_separate(self):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            message="Importing…",
            progress_current=7,
            progress_total=12,
            data={"imported": 2, "duplicates": 5},
        )

        detail = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )
        self.assertContains(
            detail, '<p class="muted" data-import-progress>', html=False
        )
        self.assertContains(detail, "7 of 12")

        payload = self.client.get(
            reverse("importer:status", args=[job.pk])
        ).json()
        self.assertEqual(payload["current"], 7)
        self.assertEqual(payload["total"], 12)

    def test_status_payload_and_history_expose_summary_counters(self):
        from apps.core.models import BackgroundJob

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            message="Importing…",
            data={
                "imported": 2,
                "skipped": 1,
                "duplicates": 5,
                "unmatched": 4,
                "failed": 1,
                "auto_completed": 3,
            },
        )

        payload = self.client.get(
            reverse("importer:status", args=[job.pk])
        ).json()
        self.assertEqual(
            payload["counts"],
            {
                "ready": 0,
                "imported": 2,
                "skipped": 1,
                "duplicates": 5,
                "unmatched": 4,
                "failed": 1,
                "auto_completed": 3,
            },
        )
        detail = self.client.get(
            reverse("importer:index"), {"job": job.pk}
        )
        self.assertContains(detail, 'data-import-count="duplicates"')
        self.assertContains(detail, 'data-import-count="auto_completed"')

        history = self.client.get(reverse("importer:index"))
        self.assertContains(history, "Duplicates")
        self.assertContains(history, "Auto-completed")

    def test_stored_import_items_are_filtered_and_paginated_in_the_database(self):
        from apps.core.models import ImportItem

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            user=self.user,
            status=BackgroundJob.Status.SUCCESS,
            message="Finished.",
            data={},
        )
        ImportItem.objects.create(
            job=job,
            path="/incoming/mario.zip",
            file_name="mario.zip",
            game="Super Mario World",
            platform="snes",
            status=ImportItem.Status.IMPORTED,
            processed=True,
        )
        ImportItem.objects.create(
            job=job,
            path="/incoming/sonic.zip",
            file_name="sonic.zip",
            game="Sonic the Hedgehog",
            platform="genesis",
            status=ImportItem.Status.FAILED,
            message="CRC mismatch",
            processed=False,
        )

        response = self.client.get(
            reverse("importer:index"),
            {"job": job.pk, "status": "failed"},
        )
        self.assertContains(response, "sonic.zip")
        self.assertNotContains(response, "mario.zip")
        payload = self.client.get(
            reverse("importer:status", args=[job.pk]),
            {"q": "mario"},
        ).json()
        self.assertEqual(payload["item_count"], 1)
        self.assertEqual(payload["items"][0]["file"], "mario.zip")
        self.assertTrue(payload["items"][0]["processed"])


class FolderBrowseViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="browse-user", password="secret"
        )
        self.client.force_login(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "roms").mkdir()
        (self.root / "manuals").mkdir()
        (self.root / "game.zip").write_bytes(b"rom")
        self.settings = override_settings(
            PRESERVARR_IMPORT_PATH=str(self.root),
            PRESERVARR_LIBRARY_PATH="",
        )
        self.settings.enable()
        self.addCleanup(self.settings.disable)

    def test_lists_only_subdirectories_inside_the_allowed_root(self):
        response = self.client.get(
            reverse("importer:browse"), {"path": str(self.root)}
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        names = [entry["name"] for entry in data["directories"]]
        self.assertEqual(names, ["manuals", "roms"])
        self.assertNotIn("game.zip", names)
        self.assertEqual(data["path"], str(self.root.resolve()))
        self.assertIsNone(data["parent"])

    def test_uses_the_import_folder_when_no_path_is_given(self):
        response = self.client.get(reverse("importer:browse"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["path"], str(self.root.resolve())
        )

    def test_returns_the_parent_for_a_subfolder(self):
        child = self.root / "roms"

        response = self.client.get(
            reverse("importer:browse"), {"path": str(child)}
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["parent"], str(self.root.resolve()))
        self.assertEqual(
            [crumb["name"] for crumb in data["breadcrumbs"]],
            [self.root.name, "roms"],
        )

    def test_rejects_a_folder_outside_the_allowed_roots(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)

        response = self.client.get(
            reverse("importer:browse"), {"path": outside.name}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_does_not_follow_a_symlink_outside_the_allowed_roots(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        link = self.root / "escaping-link"
        try:
            link.symlink_to(outside.name, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks are not available on this platform")

        response = self.client.get(
            reverse("importer:browse"), {"path": str(self.root)}
        )

        names = [entry["name"] for entry in response.json()["directories"]]
        self.assertNotIn("escaping-link", names)

    def test_importer_page_renders_the_folder_picker(self):
        response = self.client.get(reverse("importer:index"))

        self.assertContains(response, "data-folder-browse")
        self.assertContains(response, "data-folder-modal")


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
            size=2097152,
        )
        self.game = Game.objects.create(
            title="Super Mario World", platform=self.platform
        )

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
        self.assertEqual(
            releases[0].info_url, "https://archive.org/details/smw-item"
        )

    def test_archive_org_accepts_archive_names_with_rom_extension(self):
        archive = Indexer.objects.create(
            name="Double extension archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )

        def fake_json(url):
            if "advancedsearch" in url:
                return {"response": {"docs": [{"identifier": "smw-item"}]}}
            return {
                "files": [
                    {
                        "name": "Super Mario World (USA).sfc.zip",
                        "size": "524288",
                    }
                ]
            }

        with patch("apps.indexers.services._fetch_json", side_effect=fake_json):
            releases = search_archive_org(archive, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(
            releases[0].filename, "Super Mario World (USA).sfc.zip"
        )

    def test_search_filters_implausible_sizes(self):
        archive = Indexer.objects.create(
            name="Size archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        huge = Release(
            indexer_id=archive.pk,
            indexer_name=archive.name,
            title="Super Mario World (USA).bin",
            url="https://archive.org/download/item/huge.bin",
            filename="Super Mario World (USA).bin",
            size=400 * 1024 * 1024,
        )
        valid = Release(
            indexer_id=archive.pk,
            indexer_name=archive.name,
            title="Super Mario World (USA).zip",
            url="https://archive.org/download/item/game.zip",
            filename="Super Mario World (USA).zip",
            size=1024 * 1024,
        )
        with patch(
            "apps.indexers.services.search_archive_org",
            return_value=[huge, valid],
        ):
            releases = search_indexer(archive, self.game)

        self.assertEqual(releases, [valid])

    def test_search_ignores_headerless_releases(self):
        archive = Indexer.objects.create(
            name="Headerless archive",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        release = Release(
            indexer_id=archive.pk,
            indexer_name=archive.name,
            title="Super Mario World (USA).zip",
            url="https://archive.org/download/item/game.zip",
            filename="Super Mario World (USA).zip",
            size=1024 * 1024,
            source_path=(
                "No-Intro/Nintendo - Super Nintendo Entertainment System "
                "(Headerless)/Super Mario World (USA).zip"
            ),
        )
        with patch(
            "apps.indexers.services.search_archive_org",
            return_value=[release],
        ):
            releases = search_indexer(archive, self.game)

        self.assertEqual(releases, [])

    def test_auto_selection_prefers_matching_console_path(self):
        correct = Release(
            indexer_id=1,
            indexer_name="MiNERVA",
            title="Super Mario World (USA).zip",
            url="magnet:?xt=urn:btih:aaaa",
            filename="Super Mario World (USA).zip",
            size=1024 * 1024,
            source_path=(
                "No-Intro/Nintendo - Super Nintendo Entertainment System/"
                "Super Mario World (USA).zip"
            ),
        )
        wrong = Release(
            indexer_id=1,
            indexer_name="MiNERVA",
            title="Super Mario World (USA).zip",
            url="magnet:?xt=urn:btih:bbbb",
            filename="Super Mario World (USA).zip",
            size=1024 * 1024,
            source_path=(
                "No-Intro/Nintendo - Game Boy/"
                "Super Mario World (USA).zip"
            ),
        )

        self.assertGreater(
            score_release(self.game, correct),
            score_release(self.game, wrong),
        )
        self.assertEqual(
            choose_best_release(self.game, [wrong, correct]), correct
        )

    def test_auto_selection_never_grabs_a_wrong_console(self):
        wrong = Release(
            indexer_id=1,
            indexer_name="MiNERVA",
            title="Super Mario World (USA).zip",
            url="magnet:?xt=urn:btih:bbbb",
            filename="Super Mario World (USA).zip",
            size=1024 * 1024,
            source_path=(
                "No-Intro/Nintendo - Game Boy/"
                "Super Mario World (USA).zip"
            ),
        )

        self.assertIsNone(choose_best_release(self.game, [wrong]))

    def test_console_tags_in_the_title_are_detected(self):
        correct = Release(
            indexer_id=1,
            indexer_name="Tracker",
            title="Super Mario World (SNES)",
            url="magnet:?xt=urn:btih:aaaa",
            filename="Super Mario World.zip",
        )
        wrong = Release(
            indexer_id=1,
            indexer_name="Tracker",
            title="Super Mario World (Genesis)",
            url="magnet:?xt=urn:btih:bbbb",
            filename="Super Mario World.zip",
        )

        self.assertEqual(platform_match(self.game, correct), 1)
        self.assertEqual(platform_match(self.game, wrong), -1)

    def test_expected_size_uses_the_median_and_edition_prefix(self):
        for region, size in (
            ("USA", 2 * 1024**2),
            ("Europe", 2 * 1024**2),
            ("Japan", 2 * 1024**2),
        ):
            DatGame.objects.create(
                dat=self.dat,
                name=f"Super Mario World ({region})",
                size=size,
            )
        self.assertEqual(expected_size(self.game), 2 * 1024**2)

        edition = Game.objects.create(
            title="Super Mario World (Retro-Bit Generations)",
            platform=self.platform,
        )
        DatGame.objects.create(
            dat=self.dat,
            name="Super Mario World (USA) (Retro-Bit Generations)",
            size=1024**2,
        )
        self.assertEqual(expected_size(edition), 1024**2)

    def test_torznab_search_parses_torrent_releases(self):
        indexer = Indexer.objects.create(
            name="Torznab",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.TORZNAB,
            base_url="https://tracker.example",
            api_key="secret",
            categories=[1000],
        )
        feed = """<?xml version="1.0"?>
        <rss xmlns:torznab="http://torznab.com/schemas/2015/feed">
          <channel>
            <item>
              <title>Super Mario World (USA)</title>
              <comments>https://tracker.example/details/1</comments>
              <enclosure url="https://tracker.example/download/1.torrent"
                         length="1234" type="application/x-bittorrent"/>
              <torznab:attr name="magneturl"
                            value="magnet:?xt=urn:btih:abcdef"/>
            </item>
          </channel>
        </rss>"""
        with patch(
            "apps.indexers.services._fetch_text", return_value=feed
        ) as fetch:
            releases = search_torznab(indexer, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].url, "magnet:?xt=urn:btih:abcdef")
        self.assertEqual(releases[0].size, 1234)
        self.assertIn("t=search", fetch.call_args.args[0])
        self.assertIn("cat=1000", fetch.call_args.args[0])

    def test_rss_search_filters_items_by_game_title(self):
        indexer = Indexer.objects.create(
            name="RSS",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.RSS,
            base_url="https://tracker.example/rss",
        )
        feed = """<?xml version="1.0"?>
        <rss xmlns:torznab="http://torznab.com/schemas/2015/feed">
          <channel>
            <item>
              <title>Super Mario World (USA)</title>
              <torznab:attr name="magneturl"
                            value="magnet:?xt=urn:btih:abcdef"/>
            </item>
            <item>
              <title>Zelda no Densetsu</title>
              <torznab:attr name="magneturl"
                            value="magnet:?xt=urn:btih:fedcba"/>
            </item>
          </channel>
        </rss>"""
        with patch("apps.indexers.services._fetch_text", return_value=feed):
            releases = search_rss(indexer, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].title, "Super Mario World (USA)")

    def test_html_scraper_extracts_configured_fields(self):
        indexer = Indexer.objects.create(
            name="HTML indexer",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.HTML,
            base_url="https://example.com/",
            html_search_url="/search?q={query}",
            html_result_selector="div.result",
            html_title_selector="a.title",
            html_link_selector="a.title",
            html_size_selector="span.size",
        )
        page = """
        <div class="result">
          <a class="title" href="/download/rom.zip">
            Super Mario World (USA).zip
          </a>
          <span class="size">1.5 MB</span>
        </div>
        <div class="result">
          <a class="title" href="/download/other.zip">Other Game.zip</a>
          <span class="size">2 GB</span>
        </div>
        """
        with patch(
            "apps.indexers.services._fetch_text", return_value=page
        ) as fetch:
            releases = search_html(indexer, self.game)

        self.assertEqual(len(releases), 2)
        release = releases[0]
        self.assertEqual(release.title, "Super Mario World (USA).zip")
        self.assertEqual(
            release.url, "https://example.com/download/rom.zip"
        )
        self.assertEqual(release.filename, "rom.zip")
        self.assertEqual(release.size, 1572864)
        self.assertEqual(release.protocol, Indexer.Protocol.DIRECT)
        self.assertIn("q=Super+Mario+World", fetch.call_args.args[0])

    def test_html_scraper_requires_a_query_placeholder(self):
        indexer = Indexer.objects.create(
            name="Broken HTML indexer",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.HTML,
            base_url="https://example.com/",
            html_search_url="/search",
            html_result_selector="div.result",
        )

        with self.assertRaises(IndexerError):
            search_html(indexer, self.game)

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
                "size": 524288,
            },
            {
                "id": 2,
                "full_path": "./TOSEC/Other/Super Mario World 2.zip",
                "magnet": "magnet:?xt=urn:btih:def456",
            },
        ]
        with (
            patch("apps.indexers.services._minerva_consoles", return_value=()),
            patch("apps.indexers.services._minerva_details", return_value={}),
            patch("apps.indexers.services._fetch_json", return_value=payload),
        ):
            releases = search_minerva(minerva, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].protocol, Indexer.Protocol.TORRENT)
        self.assertEqual(releases[0].filename, "Super Mario World (USA).zip")
        self.assertEqual(releases[0].size, 524288)
        self.assertTrue(releases[0].url.startswith("magnet:"))
        self.assertEqual(
            releases[0].info_url, "https://minerva-archive.org/rom?id=1"
        )
        self.assertEqual(
            releases[0].source_path,
            "No-Intro/Nintendo - Super Nintendo Entertainment "
            "System/Super Mario World (USA).zip",
        )

    def test_minerva_retries_after_a_404(self):
        minerva = Indexer.objects.create(
            name="MiNERVA retry",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        payload = [
            {
                "full_path": (
                    "./No-Intro/Nintendo - Super Nintendo Entertainment "
                    "System/Super Mario World (USA).zip"
                ),
                "magnet": "magnet:?xt=urn:btih:abc123",
            }
        ]
        with (
            patch("apps.indexers.services._minerva_consoles", return_value=()),
            patch("apps.indexers.services._minerva_details", return_value={}),
            patch(
                "apps.indexers.services._fetch_json",
                side_effect=[IndexerError("HTTP 404 on test"), payload],
            ),
        ):
            releases = search_minerva(minerva, self.game)

        self.assertEqual(len(releases), 1)

    def test_minerva_uses_console_and_size_filters(self):
        minerva = Indexer.objects.create(
            name="MiNERVA filters",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        with (
            patch(
                "apps.indexers.services._minerva_consoles",
                return_value=("Super Nintendo Entertainment System",),
            ),
            patch(
                "apps.indexers.services._fetch_json", return_value=[]
            ) as fetch,
        ):
            search_minerva(minerva, self.game)

        url = str(fetch.call_args.args[0])
        self.assertIn(
            "console=Super+Nintendo+Entertainment+System", url
        )
        self.assertIn("max_size=", url)

    def test_minerva_details_reject_wrong_console_and_size(self):
        minerva = Indexer.objects.create(
            name="MiNERVA details",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        payload = [
            {
                "id": 1,
                "full_path": "./Unknown/Super Mario World (USA).zip",
                "magnet": "magnet:?xt=urn:btih:wrong",
            },
            {
                "id": 2,
                "full_path": "./Unknown/Super Mario World (USA).zip",
                "magnet": "magnet:?xt=urn:btih:right",
            },
        ]

        def details(_base, rom_id):
            if rom_id == 1:
                return {"console": "Sony PlayStation", "size": 600 * 1024**2}
            return {
                "console": "Super Nintendo Entertainment System",
                "size": 2 * 1024**2,
            }

        with (
            patch("apps.indexers.services._minerva_consoles", return_value=()),
            patch(
                "apps.indexers.services._fetch_json", return_value=payload
            ),
            patch(
                "apps.indexers.services._minerva_details",
                side_effect=details,
            ),
        ):
            releases = search_minerva(minerva, self.game)

        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0].url, "magnet:?xt=urn:btih:right")
        self.assertEqual(releases[0].platform, "Super Nintendo Entertainment System")
        self.assertEqual(releases[0].size, 2 * 1024**2)

    def test_minerva_host_is_not_confused_with_archive_org(self):
        Indexer.objects.create(
            name="MiNERVA routing",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )

        with patch(
            "apps.indexers.services._fetch_json", return_value=[]
        ) as fetch:
            _releases, errors = search_releases(self.game)

        urls = [str(call.args[0]) for call in fetch.call_args_list]
        search_urls = [url for url in urls if "/v1/api/rom/search" in url]
        self.assertTrue(search_urls)
        self.assertTrue(
            all("/v1/api/rom/" in url for url in urls)
        )
        self.assertFalse(any("advancedsearch" in url for url in urls))
        self.assertEqual(errors, [])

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

    @patch("apps.indexers.services.search_indexer")
    def test_indexer_search_job_saves_partial_results(self, search):
        indexer = Indexer.objects.create(
            name="Search indexer",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://archive.org/",
        )
        search.return_value = [
            Release(
                indexer_id=indexer.pk,
                indexer_name=indexer.name,
                title="Super Mario World (USA).sfc",
                url="https://archive.org/download/item/game.sfc",
                filename="Super Mario World (USA).sfc",
                size=1024,
            )
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            status=BackgroundJob.Status.QUEUED,
            data={
                "game_id": self.game.pk,
                "indexers": [{"id": indexer.pk, "name": indexer.name}],
            },
        )

        _run_indexer_search(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(len(job.data["releases"]), 1)
        self.assertEqual(job.data["statuses"][str(indexer.pk)], "done")
        self.assertEqual(job.progress_current, 1)

    @patch("apps.indexers.services.search_indexer")
    def test_indexer_search_shows_unknown_console_after_matches(self, search):
        indexer = Indexer.objects.create(
            name="Ordering indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        unknown = Release(
            indexer_id=indexer.pk,
            indexer_name=indexer.name,
            title="Super Mario World (Unknown).zip",
            url="magnet:?xt=urn:btih:unknown",
            filename="Super Mario World (Unknown).zip",
            size=1024,
        )
        correct = Release(
            indexer_id=indexer.pk,
            indexer_name=indexer.name,
            title="Super Mario World (USA).zip",
            url="magnet:?xt=urn:btih:correct",
            filename="Super Mario World (USA).zip",
            size=1024,
            source_path=(
                "No-Intro/Nintendo - Super Nintendo Entertainment System/"
                "Super Mario World (USA).zip"
            ),
        )
        search.return_value = [unknown, correct]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            status=BackgroundJob.Status.QUEUED,
            data={
                "game_id": self.game.pk,
                "indexers": [{"id": indexer.pk, "name": indexer.name}],
            },
        )

        _run_indexer_search(job.pk)

        job.refresh_from_db()
        filenames = [
            release["filename"] for release in job.data["releases"]
        ]
        self.assertEqual(
            filenames,
            ["Super Mario World (USA).zip", "Super Mario World (Unknown).zip"],
        )


    @patch("apps.indexers.auto.queue_release_download", return_value=(None, "torrent_new"))
    @patch("apps.indexers.services.search_indexer")
    def test_auto_search_job_grabs_the_best_release(self, search, grab):
        indexer = Indexer.objects.create(
            name="Auto game indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        search.return_value = [
            Release(
                indexer_id=1,
                indexer_name="Test",
                title="Super Mario World (USA).zip",
                url="magnet:?xt=urn:btih:abc",
                filename="Super Mario World (USA).zip",
                source_path=(
                    "No-Intro/Nintendo - Super Nintendo Entertainment "
                    "System/Super Mario World (USA).zip"
                ),
            )
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            user=None,
            status=BackgroundJob.Status.QUEUED,
            data={
                "game_id": self.game.pk,
                "auto": True,
                "indexers": [{"id": indexer.pk, "name": "Test"}],
            },
        )

        _run_indexer_search(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(
            job.data["auto_selected"], "Super Mario World (USA).zip"
        )
        grab.assert_called_once()

    @patch("apps.indexers.auto.queue_release_download", return_value=(None, "torrent_new"))
    @patch("apps.indexers.services.search_indexer")
    def test_platform_auto_search_processes_missing_games(self, search, grab):
        Indexer.objects.create(
            name="Auto indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        search.return_value = [
            Release(
                indexer_id=1,
                indexer_name="Test",
                title="Super Mario World (USA).zip",
                url="magnet:?xt=urn:btih:abc",
                filename="Super Mario World (USA).zip",
            )
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.AUTO_SEARCH,
            platform=self.platform,
            user=None,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_platform_auto_search(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.data["counts"]["grabbed"], 1)
        grab.assert_called_once()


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

    def test_download_streams_to_the_staging_folder(self):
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
            "apps.indexers.downloads.urlopen", return_value=FakeResponse()
        ):
            path = download_release(
                self.game, self.release, destination=self.directory
            )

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

    def test_start_torrent_download_creates_selective_job(self):
        from apps.downloadclients.models import DownloadClient, DownloadItem

        client = DownloadClient.objects.create(
            name="qBittorrent", host="localhost", port=8080
        )
        release = Release(
            indexer_id=1,
            indexer_name="MiNERVA",
            title="Super Mario World (USA).zip",
            url="magnet:?xt=urn:btih:ABCDEF",
            filename="Super Mario World (USA).zip",
            protocol=Indexer.Protocol.TORRENT,
        )
        with patch(
            "apps.core.tasks.ensure_cover_worker"
        ), patch("apps.core.tasks._worker_wakeup.set"):
            job, item = start_torrent_download(
                self.game, release, client, None
            )

        self.assertEqual(job.data["mode"], "torrent")
        self.assertEqual(job.data["item_id"], item.pk)
        item.refresh_from_db()
        self.assertEqual(item.external_id, "abcdef")
        self.assertEqual(item.target_file, "Super Mario World (USA).zip")
        self.assertEqual(item.status, DownloadItem.Status.QUEUED)
        self.assertFalse(item.prepared)

    @patch("apps.library.importing.import_source")
    @patch(
        "apps.indexers.downloads.download_release",
        return_value=Path("/tmp/Super Mario World (USA).sfc"),
    )
    def test_download_job_downloads_and_imports(self, download, import_source):
        from types import SimpleNamespace

        import_source.return_value = SimpleNamespace(
            written=[Path("/tmp/Super Mario World (USA).chd")],
            errors=[],
        )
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
        self.assertIn("Downloaded and imported", job.message)
        download.assert_called_once()
        import_source.assert_called_once()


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
                "name": "Archive test",
                "protocol": Indexer.Protocol.DIRECT,
                "implementation": Indexer.Implementation.ARCHIVE_ORG,
                "base_url": "https://archive.org/",
                "api_key": "",
                "categories": "[]",
                "enabled": "on",
                "priority": "1",
            },
        )

        self.assertRedirects(response, reverse("indexers:list"))
        self.assertTrue(
            Indexer.objects.filter(name="Archive test").exists()
        )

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
            name="Archive test",
            protocol=Indexer.Protocol.DIRECT,
            implementation=Indexer.Implementation.ARCHIVE_ORG,
            base_url="https://old.example/",
        )

        response = self.client.post(
            reverse("indexers:edit", args=[indexer.pk]),
            {
                "name": "Archive test",
                "protocol": Indexer.Protocol.DIRECT,
                "implementation": Indexer.Implementation.ARCHIVE_ORG,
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


class MultiPartReleaseTests(TestCase):
    def setUp(self):
        from apps.library.models import GameFile, RootFolder

        self.platform = Platform.objects.create(
            name="Multi-part SNES", extensions=".sfc,.zip"
        )
        dat = DatFile.objects.create(
            platform=self.platform, name="Multi-part DAT", is_primary=True
        )
        DatGame.objects.create(
            dat=dat,
            name="Multi Game (USA) (Disc 1)",
            rom_name="Multi Game (USA) (Disc 1).bin",
            crc="11111111",
            region="USA",
        )
        DatGame.objects.create(
            dat=dat,
            name="Multi Game (USA) (Disc 2)",
            rom_name="Multi Game (USA) (Disc 2).bin",
            crc="22222222",
            region="USA",
        )
        self.game = Game.objects.create(
            title="Multi Game",
            platform=self.platform,
            region=Game.Region.USA,
            status=Game.Status.OWNED,
        )
        self.root = RootFolder.objects.create(
            path="/tmp/multi-part-release-tests",
            platform=self.platform,
        )
        GameFile.objects.create(
            root=self.root,
            game=self.game,
            relative_path="Multi Game (USA) (Disc 1).bin",
            file_name="Multi Game (USA) (Disc 1).bin",
            extension=".bin",
        )

    def _release(self, title):
        return Release(
            indexer_id=1,
            indexer_name="Test",
            title=title,
            url="https://example.com/releases/" + title.replace(" ", "%20"),
            filename=title,
        )

    def test_verify_release_allows_missing_disc_and_blocks_owned_disc(self):
        from apps.indexers.auto import verify_release

        self.assertEqual(
            verify_release(
                self.game, self._release("Multi Game (USA) (Disc 2).zip")
            ).status,
            "direct",
        )
        self.assertEqual(
            verify_release(
                self.game, self._release("Multi Game (USA) (Disc 1).zip")
            ).status,
            "already",
        )

    def test_choose_best_release_selects_the_missing_part(self):
        releases = [
            self._release("Multi Game (USA) (Disc 1).zip"),
            self._release("Multi Game (USA) (Disc 2).zip"),
        ]

        best = choose_best_release(self.game, releases)

        self.assertIsNotNone(best)
        self.assertIn("Disc 2", best.title)

    def test_side_b_can_be_downloaded_when_side_a_is_owned(self):
        from apps.dats.models import DatGame
        from apps.library.models import GameFile, RootFolder

        platform = Platform.objects.create(
            name="Side B SNES", extensions=".tap,.zip"
        )
        dat = DatFile.objects.create(
            platform=platform, name="Side B DAT", is_primary=True
        )
        for side, crc in (("Side A", "AAAA1111"), ("Side B", "BBBB2222")):
            DatGame.objects.create(
                dat=dat,
                name=f"Tape Game (Spain) (Tape 1 of 2 {side})",
                rom_name=f"Tape Game (Spain) (Tape 1 of 2 {side}).tap",
                crc=crc,
                region="Spain",
            )
        game = Game.objects.create(
            title="Tape Game (Spain) (Tape 1 of 2 Side A)",
            platform=platform,
            region=Game.Region.SPAIN,
            status=Game.Status.OWNED,
        )
        root = RootFolder.objects.create(
            path="/tmp/side-b-release-tests", platform=platform
        )
        GameFile.objects.create(
            root=root,
            game=game,
            relative_path="Tape Game (Spain) (Tape 1 of 2 Side A).tap",
            file_name="Tape Game (Spain) (Tape 1 of 2 Side A).tap",
            extension=".tap",
        )
        releases = [
            self._release("Tape Game (Spain) (Tape 1 of 2 Side A).zip"),
            self._release("Tape Game (Spain) (Tape 1 of 2 Side B).zip"),
        ]

        best = choose_best_release(game, releases)

        self.assertIsNotNone(best)
        self.assertIn("Side B", best.title)

    @patch("apps.indexers.auto.queue_release_download", return_value=(None, "direct"))
    @patch("apps.indexers.services.search_indexer")
    def test_platform_auto_search_searches_owned_incomplete_games(
        self, search, queue
    ):
        Indexer.objects.create(
            name="Multi-part indexer",
            protocol=Indexer.Protocol.TORRENT,
            implementation=Indexer.Implementation.MINERVA,
            base_url="https://minerva-archive.org/",
        )
        search.return_value = [
            self._release("Multi Game (USA) (Disc 2).zip")
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.AUTO_SEARCH,
            platform=self.platform,
            user=None,
            status=BackgroundJob.Status.QUEUED,
        )

        _run_platform_auto_search(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args[0].pk, self.game.pk)
