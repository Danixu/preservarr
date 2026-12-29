from datetime import timedelta
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.core.models import (
    AppSetting,
    BackgroundJob,
    Notification,
    ScheduledTask,
    UserProfile,
)
from apps.core.scheduler import run_due_tasks


class AuthenticatedTestCase(TestCase):
    """Base class for views protected by the login middleware."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tester", password="secret", is_staff=True
        )
        self.client.force_login(self.user)


class DatabaseConnectionReleaseTests(SimpleTestCase):
    def test_release_connection_closes_a_fresh_connection(self):
        from apps.core import db

        fake = Mock(in_atomic_block=False)
        with patch.object(db, "connection", fake):
            db.release_connection()

        fake.close.assert_called_once_with()

    def test_release_connection_skips_an_active_atomic_block(self):
        from apps.core import db

        fake = Mock(in_atomic_block=True)
        with patch.object(db, "connection", fake):
            db.release_connection()

        fake.close.assert_not_called()


class DatabasePoolConfigTests(SimpleTestCase):
    @patch.dict(
        "os.environ",
        {
            "PRESERVARR_DATABASE_URL": (
                "postgresql://user:pass@db:5432/preservarr?sslmode=require"
            ),
            "PRESERVARR_DB_POOL": "true",
            "PRESERVARR_DB_POOL_MIN_SIZE": "2",
            "PRESERVARR_DB_POOL_MAX_SIZE": "6",
            "PRESERVARR_DB_POOL_TIMEOUT": "12.5",
            "PRESERVARR_DB_POOL_MAX_IDLE": "120",
            "PRESERVARR_DB_POOL_MAX_LIFETIME": "600",
            "PRESERVARR_DB_CONN_MAX_AGE": "60",
        },
    )
    def test_postgres_pool_is_enabled_by_default(self):
        from preservarr.settings import _database_config

        config = _database_config()

        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["CONN_MAX_AGE"], 0)
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")
        self.assertEqual(
            config["OPTIONS"]["pool"],
            {
                "min_size": 2,
                "max_size": 6,
                "timeout": 12.5,
                "max_idle": 120.0,
                "max_lifetime": 600.0,
            },
        )

    @patch.dict(
        "os.environ",
        {
            "PRESERVARR_DATABASE_URL": (
                "postgresql://user:pass@db:5432/preservarr?pool=true"
            ),
            "PRESERVARR_DB_POOL": "false",
            "PRESERVARR_DB_CONN_MAX_AGE": "45",
        },
    )
    def test_postgres_pool_can_be_disabled(self):
        from preservarr.settings import _database_config

        config = _database_config()

        self.assertEqual(config["CONN_MAX_AGE"], 45)
        self.assertNotIn("pool", config["OPTIONS"])

    def test_django_backend_accepts_the_pool_options(self):
        import copy

        from django.db import connection
        from django.db.backends.postgresql.base import DatabaseWrapper

        settings_dict = copy.deepcopy(connection.settings_dict)
        settings_dict.update(
            {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "preservarr",
                "USER": "user",
                "PASSWORD": "pass",
                "HOST": "db",
                "PORT": "5432",
                "OPTIONS": {
                    "pool": {
                        "min_size": 1,
                        "max_size": 2,
                        "timeout": 5,
                        "max_idle": 300,
                        "max_lifetime": 3600,
                    },
                },
                "CONN_MAX_AGE": 0,
            }
        )
        wrapper = DatabaseWrapper(settings_dict, alias="pool_config_test")
        try:
            pool = wrapper.pool
            self.assertIsNotNone(pool)
            self.assertEqual(pool.min_size, 1)
            self.assertEqual(pool.max_size, 2)
            self.assertEqual(pool.timeout, 5)
        finally:
            wrapper.close_pool()


class AppSettingCacheTests(TestCase):
    def test_get_solo_is_cached_within_a_request_scope(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from apps.core.app_setting_cache import (
            disable_app_setting_cache,
            enable_app_setting_cache,
        )
        from apps.core.models import AppSetting

        AppSetting.get_solo()
        token = enable_app_setting_cache()
        try:
            with CaptureQueriesContext(connection) as queries:
                first = AppSetting.get_solo()
                second = AppSetting.get_solo()
        finally:
            disable_app_setting_cache(token)

        self.assertIs(first, second)
        self.assertEqual(len(queries), 1)

    def test_saving_settings_invalidates_the_request_cache(self):
        from apps.core.app_setting_cache import (
            disable_app_setting_cache,
            enable_app_setting_cache,
        )
        from apps.core.models import AppSetting

        token = enable_app_setting_cache()
        try:
            settings_obj = AppSetting.get_solo()
            settings_obj.instance_name = "Cached name"
            settings_obj.save(update_fields=["instance_name"])

            refreshed = AppSetting.get_solo()
        finally:
            disable_app_setting_cache(token)

        self.assertEqual(refreshed.instance_name, "Cached name")


class BootstrapAdminTests(TestCase):
    def test_default_admin_is_created_after_migrations(self):
        self.assertTrue(
            get_user_model().objects.filter(username="admin", is_superuser=True).exists()
        )


class LoginPersistenceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="login-user", password="secret"
        )

    def test_remember_me_is_checked_by_default(self):
        response = self.client.get(reverse("core:login"))

        self.assertContains(response, "Keep me signed in")
        self.assertContains(
            response,
            'name="remember_me"',
        )
        self.assertContains(response, "checked")

    def test_remember_me_keeps_the_session_cookie(self):
        response = self.client.post(
            reverse("core:login"),
            {
                "username": "login-user",
                "password": "secret",
                "remember_me": "on",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertGreater(self.client.session.get_expiry_age(), 0)

    def test_unchecked_remember_me_expires_with_the_browser(self):
        response = self.client.post(
            reverse("core:login"),
            {"username": "login-user", "password": "secret"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session.get("_session_expiry"), 0)


class DashboardTests(AuthenticatedTestCase):
    def test_dashboard_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(
            response, f"{reverse('core:login')}?next={reverse('core:home')}"
        )

    def test_dashboard_renders(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Preservarr")

    def test_dashboard_recent_games_are_paginated_and_sources_removed(self):
        from apps.games.models import Game
        from apps.platforms.models import Platform

        platform = Platform.objects.create(name="Dashboard Test")
        for index in range(120):
            Game.objects.create(
                title=f"Recent Game {index:03d}", platform=platform
            )

        response = self.client.get(reverse("core:home"))

        self.assertEqual(len(response.context["recent_games"]), 5)
        self.assertEqual(
            response.context["recent_games_page"].paginator.count, 100
        )
        self.assertEqual(
            response.context["recent_games_page"].paginator.num_pages, 20
        )
        self.assertContains(response, 'class="panel-pager"')
        self.assertNotContains(response, "<h2>Sources</h2>")
        self.assertEqual(
            response.context["recent_games"][0].title, "Recent Game 119"
        )

    def test_health_endpoint(self):
        response = self.client.get(reverse("core:health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertTrue(response.json()["database"])

    def test_live_stats_returns_sidebar_and_dashboard_counts(self):
        from apps.downloadclients.models import DownloadClient, DownloadItem
        from apps.games.models import Game
        from apps.library.models import GameFile, RootFolder
        from apps.platforms.models import Platform

        platform = Platform.objects.create(name="Live Stats")
        Game.objects.create(
            title="Owned Game",
            platform=platform,
            status=Game.Status.OWNED,
        )
        Game.objects.create(
            title="Missing Game",
            platform=platform,
            status=Game.Status.MISSING,
            monitored=True,
        )
        root = RootFolder.objects.create(path="/tmp/live-stats")
        GameFile.objects.create(
            root=root,
            relative_path="unmatched.rom",
            file_name="unmatched.rom",
        )
        GameFile.objects.create(
            root=root,
            relative_path="ignored.rom",
            file_name="ignored.rom",
            ignored=True,
        )
        client = DownloadClient.objects.create(
            name="Live client", host="localhost", port=8080
        )
        DownloadItem.objects.create(
            client=client, title="Active", status=DownloadItem.Status.QUEUED
        )
        DownloadItem.objects.create(
            client=client,
            title="Finished",
            status=DownloadItem.Status.COMPLETED,
        )

        response = self.client.get(
            reverse("core:live_stats"), {"dashboard": "1"}
        )

        payload = response.json()
        self.assertEqual(payload["unmatched_files_count"], 1)
        self.assertEqual(payload["queue_active_count"], 1)
        dashboard = payload["dashboard"]
        self.assertEqual(dashboard["game_count"], 2)
        self.assertEqual(dashboard["owned_count"], 1)
        self.assertEqual(dashboard["monitored_missing_count"], 1)
        self.assertEqual(dashboard["statuses"]["owned"], 1)
        self.assertEqual(dashboard["statuses"]["monitored"], 1)
        self.assertEqual(dashboard["file_count"], 2)
        self.assertIn("Owned Game", dashboard["recent_games_html"])
        self.assertIn("last_scan_html", dashboard)

    @override_settings(
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "live-stats-default",
            },
            "catalogue": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "live-stats-catalogue",
            },
        }
    )
    def test_live_stats_skips_dashboard_payload_when_revision_matches(self):
        first = self.client.get(
            reverse("core:live_stats"), {"dashboard": "1"}
        ).json()
        self.assertIn("revision", first)
        self.assertIn("dashboard", first)

        second = self.client.get(
            reverse("core:live_stats"),
            {"dashboard": "1", "revision": first["revision"]},
        ).json()

        self.assertNotIn("dashboard", second)
        self.assertEqual(second["revision"], first["revision"])

    def test_dashboard_exposes_live_update_targets(self):
        response = self.client.get(reverse("core:home"))

        self.assertContains(response, "data-live-stats-url")
        self.assertContains(response, "data-dashboard-live")
        self.assertContains(response, 'data-live-stat="game_count"')
        self.assertContains(response, "data-unmatched-count")
        self.assertContains(response, "data-queue-count")
        self.assertContains(response, 'data-live-panel="recent-games"')
        self.assertContains(response, 'data-live-panel="recent-history"')
        self.assertContains(response, 'data-live-panel="root-folders"')
        self.assertContains(response, 'data-live-panel="last-scan"')


class LanguageTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        settings_obj = AppSetting.get_solo()
        settings_obj.language = "es"
        settings_obj.save(update_fields=["language"])

    def test_server_default_language_translates_html(self):
        response = self.client.get(reverse("core:home"))

        self.assertContains(response, "Juegos")
        self.assertContains(response, "Ajustes")
        with translation.override("es"):
            self.assertEqual(_("Delete"), "Eliminar")
            self.assertEqual(
                _("Searching %(game)s…") % {"game": "Super Mario World"},
                "Buscando Super Mario World…",
            )

    def test_settings_page_is_translated(self):
        response = self.client.get(reverse("core:settings"))

        self.assertContains(response, "Nombre de la instancia")
        self.assertContains(response, "Modo de solo lectura")
        self.assertContains(response, "Origen de metadatos")
        self.assertContains(response, "URL base")
        self.assertNotContains(response, ">Instance name<")

    def test_javascript_catalog_is_translated(self):
        response = self.client.get(reverse("core:javascript-catalog"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eliminar")
        self.assertContains(response, "No hay archivos que renombrar")

    def test_notification_snapshot_translates_dynamic_text(self):
        from apps.platforms.models import Platform

        platform = Platform.objects.create(name="NES")
        with translation.override("es"):
            Notification.objects.create(
                user=self.user,
                title=_("Automatic search finished: %(platform)s")
                % {"platform": "NES"},
                message=_(
                    "Automatic search finished: %(grabbed)s queued, "
                    "%(queued)s already queued, %(missing)s without results, "
                    "%(errors)s errors."
                )
                % {
                    "grabbed": 10,
                    "queued": 2,
                    "missing": 3,
                    "errors": 0,
                },
            )
            BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.DOWNLOAD,
                platform=platform,
                user=self.user,
                status=BackgroundJob.Status.RUNNING,
                message=_("Processing downloads… %(index)s/%(total)s")
                % {"index": 4, "total": 10},
            )

        payload = self.client.get(
            reverse("core:notifications_poll")
        ).json()

        self.assertEqual(
            payload["latest"]["title"],
            "Búsqueda automática finalizada: NES",
        )
        self.assertIn("10 en cola", payload["latest"]["message"])
        self.assertEqual(
            payload["jobs"][0]["label"], "Descarga de juego: NES"
        )
        self.assertIn(
            "Procesando descargas… 4/10",
            payload["jobs"][0]["detail"],
        )

    def test_header_language_switch_overrides_server_default(self):
        response = self.client.post(
            reverse("core:set_language"),
            {"language": "en", "next": reverse("core:home")},
        )

        self.assertRedirects(response, reverse("core:home"))
        self.assertEqual(
            self.client.session["preservarr_language"], "en"
        )
        self.assertEqual(
            UserProfile.objects.get(user=self.user).language, "en"
        )
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, "Games")

    def test_profile_can_clear_personal_language(self):
        UserProfile.objects.create(user=self.user, language="en")

        response = self.client.post(
            reverse("core:profile"), {"language": ""}
        )

        self.assertRedirects(response, reverse("core:profile"))
        self.assertEqual(
            UserProfile.objects.get(user=self.user).language, ""
        )
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, "Juegos")


class SettingsTests(AuthenticatedTestCase):
    def test_settings_page_renders(self):
        response = self.client.get(reverse("core:settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recompress ZIP archives on add")
        self.assertFalse(AppSetting.get_solo().recompress_zip_on_add)
        self.assertContains(response, "IGDB client ID")
        self.assertContains(response, "igdb_client_secret")
        self.assertContains(response, "TheGamesDB API key")
        self.assertContains(response, "thegamesdb_api_key")
        self.assertContains(response, "MobyGames API key")
        self.assertContains(response, "mobygames_api_key")
        self.assertContains(response, "RomM URL")
        self.assertContains(response, "romm_api_key")
        self.assertContains(response, "romm_library_path")
        self.assertContains(response, "Metadata source")
        self.assertContains(response, "Provider credentials")
        self.assertContains(response, "RomM integration")
        self.assertNotContains(response, "data-romm-config")
        self.assertContains(response, "data-igdb-config")

    @override_settings(DEBUG=False)
    def test_demo_metadata_option_is_hidden_when_debug_is_off(self):
        response = self.client.get(reverse("core:settings"))

        choices = dict(
            response.context["form"].fields["metadata_provider"].choices
        )
        self.assertNotIn("demo", choices)
        self.assertNotContains(response, 'value="demo"')

    @override_settings(DEBUG=True)
    def test_demo_metadata_option_is_available_with_debug(self):
        response = self.client.get(reverse("core:settings"))

        choices = dict(
            response.context["form"].fields["metadata_provider"].choices
        )
        self.assertIn("demo", choices)
        self.assertContains(response, 'value="demo"')

    @override_settings(DEBUG=False)
    def test_demo_provider_cannot_be_saved_when_debug_is_off(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "metadata_provider": "demo",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("metadata_provider", response.context["form"].errors)
        self.assertNotEqual(
            AppSetting.get_solo().metadata_provider, "demo"
        )

    def test_settings_update(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "My Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "light",
                "log_level": "debug",
                "rename_files": "on",
            },
        )
        self.assertRedirects(response, reverse("core:settings"))
        settings_obj = AppSetting.get_solo()
        self.assertEqual(settings_obj.instance_name, "My Preservarr")
        self.assertEqual(settings_obj.theme, "light")
        self.assertTrue(settings_obj.rename_files)

    def test_settings_save_recompress_zip_on_add(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "recompress_zip_on_add": "on",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        self.assertTrue(AppSetting.get_solo().recompress_zip_on_add)

    def test_settings_save_igdb_credentials(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "My Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "metadata_provider": "igdb",
                "metadata_language": "en",
                "igdb_client_id": "client-id",
                "igdb_client_secret": "client-secret",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        settings_obj = AppSetting.get_solo()
        self.assertEqual(settings_obj.metadata_provider, "igdb")
        self.assertEqual(settings_obj.igdb_client_id, "client-id")
        self.assertEqual(settings_obj.igdb_client_secret, "client-secret")

    def test_settings_save_thegamesdb_api_key(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "My Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "metadata_provider": "thegamesdb",
                "metadata_language": "en",
                "thegamesdb_api_key": "tgdb-key",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        settings_obj = AppSetting.get_solo()
        self.assertEqual(settings_obj.metadata_provider, "thegamesdb")
        self.assertEqual(settings_obj.thegamesdb_api_key, "tgdb-key")

    def test_settings_save_mobygames_api_key(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "My Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "metadata_provider": "mobygames",
                "metadata_language": "en",
                "mobygames_api_key": "moby-key",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        settings_obj = AppSetting.get_solo()
        self.assertEqual(settings_obj.metadata_provider, "mobygames")
        self.assertEqual(settings_obj.mobygames_api_key, "moby-key")

    @patch(
        "apps.games.metadata.test_metadata_provider",
        return_value="Connected to RomM (2 platforms).",
    )
    def test_settings_can_test_the_metadata_provider(self, test_provider):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "_test_metadata": "1",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        test_provider.assert_called_once()

    def test_singleton_is_always_pk_one(self):
        first = AppSetting.get_solo()
        second = AppSetting.get_solo()
        self.assertEqual(first.pk, 1)
        self.assertEqual(second.pk, 1)
        self.assertEqual(AppSetting.objects.count(), 1)


class RegionPrioritySettingsTests(AuthenticatedTestCase):
    def test_region_order_is_saved(self):
        response = self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "regions_order": "spain,europe,usa",
            },
        )
        self.assertRedirects(response, reverse("core:settings"))
        self.assertEqual(
            AppSetting.get_solo().one_game_one_rom_regions,
            ["spain", "europe", "usa"],
        )

    @patch("apps.games.metadata.screen_scraper_configured", return_value=True)
    @patch("apps.core.tasks.start_metadata_update")
    def test_language_change_queues_metadata_refresh(
        self, start_metadata, configured
    ):
        from apps.platforms.models import Platform

        start_metadata.return_value = (None, True)
        Platform.objects.filter(slug="snes").update(managed=True)

        self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "one_game_one_rom_enabled": "on",
                "metadata_language": "es",
            },
        )

        start_metadata.assert_called()
        self.assertEqual(AppSetting.get_solo().metadata_language, "es")

    def test_region_change_queues_catalogue_filter_job(self):
        from apps.core.models import BackgroundJob

        self.client.post(
            reverse("core:settings"),
            {
                "instance_name": "Preservarr",
                "url_base": "",
                "library_path": "/tmp/preservarr-library",
                "language": "en",
                "theme": "dark",
                "log_level": "info",
                "regions_order": "japan,usa",
            },
        )

        job = BackgroundJob.objects.get(
            kind=BackgroundJob.Kind.CATALOGUE_FILTER,
            platform__isnull=True,
        )
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sse-default",
        },
        "live": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "sse-live",
        },
    }
)
class SSESnapshotCacheTests(TestCase):
    def test_snapshot_builder_runs_once_within_the_cache_window(self):
        from django.core.cache import caches

        from apps.core.sse import cached_snapshot

        caches["live"].clear()
        calls = []

        def build():
            calls.append(1)
            return {"value": 1}

        first = cached_snapshot(("test", "snapshot"), build, timeout=10)
        second = cached_snapshot(("test", "snapshot"), build, timeout=10)

        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)


class BackgroundJobRecoveryTests(TestCase):
    def test_running_job_is_requeued_after_a_restart(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import recover_orphaned_jobs
        from apps.platforms.models import Platform

        platform = Platform.objects.get(slug="snes")
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.COVERS,
            platform=platform,
            status=BackgroundJob.Status.RUNNING,
            progress_current=5,
            progress_total=10,
            started_at=timezone.now(),
        )

        self.assertEqual(recover_orphaned_jobs(), 1)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(job.progress_current, 5)
        self.assertEqual(job.progress_total, 10)
        self.assertIsNotNone(job.started_at)
        self.assertIn("Resuming", job.message)

    def test_stale_queued_job_is_closed_instead_of_blocking(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import recover_orphaned_jobs

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
        )
        BackgroundJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=25)
        )

        recover_orphaned_jobs()

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn("timed out after 24 hours", job.message)

    def test_import_job_gets_the_longer_default_timeout(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import recover_orphaned_jobs

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
        )
        BackgroundJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=8)
        )

        self.assertEqual(recover_orphaned_jobs(), 0)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)

    @override_settings(PRESERVARR_IMPORT_TIMEOUT_HOURS=48)
    def test_import_timeout_is_configurable(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import recover_orphaned_jobs

        kept = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
        )
        expired = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.QUEUED,
        )
        BackgroundJob.objects.filter(pk=kept.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=30)
        )
        BackgroundJob.objects.filter(pk=expired.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=49)
        )

        recover_orphaned_jobs()

        kept.refresh_from_db()
        expired.refresh_from_db()
        self.assertEqual(kept.status, BackgroundJob.Status.QUEUED)
        self.assertEqual(expired.status, BackgroundJob.Status.ERROR)
        self.assertIn("timed out after 48 hours", expired.message)

    def test_non_import_jobs_keep_the_general_stale_limit(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import recover_orphaned_jobs

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SCAN,
            status=BackgroundJob.Status.QUEUED,
        )
        BackgroundJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=7)
        )

        recover_orphaned_jobs()

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn("timed out after 6 hours", job.message)

    @patch("apps.dats.sync.sync_platform_dat")
    def test_dat_sync_resumes_processed_platforms(self, sync_platform):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_dat_sync
        from apps.platforms.models import Platform

        Platform.objects.update(managed=False)
        first = Platform.objects.create(
            name="Resume Platform A", slug="resume-platform-a", managed=True
        )
        second = Platform.objects.create(
            name="Resume Platform B", slug="resume-platform-b", managed=True
        )
        sync_platform.return_value = {"status": "unchanged"}
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DAT_SYNC,
            status=BackgroundJob.Status.RUNNING,
            data={"done_ids": [first.pk], "counts": {"updated": 1}},
        )

        _run_dat_sync(job.pk)

        sync_platform.assert_called_once()
        args, kwargs = sync_platform.call_args
        self.assertEqual(args, (second,))
        self.assertIn("should_cancel", kwargs)
        job.refresh_from_db()
        self.assertEqual(
            job.data["done_ids"], [first.pk, second.pk]
        )
        self.assertEqual(job.data["counts"]["updated"], 1)
        self.assertEqual(job.data["counts"]["unchanged"], 1)
        self.assertEqual(job.progress_current, 2)
        self.assertEqual(job.progress_total, 2)

    def test_resume_starts_the_queue_and_recovers_orphans(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import resume_background_workers

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.RUNNING,
            started_at=timezone.now() - timezone.timedelta(hours=1),
        )

        with patch("apps.core.tasks.ensure_cover_worker") as ensure, patch(
            "apps.core.tasks._worker_wakeup.set"
        ) as wakeup:
            requeued = resume_background_workers()

        ensure.assert_called_once_with()
        wakeup.assert_called_once_with()
        self.assertEqual(requeued, 1)
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.QUEUED)


class FolderImportStallTests(TransactionTestCase):
    def test_progress_tracker_writes_current_file_message(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import ProgressTracker

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.RUNNING,
        )
        tracker = ProgressTracker(job.pk)
        tracker.set_message("Processing /share/file.zip…")
        tracker.flush()

        job.refresh_from_db()
        self.assertEqual(job.message, "Processing /share/file.zip…")

    def test_progress_tracker_flushes_live_counts_in_job_data(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import ProgressTracker

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.RUNNING,
            data={"path": "/incoming"},
        )
        tracker = ProgressTracker(job.pk)
        tracker.set_data(job.data)
        tracker.update_data(imported=2, duplicates=3)
        tracker.flush()

        job.refresh_from_db()
        self.assertEqual(job.data["path"], "/incoming")
        self.assertEqual(job.data["imported"], 2)
        self.assertEqual(job.data["duplicates"], 3)

    def test_folder_import_activity_prevents_false_stall(self):
        import tempfile
        import time

        from apps.core.tasks import _run_folder_import

        with tempfile.TemporaryDirectory() as tmp:
            job = BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.IMPORT,
                status=BackgroundJob.Status.QUEUED,
                data={"path": tmp, "mode": "copy"},
            )

            def slow_conversion_import(
                path,
                progress=None,
                cancel_check=None,
                on_item=None,
                **kwargs,
            ):
                progress.set_message("Processing /share/ps2.iso…")
                for _index in range(8):
                    time.sleep(0.08)
                    progress.touch()
                return {
                    "checked": 1,
                    "imported": 1,
                    "skipped": 0,
                    "unmatched": 0,
                    "failed": 0,
                    "ready": 0,
                    "duplicates": 0,
                    "error": None,
                    "errors": [],
                    "warnings": [],
                    "playlists": [],
                    "dry_run": False,
                }

            with override_settings(
                PRESERVARR_IMPORT_STALL_SECONDS=0.25
            ), patch(
                "apps.library.folder_import.import_folder",
                side_effect=slow_conversion_import,
            ):
                _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertIn("Imported 1 files", job.message)

    def test_stalled_folder_import_reports_current_file(self):
        import tempfile
        import time

        from apps.core.tasks import _run_folder_import

        with tempfile.TemporaryDirectory() as tmp:
            job = BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.IMPORT,
                status=BackgroundJob.Status.QUEUED,
                data={"path": tmp, "mode": "copy"},
            )

            def fake_import(
                path,
                progress=None,
                cancel_check=None,
                on_item=None,
                **kwargs,
            ):
                progress.set_message("Processing /share/stuck.zip…")
                time.sleep(0.8)
                return {
                    "checked": 0,
                    "imported": 0,
                    "skipped": 0,
                    "unmatched": 0,
                    "failed": 0,
                    "ready": 0,
                    "duplicates": 0,
                    "error": None,
                    "errors": [],
                    "warnings": [],
                    "playlists": [],
                    "dry_run": False,
                }

            with override_settings(
                PRESERVARR_IMPORT_STALL_SECONDS=0.2
            ), patch(
                "apps.library.folder_import.import_folder",
                side_effect=fake_import,
            ):
                _run_folder_import(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.ERROR)
        self.assertIn("stopped responding", job.message)
        self.assertIn("/share/stuck.zip", job.message)


class TorrentBatchTests(TestCase):
    def setUp(self):
        from apps.downloadclients.models import DownloadClient, DownloadItem
        from apps.games.models import Game
        from apps.platforms.models import Platform

        self.user = get_user_model().objects.create_user(
            username="batch-user", password="secret"
        )
        self.platform = Platform.objects.create(name="Batch SNES")
        self.client_obj = DownloadClient.objects.create(
            name="Batch qBittorrent", host="localhost", port=8080
        )
        self.games = []
        self.items = []
        for index in range(2):
            game = Game.objects.create(
                title=f"Batch Game {index}", platform=self.platform
            )
            self.games.append(game)
            self.items.append(
                DownloadItem.objects.create(
                    client=self.client_obj,
                    game=game,
                    title=f"Batch Game {index}.zip",
                    external_id=f"{index}" * 40,
                    prepared=False,
                )
            )

    @patch("apps.core.tasks._prepare_torrent_item")
    def test_batch_preparation_uses_one_job_and_one_notification(self, prepare):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import _run_torrent_batch

        entries = [
            {
                "item_id": item.pk,
                "release": {
                    "indexer_id": 1,
                    "indexer_name": "Test",
                    "title": item.title,
                    "url": f"magnet:?xt=urn:btih:{item.external_id}",
                    "filename": item.title,
                },
                "reuse": False,
            }
            for item in self.items
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DOWNLOAD,
            platform=self.platform,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"mode": "torrent_batch", "items": entries},
        )

        _run_torrent_batch(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(
            job.data["counts"],
            {"queued": 2, "downloaded": 0, "pending": 0, "failed": 0},
        )
        self.assertEqual(prepare.call_count, 2)
        self.assertEqual(
            Notification.objects.filter(user=self.user).count(), 1
        )

    @patch("apps.core.tasks._download_direct_item")
    def test_direct_downloads_are_processed_in_the_same_batch(self, download):
        from apps.core.models import BackgroundJob, Notification
        from apps.core.tasks import _run_download_batch

        entries = [
            {
                "mode": "direct",
                "game_id": game.pk,
                "release": {
                    "indexer_id": 1,
                    "indexer_name": "Test",
                    "title": f"{game.title}.zip",
                    "url": f"https://example.test/{game.pk}.zip",
                    "filename": f"{game.title}.zip",
                },
            }
            for game in self.games
        ]
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.DOWNLOAD,
            platform=self.platform,
            user=self.user,
            status=BackgroundJob.Status.QUEUED,
            data={"mode": "download_batch", "items": entries},
        )

        _run_download_batch(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.SUCCESS)
        self.assertEqual(job.data["counts"]["downloaded"], 2)
        self.assertEqual(job.progress_current, 2)
        self.assertEqual(job.progress_total, 2)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(
            Notification.objects.filter(user=self.user).count(), 1
        )

    def test_active_downloads_are_grouped_by_platform(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import active_job_groups

        for index, game in enumerate(self.games):
            BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.DOWNLOAD,
                platform=self.platform,
                user=self.user,
                status=BackgroundJob.Status.RUNNING,
                message=game.title,
                progress_current=index + 1,
                progress_total=4,
            )

        groups = active_job_groups()

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].label, "Game download: Batch SNES")
        self.assertEqual(groups[0].progress_current, 3)
        self.assertEqual(groups[0].progress_total, 8)
        self.assertEqual(groups[0].percent, 38)

    def test_active_job_progress_is_clamped_to_the_total(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import active_job_groups

        BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            platform=self.platform,
            user=self.user,
            status=BackgroundJob.Status.RUNNING,
            progress_current=846,
            progress_total=265,
        )

        groups = active_job_groups()

        self.assertEqual(groups[0].progress_current, 265)
        self.assertEqual(groups[0].progress_total, 265)
        self.assertEqual(groups[0].percent, 100)


class AutoSearchProgressTests(TestCase):
    def test_progress_counts_only_missing_search_targets(self):
        from apps.core.models import BackgroundJob
        from apps.core.tasks import _run_platform_auto_search
        from apps.games.models import Game
        from apps.library.models import GameFile, RootFolder
        from apps.platforms.models import Platform

        user = get_user_model().objects.create_user(
            username="auto-search-user", password="secret"
        )
        platform = Platform.objects.create(
            name="Auto search progress", managed=True
        )
        root = RootFolder.objects.create(
            path="/tmp/auto-search-progress", platform=platform
        )
        for index in range(10):
            owned = Game.objects.create(
                title=f"Owned {index}",
                platform=platform,
                status=Game.Status.OWNED,
            )
            GameFile.objects.create(
                root=root,
                game=owned,
                relative_path=f"Owned {index}.rom",
                file_name=f"Owned {index}.rom",
            )
        for index in range(2):
            Game.objects.create(
                title=f"Missing {index}",
                platform=platform,
                status=Game.Status.MISSING,
                monitored=True,
            )

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.AUTO_SEARCH,
            platform=platform,
            user=user,
            status=BackgroundJob.Status.QUEUED,
            data={},
        )
        _run_platform_auto_search(job.pk)

        job.refresh_from_db()
        self.assertEqual(job.progress_total, 2)
        self.assertEqual(job.progress_current, 2)
        self.assertLessEqual(job.progress_current, job.progress_total)


class JobCancelTests(TestCase):
    def test_cancel_marks_running_job_as_cancelled(self):
        user = get_user_model().objects.create_user(
            username="cancel-user", password="secret"
        )
        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SEARCH,
            user=user,
            status=BackgroundJob.Status.RUNNING,
        )
        browser = self.client
        browser.force_login(user)

        response = browser.post(
            reverse("core:job_cancel"), {"ids": [job.pk]}
        )

        self.assertRedirects(response, reverse("core:notifications"))
        job.refresh_from_db()
        self.assertEqual(job.status, BackgroundJob.Status.CANCELLED)
        self.assertTrue(job.data.get("cancelled"))


class NotificationTests(AuthenticatedTestCase):
    def test_unread_notifications_are_rendered_in_topbar(self):
        from apps.core.models import Notification

        Notification.objects.create(
            user=self.user,
            title="Cover update finished",
            message="2 covers added.",
        )
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, "Cover update finished")
        self.assertContains(response, "notification-badge")
        self.assertEqual(response.context["notifications_unread_count"], 1)

    def test_notification_open_marks_it_read(self):
        from apps.core.models import Notification

        notification = Notification.objects.create(
            user=self.user, title="Hello", url="/settings/"
        )
        response = self.client.get(
            reverse("core:notification_open", args=[notification.pk])
        )
        self.assertRedirects(response, "/settings/")
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_mark_all_notifications_read(self):
        from apps.core.models import Notification

        Notification.objects.create(user=self.user, title="One")
        Notification.objects.create(user=self.user, title="Two")
        response = self.client.post(reverse("core:notifications_read_all"))
        self.assertRedirects(response, reverse("core:notifications"))
        self.assertFalse(
            self.user.notifications.filter(read_at__isnull=True).exists()
        )

    def test_notification_poll_returns_unread_count(self):
        from apps.core.models import Notification

        notification = Notification.objects.create(
            user=self.user, title="Done", message="Finished"
        )
        response = self.client.get(reverse("core:notifications_poll"))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["latest"]["id"], notification.pk)
        self.assertEqual(payload["latest"]["title"], "Done")

    def test_notification_events_stream_snapshots(self):
        response = self.client.get(reverse("core:notifications_events"))

        self.assertEqual(response["Content-Type"], "text/event-stream")
        iterator = iter(response.streaming_content)
        payload = b""
        try:
            for _chunk in range(2):
                payload += next(iterator)
        finally:
            close = getattr(iterator, "close", None)
            if close:
                close()
        self.assertIn(b"event: snapshot", payload)
        self.assertIn(b"count", payload)

    def test_notifications_are_private_to_the_user(self):
        from apps.core.models import Notification

        other = get_user_model().objects.create_user(
            username="other", password="secret"
        )
        Notification.objects.create(user=other, title="Not yours")
        response = self.client.get(reverse("core:notifications"))
        self.assertNotContains(response, "Not yours")


class BackgroundJobPollTests(AuthenticatedTestCase):
    def test_poll_includes_active_job_progress(self):
        from apps.core.models import BackgroundJob
        from apps.platforms.models import Platform

        platform = Platform.objects.get(slug="snes")
        BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.COVERS,
            status=BackgroundJob.Status.RUNNING,
            platform=platform,
            user=self.user,
            progress_current=5,
            progress_total=20,
        )

        response = self.client.get(reverse("core:notifications_poll"))

        payload = response.json()
        self.assertEqual(len(payload["jobs"]), 1)
        self.assertEqual(payload["jobs"][0]["percent"], 25)
        self.assertEqual(payload["jobs"][0]["current"], 5)
        self.assertEqual(payload["jobs"][0]["total"], 20)


class DatabaseConfigTests(TestCase):
    def test_postgres_url_builds_a_postgresql_connection(self):
        import os

        from preservarr.settings import _database_config

        with patch.dict(
            os.environ,
            {
                "PRESERVARR_DATABASE_URL": (
                    "postgresql://user:p%40ss@db.example:5433/library"
                    "?sslmode=require"
                )
            },
            clear=False,
        ):
            config = _database_config()

        self.assertEqual(
            config["ENGINE"], "django.db.backends.postgresql"
        )
        self.assertEqual(config["NAME"], "library")
        self.assertEqual(config["USER"], "user")
        self.assertEqual(config["PASSWORD"], "p@ss")
        self.assertEqual(config["HOST"], "db.example")
        self.assertEqual(config["PORT"], "5433")
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")
        self.assertNotIn("transaction_mode", config["OPTIONS"])

    def test_sqlite_is_the_default_backend(self):
        import os

        from preservarr.settings import _database_config

        with patch.dict(
            os.environ,
            {"PRESERVARR_DATABASE_URL": ""},
            clear=False,
        ):
            config = _database_config()

        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertIn("transaction_mode", config["OPTIONS"])


@skipUnless(connection.vendor == "sqlite", "SQLite-specific settings")
class SQLiteConcurrencySettingsTests(TestCase):
    def test_sqlite_wait_timeout_is_configured(self):
        from django.conf import settings

        options = settings.DATABASES["default"]["OPTIONS"]
        self.assertEqual(options["transaction_mode"], "IMMEDIATE")
        self.assertIn("journal_mode=WAL", options["init_command"])
        self.assertEqual(connection.transaction_mode, "IMMEDIATE")

        with connection.cursor() as cursor:
            cursor.execute("PRAGMA busy_timeout")
            self.assertEqual(
                cursor.fetchone()[0],
                settings.PRESERVARR_SQLITE_TIMEOUT * 1000,
            )

    def test_sqlite_wal_checkpoint_limits_are_configured(self):
        from django.conf import settings

        options = settings.DATABASES["default"]["OPTIONS"]
        self.assertIn("wal_autocheckpoint=", options["init_command"])
        self.assertIn("journal_size_limit=", options["init_command"])
        self.assertIn("cache_size=", options["init_command"])
        self.assertIn("mmap_size=", options["init_command"])

        with connection.cursor() as cursor:
            cursor.execute("PRAGMA wal_autocheckpoint")
            self.assertEqual(
                cursor.fetchone()[0],
                settings.PRESERVARR_SQLITE_WAL_AUTOCHECKPOINT,
            )
            cursor.execute("PRAGMA journal_size_limit")
            self.assertEqual(
                cursor.fetchone()[0],
                settings.PRESERVARR_SQLITE_JOURNAL_SIZE_LIMIT_MB
                * 1024
                * 1024,
            )
            cursor.execute("PRAGMA cache_size")
            self.assertEqual(
                cursor.fetchone()[0],
                -settings.PRESERVARR_SQLITE_CACHE_MB * 1024,
            )
            cursor.execute("PRAGMA mmap_size")
            mmap_row = cursor.fetchone()
            if mmap_row is not None:
                self.assertEqual(
                    mmap_row[0],
                    settings.PRESERVARR_SQLITE_MMAP_MB * 1024 * 1024,
                )


class SchedulerTests(TestCase):
    def setUp(self):
        ScheduledTask.objects.all().delete()

    @patch("apps.core.scheduler._database_is_sqlite", return_value=True)
    def test_defaults_are_staggered(self, database_is_sqlite):
        from apps.core.scheduler import ensure_default_tasks

        tasks = ensure_default_tasks()
        self.assertEqual(len(tasks), 10)
        (
            dat_sync,
            library_scan,
            backup,
            health,
            metrics,
            sqlite_analyze,
            import_history_cleanup,
            temp_cleanup,
            download_history_cleanup,
            integrity,
        ) = tasks
        self.assertEqual(dat_sync.kind, ScheduledTask.Kind.DAT_SYNC)
        self.assertEqual(library_scan.kind, ScheduledTask.Kind.LIBRARY_SCAN)
        self.assertEqual(backup.kind, ScheduledTask.Kind.BACKUP)
        self.assertEqual(health.kind, ScheduledTask.Kind.HEALTH)
        self.assertEqual(metrics.kind, ScheduledTask.Kind.METRICS)
        self.assertEqual(
            sqlite_analyze.kind, ScheduledTask.Kind.SQLITE_ANALYZE
        )
        self.assertEqual(
            import_history_cleanup.kind,
            ScheduledTask.Kind.IMPORT_HISTORY_CLEANUP,
        )
        self.assertEqual(
            temp_cleanup.kind, ScheduledTask.Kind.TEMP_CLEANUP
        )
        self.assertEqual(
            download_history_cleanup.kind,
            ScheduledTask.Kind.DOWNLOAD_HISTORY_CLEANUP,
        )
        self.assertEqual(integrity.kind, ScheduledTask.Kind.INTEGRITY)
        self.assertLess(
            dat_sync.next_run_at, library_scan.next_run_at
        )
        self.assertLess(library_scan.next_run_at, backup.next_run_at)
        self.assertLess(backup.next_run_at, health.next_run_at)
        self.assertLess(health.next_run_at, metrics.next_run_at)
        self.assertLess(metrics.next_run_at, sqlite_analyze.next_run_at)
        self.assertLess(
            sqlite_analyze.next_run_at, import_history_cleanup.next_run_at
        )
        self.assertLess(
            import_history_cleanup.next_run_at, temp_cleanup.next_run_at
        )
        self.assertLess(
            temp_cleanup.next_run_at,
            download_history_cleanup.next_run_at,
        )
        self.assertLess(
            download_history_cleanup.next_run_at, integrity.next_run_at
        )
        self.assertTrue(sqlite_analyze.enabled)
        self.assertEqual(sqlite_analyze.interval_hours, 168)
        self.assertTrue(import_history_cleanup.enabled)
        self.assertEqual(import_history_cleanup.interval_hours, 24)
        self.assertTrue(temp_cleanup.enabled)
        self.assertEqual(temp_cleanup.interval_hours, 24)
        self.assertTrue(download_history_cleanup.enabled)
        self.assertEqual(download_history_cleanup.interval_hours, 24)
        self.assertTrue(integrity.enabled)
        self.assertGreater(
            integrity.next_run_at, timezone.now() + timedelta(days=20)
        )

    @patch("apps.core.tasks.start_library_scan_all")
    @patch("apps.core.tasks.start_dat_sync")
    def test_due_task_is_queued_and_moved_forward(
        self, start_dat_sync, start_library_scan_all
    ):
        start_dat_sync.return_value = (Mock(), True)
        start_library_scan_all.return_value = []
        now = timezone.now()
        task = ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.DAT_SYNC,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        start_dat_sync.assert_called_once_with(None)
        task.refresh_from_db()
        self.assertEqual(task.last_status, ScheduledTask.Status.SUCCESS)
        self.assertIsNotNone(task.last_run_at)
        self.assertEqual(
            task.next_run_at, now + timedelta(hours=24)
        )

    @patch("apps.core.tasks.start_backup")
    def test_backup_task_is_queued(self, start_backup):
        start_backup.return_value = (Mock(), True)
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.BACKUP,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        start_backup.assert_called_once_with(None)

    @patch("apps.core.tasks.start_integrity_scan")
    def test_integrity_task_is_queued(self, start_integrity_scan):
        start_integrity_scan.return_value = (Mock(), True)
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.INTEGRITY,
            enabled=True,
            interval_hours=720,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        start_integrity_scan.assert_called_once_with(None)

    @patch("apps.core.snapshots.record_snapshot")
    def test_metrics_snapshot_task_is_recorded(self, record_snapshot):
        record_snapshot.return_value = Mock(date="2026-12-13")
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.METRICS,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        record_snapshot.assert_called_once_with()

    @patch("apps.core.scheduler._database_is_sqlite", return_value=True)
    @patch("apps.core.scheduler.run_sqlite_analyze")
    def test_sqlite_analyze_task_runs_when_no_jobs_are_active(
        self, run_sqlite_analyze, database_is_sqlite
    ):
        run_sqlite_analyze.return_value = True
        now = timezone.now()
        task = ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.SQLITE_ANALYZE,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        run_sqlite_analyze.assert_called_once_with()
        task.refresh_from_db()
        self.assertEqual(task.last_status, ScheduledTask.Status.SUCCESS)
        self.assertEqual(task.last_message, "SQLite ANALYZE completed.")
        self.assertEqual(task.last_run_at, now)
        self.assertEqual(task.next_run_at, now + timedelta(hours=24))

    @patch("apps.core.scheduler.run_sqlite_analyze")
    def test_sqlite_analyze_task_defers_while_jobs_are_active(
        self, run_sqlite_analyze
    ):
        now = timezone.now()
        BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.SCAN,
            status=BackgroundJob.Status.RUNNING,
        )
        task = ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.SQLITE_ANALYZE,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 0)
        run_sqlite_analyze.assert_not_called()
        task.refresh_from_db()
        self.assertIsNone(task.last_run_at)
        self.assertEqual(task.next_run_at, now + timedelta(minutes=15))
        self.assertIn("Deferred", task.last_message)

    @patch(
        "apps.core.import_history.prune_import_history", return_value=3
    )
    def test_import_history_cleanup_task_prunes_old_entries(
        self, prune_import_history
    ):
        now = timezone.now()
        task = ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.IMPORT_HISTORY_CLEANUP,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        prune_import_history.assert_called_once_with()
        task.refresh_from_db()
        self.assertEqual(task.last_status, ScheduledTask.Status.SUCCESS)
        self.assertEqual(
            task.last_message,
            "Removed 3 expired import history entries.",
        )

    @patch(
        "apps.downloadclients.cleanup.prune_download_history", return_value=2
    )
    def test_download_history_cleanup_task_prunes_old_rows(
        self, prune_download_history
    ):
        now = timezone.now()
        task = ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.DOWNLOAD_HISTORY_CLEANUP,
            enabled=True,
            interval_hours=24,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        prune_download_history.assert_called_once_with()
        task.refresh_from_db()
        self.assertEqual(task.last_status, ScheduledTask.Status.SUCCESS)
        self.assertEqual(
            task.last_message,
            "Removed 2 expired download queue items.",
        )

    def test_temp_cleanup_task_removes_orphaned_import_directories(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            backup_dir = Path(tmp) / "backups"
            data_dir.mkdir()
            backup_dir.mkdir()
            orphan = data_dir / "preservarr-import-old"
            orphan.mkdir()
            other = data_dir / "preservarr-dat-recent"
            other.mkdir()
            now = timezone.now()
            task = ScheduledTask.objects.create(
                kind=ScheduledTask.Kind.TEMP_CLEANUP,
                enabled=True,
                interval_hours=24,
                next_run_at=now - timedelta(minutes=1),
            )

            with override_settings(
                DATA_DIR=data_dir,
                PRESERVARR_BACKUP_DIR=backup_dir,
            ):
                processed = run_due_tasks(now)

            self.assertEqual(processed, 1)
            self.assertFalse(orphan.exists())
            self.assertTrue(other.exists())

        task.refresh_from_db()
        self.assertEqual(task.last_status, ScheduledTask.Status.SUCCESS)
        self.assertEqual(
            task.last_message, "Removed 1 temporary directory."
        )

    def test_temp_cleanup_task_defers_while_import_is_active(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            backup_dir = Path(tmp) / "backups"
            data_dir.mkdir()
            backup_dir.mkdir()
            orphan = data_dir / "preservarr-import-active"
            orphan.mkdir()
            BackgroundJob.objects.create(
                kind=BackgroundJob.Kind.IMPORT,
                status=BackgroundJob.Status.RUNNING,
            )
            now = timezone.now()
            task = ScheduledTask.objects.create(
                kind=ScheduledTask.Kind.TEMP_CLEANUP,
                enabled=True,
                interval_hours=24,
                next_run_at=now - timedelta(minutes=1),
            )

            with override_settings(
                DATA_DIR=data_dir,
                PRESERVARR_BACKUP_DIR=backup_dir,
            ):
                processed = run_due_tasks(now)

            self.assertEqual(processed, 0)
            self.assertTrue(orphan.exists())

        task.refresh_from_db()
        self.assertIsNone(task.last_run_at)
        self.assertEqual(task.next_run_at, now + timedelta(minutes=15))
        self.assertIn("Deferred", task.last_message)

    @patch("apps.core.tasks.start_health_check")
    def test_health_task_is_queued(self, start_health_check):
        start_health_check.return_value = (Mock(), True)
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.HEALTH,
            enabled=True,
            interval_hours=1,
            next_run_at=now - timedelta(minutes=1),
        )

        processed = run_due_tasks(now)

        self.assertEqual(processed, 1)
        start_health_check.assert_called_once_with(None)

    @patch("apps.core.tasks.start_library_scan_all")
    @patch("apps.core.tasks.start_dat_sync")
    def test_future_task_is_not_queued(
        self, start_dat_sync, start_library_scan_all
    ):
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.DAT_SYNC,
            enabled=True,
            interval_hours=24,
            next_run_at=now + timedelta(hours=1),
        )

        self.assertEqual(run_due_tasks(now), 0)
        start_dat_sync.assert_not_called()
        start_library_scan_all.assert_not_called()

    @patch("apps.core.tasks.start_library_scan_all")
    @patch("apps.core.tasks.start_dat_sync")
    def test_disabled_task_is_skipped(
        self, start_dat_sync, start_library_scan_all
    ):
        now = timezone.now()
        ScheduledTask.objects.create(
            kind=ScheduledTask.Kind.DAT_SYNC,
            enabled=False,
            interval_hours=24,
            next_run_at=now - timedelta(hours=1),
        )

        self.assertEqual(run_due_tasks(now), 0)
        start_dat_sync.assert_not_called()


class ImportHistoryTests(TestCase):
    def _item(self, *, status="imported"):
        from apps.core.models import BackgroundJob, ImportItem

        job = BackgroundJob.objects.create(
            kind=BackgroundJob.Kind.IMPORT,
            status=BackgroundJob.Status.SUCCESS,
            data={},
        )
        return ImportItem.objects.create(
            job=job,
            path="/incoming/game.nes",
            destination="/library/game.nes",
            file_name="game.nes",
            game="Game",
            platform="NES",
            status=status,
            processed=True,
        )

    def test_prune_deletes_only_expired_entries(self):
        from apps.core.import_history import prune_import_history

        now = timezone.now()
        old = self._item()
        recent = self._item()
        from apps.core.models import ImportItem

        ImportItem.objects.filter(pk=old.pk).update(
            created_at=now - timedelta(days=91)
        )
        ImportItem.objects.filter(pk=recent.pk).update(
            created_at=now - timedelta(days=30)
        )

        with override_settings(PRESERVARR_IMPORT_HISTORY_DAYS=90):
            removed = prune_import_history(now=now)

        self.assertEqual(removed, 1)
        self.assertFalse(ImportItem.objects.filter(pk=old.pk).exists())
        self.assertTrue(ImportItem.objects.filter(pk=recent.pk).exists())

    @override_settings(PRESERVARR_IMPORT_HISTORY_DAYS=0)
    def test_zero_days_disables_pruning(self):
        from apps.core.import_history import prune_import_history
        from apps.core.models import ImportItem

        old = self._item()
        ImportItem.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=365)
        )

        self.assertEqual(prune_import_history(), 0)
        self.assertTrue(ImportItem.objects.filter(pk=old.pk).exists())

    def test_cleanup_command_supports_dry_run_and_deletes(self):
        import io

        from django.core.management import call_command

        from apps.core.models import ImportItem

        old = self._item()
        ImportItem.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=40)
        )

        output = io.StringIO()
        call_command(
            "cleanup_import_history",
            days=30,
            dry_run=True,
            stdout=output,
        )
        self.assertIn("Would remove 1", output.getvalue())
        self.assertTrue(ImportItem.objects.filter(pk=old.pk).exists())

        output = io.StringIO()
        call_command("cleanup_import_history", days=30, stdout=output)
        self.assertIn("Removed 1", output.getvalue())
        self.assertFalse(ImportItem.objects.filter(pk=old.pk).exists())


class ScheduledTaskSettingsTests(AuthenticatedTestCase):
    def test_settings_page_lists_the_schedule(self):
        response = self.client.get(reverse("core:settings"))

        self.assertContains(response, "Scheduled tasks")
        self.assertContains(response, "DAT update")

    def test_schedule_can_be_updated(self):
        task = ScheduledTask.objects.get(kind=ScheduledTask.Kind.DAT_SYNC)
        response = self.client.post(
            reverse("core:scheduled_tasks"),
            {
                f"enabled_{task.pk}": "on",
                f"interval_{task.pk}": "48",
            },
        )

        self.assertRedirects(response, reverse("core:settings"))
        task.refresh_from_db()
        self.assertTrue(task.enabled)
        self.assertEqual(task.interval_hours, 48)
        self.assertGreater(task.next_run_at, timezone.now())

    def test_disabling_clears_next_run(self):
        task = ScheduledTask.objects.get(kind=ScheduledTask.Kind.DAT_SYNC)
        response = self.client.post(
            reverse("core:scheduled_tasks"),
            {f"interval_{task.pk}": "24"},
        )

        self.assertRedirects(response, reverse("core:settings"))
        task.refresh_from_db()
        self.assertFalse(task.enabled)
        self.assertIsNone(task.next_run_at)


class SpanishCatalogTests(TestCase):
    def test_catalog_has_no_fuzzy_or_untranslated_entries(self):
        import re
        from pathlib import Path

        from django.conf import settings

        path = Path(settings.BASE_DIR) / "locale/es/LC_MESSAGES/django.po"
        content = path.read_text(encoding="utf-8")
        self.assertNotIn("#, fuzzy", content)

        untranslated = []
        for block in re.split(r"\n\n", content):
            if block.lstrip().startswith("#~"):
                continue
            msgid = re.search(r'^msgid "(.*)"', block, re.MULTILINE)
            if not msgid or not msgid.group(1):
                continue
            if re.search(r'^msgstr ""$', block, re.MULTILINE):
                untranslated.append(msgid.group(1))
        self.assertEqual(untranslated, [])
