import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

BASE_DIR = Path(__file__).resolve().parents[2]


class DeploymentSettingsTests(SimpleTestCase):
    """The real process must refuse insecure defaults outside DEBUG."""

    def _check(self, secret):
        with tempfile.TemporaryDirectory() as data_dir:
            env = os.environ.copy()
            env.update(
                {
                    "DJANGO_DEBUG": "false",
                    "DJANGO_SECRET_KEY": secret,
                    "DJANGO_ALLOWED_HOSTS": "localhost",
                    "PRESERVARR_DATA_DIR": data_dir,
                    "PRESERVARR_CACHE_DIR": str(
                        Path(data_dir) / "cache"
                    ),
                }
            )
            return subprocess.run(
                [sys.executable, "manage.py", "check"],
                cwd=BASE_DIR,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

    def test_placeholder_secret_fails_outside_debug(self):
        result = self._check("change-me-in-production")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY", result.stderr)

    def test_real_secret_passes_check(self):
        result = self._check(
            "ci-only-secret-key-0123456789abcdef0123456789"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no issues", result.stdout)
