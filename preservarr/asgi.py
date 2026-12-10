import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "preservarr.settings")

application = get_asgi_application()

# Resume the in-process background queue as soon as the web server starts.
# Without this, a restart leaves queued jobs and interrupted "running" jobs
# waiting for a new job to be enqueued before any worker thread exists.
from apps.core.tasks import resume_background_workers  # noqa: E402

resume_background_workers()
