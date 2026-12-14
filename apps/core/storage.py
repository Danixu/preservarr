"""Static files storage with minification and hashed filenames."""

from __future__ import annotations

import tempfile

from django.contrib.staticfiles.storage import (
    FileSystemStorage,
    ManifestStaticFilesStorage,
)
from django.core.files.base import ContentFile

try:
    import rcssmin
except ImportError:  # pragma: no cover - optional at development time
    rcssmin = None

try:
    import rjsmin
except ImportError:  # pragma: no cover - optional at development time
    rjsmin = None

MINIFY_FILES = {
    "css/preservarr.css": "css",
    "js/preservarr.js": "js",
}


class MinifyingManifestStaticFilesStorage(ManifestStaticFilesStorage):
    """Minify app assets before hashing them for long-lived caching."""

    manifest_strict = False

    def stored_name(self, name):
        # Development and tests may not have run collectstatic yet. Fall back
        # to the clean filename instead of requiring a manifest entry.
        if not self.hashed_files:
            return name
        return super().stored_name(name)

    def post_process(self, paths, dry_run=False, **options):
        if dry_run:
            yield from super().post_process(
                paths, dry_run=dry_run, **options
            )
            return
        with tempfile.TemporaryDirectory(
            prefix="preservarr-static-"
        ) as temporary:
            temp_storage = FileSystemStorage(location=temporary)
            adjusted = dict(paths)
            for path, kind in MINIFY_FILES.items():
                if path not in adjusted:
                    continue
                storage, source_path = adjusted[path]
                try:
                    with storage.open(source_path) as handle:
                        source = handle.read().decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if kind == "css" and rcssmin is not None:
                    output = rcssmin.cssmin(source)
                elif kind == "js" and rjsmin is not None:
                    output = rjsmin.jsmin(source)
                else:
                    continue
                saved = temp_storage.save(path, ContentFile(output.encode()))
                adjusted[path] = (temp_storage, saved)
            yield from super().post_process(
                adjusted, dry_run=dry_run, **options
            )
