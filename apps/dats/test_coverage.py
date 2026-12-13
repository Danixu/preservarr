from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.dats.coverage import (
    UNMAPPED_CACHE_KEY,
    coverage_summary,
    get_unmapped_dat_files,
    platform_coverage,
)
from apps.dats.models import DatFile
from apps.platforms.models import Platform


class DatCoverageTests(TestCase):
    def setUp(self):
        cache.delete(UNMAPPED_CACHE_KEY)
        self.platforms = []
        for slug in ("nes", "snes", "gba", "playdate"):
            platform = Platform.objects.get(slug=slug)
            platform.managed = True
            platform.save(update_fields=["managed"])
            self.platforms.append(platform)

    def test_coverage_statuses_and_summary(self):
        now = timezone.now()
        DatFile.objects.create(
            platform=Platform.objects.get(slug="nes"),
            source=DatFile.Source.NO_INTRO,
            entry_count=10,
            checked_at=now,
        )
        DatFile.objects.create(
            platform=Platform.objects.get(slug="snes"),
            source=DatFile.Source.MANUAL,
            entry_count=2,
            checked_at=now,
        )
        DatFile.objects.create(
            platform=Platform.objects.get(slug="gba"),
            source=DatFile.Source.NO_INTRO,
            entry_count=3,
            checked_at=now - timedelta(days=30),
        )

        rows = platform_coverage(self.platforms)
        statuses = {
            row["platform"].slug: row["status"] for row in rows
        }

        self.assertEqual(statuses["nes"], "ready")
        self.assertEqual(statuses["snes"], "manual")
        self.assertEqual(statuses["gba"], "stale")
        self.assertEqual(statuses["playdate"], "no_source")
        summary = coverage_summary(rows)
        self.assertEqual(summary["ready"], 1)
        self.assertEqual(summary["manual"], 1)
        self.assertEqual(summary["stale"], 1)
        self.assertEqual(summary["no_source"], 1)

    @patch("apps.dats.coverage._fetch_tree")
    def test_unmapped_dat_detection_compares_basenames(self, fetch_tree):
        fetch_tree.return_value = {
            "tree": [
                {"path": "dat/Atari - 2600.dat"},
                {"path": "dat/New - Console.dat"},
                {"path": "metadat/genre/Sinclair - ZX 81.dat"},
            ]
        }

        unmapped = get_unmapped_dat_files(refresh=True)

        self.assertEqual(
            [item["name"] for item in unmapped],
            ["New - Console.dat"],
        )

    def test_coverage_page_renders_without_network(self):
        user = get_user_model().objects.create_user(
            username="coverage-user", password="secret", is_staff=True
        )
        self.client.force_login(user)

        response = self.client.get(reverse("platforms:dat_coverage"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DAT coverage")
        self.assertContains(response, "Nintendo Entertainment System")
