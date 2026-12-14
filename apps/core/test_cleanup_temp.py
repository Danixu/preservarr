import io
import os
import shutil
import tempfile
import time
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase


class CleanupTempCommandTests(SimpleTestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="preservarr-cleanup-test-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.old_tmp = self.base / "tmp123abc"
        self.fresh_tmp = self.base / "tmpfresh"
        self.old_other = self.base / "preservarr-dats"
        for path in (self.old_tmp, self.fresh_tmp, self.old_other):
            path.mkdir()
        old_time = time.time() - 48 * 3600
        for path in (self.old_tmp, self.old_other):
            os.utime(path, (old_time, old_time))

    def test_dry_run_lists_without_deleting(self):
        out = io.StringIO()
        call_command(
            "cleanup_temp",
            path=str(self.base),
            older_than=24,
            dry_run=True,
            stdout=out,
        )

        self.assertIn(str(self.old_tmp), out.getvalue())
        self.assertTrue(self.old_tmp.exists())
        self.assertNotIn(str(self.fresh_tmp), out.getvalue())

    def test_deletes_only_stale_matching_directories(self):
        call_command(
            "cleanup_temp",
            path=str(self.base),
            older_than=24,
            stdout=io.StringIO(),
        )

        self.assertFalse(self.old_tmp.exists())
        self.assertTrue(self.fresh_tmp.exists())
        self.assertTrue(self.old_other.exists())
