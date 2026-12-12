from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.paginator import Paginator
from django.db import close_old_connections, connection
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import ListView, TemplateView, UpdateView

from apps.core.forms import AppSettingForm, PreservarrAuthenticationForm
from apps.core.middleware import LANGUAGE_SESSION_KEY
from apps.core.mixins import PageMixin
from apps.core.models import (
    ApiKey,
    AppSetting,
    BackgroundJob,
    Notification,
    ScheduledTask,
    UserProfile,
)
from apps.core.sse import snapshot_stream, sse_response
from apps.downloadclients.models import DownloadItem
from apps.games.models import Game
from apps.games.regions import REGION_CHOICES, normalize_region_priority
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform


def dashboard_statistics() -> dict:
    """Numeric dashboard totals, shared by the page and the live endpoint."""
    status_counts = {
        row["status"]: row["total"]
        for row in Game.objects.values("status").annotate(total=Count("id"))
    }
    library_stats = GameFile.objects.aggregate(
        files=Count("id"), size=Sum("size_bytes")
    )
    game_count = Game.objects.count()
    missing_games = Game.objects.filter(status=Game.Status.MISSING)
    monitored_missing = missing_games.filter(monitored=True).count()
    unmonitored_missing = missing_games.filter(monitored=False).count()
    statuses = {
        "monitored": monitored_missing,
        "missing": unmonitored_missing,
        "downloading": status_counts.get(Game.Status.DOWNLOADING, 0),
        "owned": status_counts.get(Game.Status.OWNED, 0),
        "ignored": status_counts.get(Game.Status.IGNORED, 0),
    }
    return {
        "status_counts": status_counts,
        "statuses": statuses,
        "game_count": game_count,
        "monitored_count": Game.objects.filter(monitored=True).count(),
        "owned_count": statuses["owned"],
        "monitored_missing_count": monitored_missing,
        "platform_count": Platform.objects.filter(managed=True).count(),
        "file_count": library_stats["files"] or 0,
        "library_size": library_stats["size"] or 0,
    }


def dashboard_panels_context(request) -> dict:
    """Context for the dashboard panels that refresh live."""
    recent_page = Paginator(
        list(
            Game.objects.select_related("platform").order_by("-added_at")[:100]
        ),
        5,
    ).get_page(request.GET.get("recent_page") or 1)
    return {
        "root_folders": RootFolder.objects.select_related("platform")[:6],
        "recent_games_page": recent_page,
        "recent_games": recent_page.object_list,
        "recent_history": HistoryEvent.objects.select_related("game")[:8],
        "last_scan": LibraryScan.objects.select_related("root").first(),
    }


class DashboardView(PageMixin, TemplateView):
    template_name = "dashboard.html"
    nav = "dashboard"
    page_title = gettext_lazy("Dashboard")
    page_subtitle = gettext_lazy("Your game preservation library at a glance")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        stats = dashboard_statistics()
        status_breakdown = [
            {
                "value": "monitored",
                "label": gettext_lazy("Monitored"),
                "count": stats["statuses"]["monitored"],
            },
            {
                "value": "missing",
                "label": gettext_lazy("Missing"),
                "count": stats["statuses"]["missing"],
            },
            {
                "value": "downloading",
                "label": gettext_lazy("Downloading"),
                "count": stats["statuses"]["downloading"],
            },
            {
                "value": "owned",
                "label": gettext_lazy("Owned"),
                "count": stats["statuses"]["owned"],
            },
            {
                "value": "ignored",
                "label": gettext_lazy("Ignored"),
                "count": stats["statuses"]["ignored"],
            },
        ]
        game_count = stats["game_count"]
        for row in status_breakdown:
            row["percent"] = (
                round(row["count"] / game_count * 100) if game_count else 0
            )

        panels = dashboard_panels_context(self.request)
        context.update(
            {
                "status_counts": stats["status_counts"],
                "status_breakdown": status_breakdown,
                "game_count": game_count,
                "monitored_count": stats["monitored_count"],
                "owned_count": stats["owned_count"],
                "monitored_missing_count": stats["monitored_missing_count"],
                "platform_count": stats["platform_count"],
                "file_count": stats["file_count"],
                "library_size": stats["library_size"],
                **panels,
            }
        )
        return context


class PreservarrLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = PreservarrAuthenticationForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["no_users"] = not get_user_model().objects.exists()
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        # None uses SESSION_COOKIE_AGE; 0 expires when the browser closes.
        self.request.session.set_expiry(
            None if form.cleaned_data.get("remember_me") else 0
        )
        return response


class SettingsView(PageMixin, UpdateView):
    model = AppSetting
    form_class = AppSettingForm
    template_name = "settings.html"
    success_url = reverse_lazy("core:settings")
    nav = "settings"
    page_title = gettext_lazy("Settings")
    page_subtitle = gettext_lazy("Instance preferences and system information")

    def get_object(self, queryset=None):
        instance = AppSetting.get_solo()
        # Form validation mutates the instance, so remember the values that
        # were stored before the request.
        self._old_regions = list(
            normalize_region_priority(instance.one_game_one_rom_regions)
        )
        self._old_enabled = instance.one_game_one_rom_enabled
        self._old_language = instance.metadata_language
        return instance

    def form_valid(self, form):
        old_regions = getattr(self, "_old_regions", [])
        old_enabled = getattr(self, "_old_enabled", True)
        old_language = getattr(self, "_old_language", "en")
        response = super().form_valid(form)
        from apps.library.services import sync_platform_roots

        sync_platform_roots()

        new_regions = list(
            normalize_region_priority(self.object.one_game_one_rom_regions)
        )
        if (
            old_enabled != self.object.one_game_one_rom_enabled
            or old_regions != new_regions
        ):
            from apps.dats.game_sync import reapply_all_one_game_one_rom

            totals = reapply_all_one_game_one_rom()
            messages.info(
                self.request,
                _("1G1R catalogue updated: %(created)s added, %(removed)s removed.")
                % {
                    "created": totals["created"],
                    "removed": totals["removed"],
                },
            )

        if old_language != self.object.metadata_language:
            from apps.games.metadata import (
                metadata_provider_configured,
            )
            from apps.platforms.models import Platform

            if metadata_provider_configured():
                from apps.core.tasks import start_metadata_update

                queued = 0
                for platform in Platform.objects.filter(managed=True):
                    _job, started = start_metadata_update(
                        platform, self.request.user
                    )
                    queued += int(started)
                messages.info(
                    self.request,
                    ngettext(
                        "Metadata language set to %(language)s. "
                        "Refresh queued for %(count)s platform.",
                        "Metadata language set to %(language)s. "
                        "Refresh queued for %(count)s platforms.",
                        queued,
                    )
                    % {
                        "language": self.get_object().get_metadata_language_display(),
                        "count": queued,
                    },
                )
            else:
                messages.warning(
                    self.request,
                    _(
                        "Metadata language saved, but the selected metadata "
                        "provider is not configured yet."
                    ),
                )

        messages.success(self.request, _("Settings saved."))
        if "_test_metadata" in self.request.POST:
            from apps.games.metadata import (
                MetadataError,
                test_metadata_provider,
            )

            try:
                detail = test_metadata_provider()
            except MetadataError as exc:
                messages.error(self.request, str(exc))
            except Exception as exc:  # noqa: BLE001 - report to the UI
                messages.error(
                    self.request,
                    _("Metadata connection failed: %(error)s")
                    % {"error": exc},
                )
            else:
                messages.success(self.request, detail)
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "api_keys": ApiKey.objects.all(),
                "db_path": settings.DATABASES["default"]["NAME"],
                "media_root": settings.MEDIA_ROOT,
                "debug": settings.DEBUG,
                "django_version": __import__("django").get_version(),
                "queue_count": DownloadItem.objects.count(),
                "scan_count": LibraryScan.objects.count(),
                "region_choices": REGION_CHOICES,
                "selected_regions": normalize_region_priority(
                    self.object.one_game_one_rom_regions
                ),
                "scheduled_tasks": ScheduledTask.objects.all(),
            }
        )
        return context


class ScheduledTasksView(View):
    """Update the maintenance schedule shown on the settings page."""

    http_method_names = ["post"]

    def post(self, request):
        from apps.core.scheduler import (
            MAX_INTERVAL_HOURS,
            reschedule_task,
        )

        changed = 0
        for task in ScheduledTask.objects.all():
            enabled = f"enabled_{task.pk}" in request.POST
            raw_interval = request.POST.get(f"interval_{task.pk}")
            if raw_interval is None:
                interval = task.interval_hours
            else:
                try:
                    interval = int(raw_interval)
                except (TypeError, ValueError):
                    messages.error(
                        request,
                        _("Invalid interval for %(task)s.") % {
                            "task": task.get_kind_display()
                        },
                    )
                    continue
            interval = max(1, min(interval, MAX_INTERVAL_HOURS))
            if task.enabled != enabled or task.interval_hours != interval:
                task.enabled = enabled
                task.interval_hours = interval
                reschedule_task(task)
                changed += 1

        if changed:
            messages.success(request, _("Schedule updated."))
        else:
            messages.info(request, _("The schedule was already up to date."))
        return redirect("core:settings")


def _safe_next(request, fallback: str) -> str:
    target = request.POST.get("next")
    if not target or not url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return fallback
    return target


class SetLanguageView(View):
    http_method_names = ["post"]

    def post(self, request):
        language = request.POST.get("language", "").strip()
        if language not in {"en", "es"}:
            messages.error(request, _("Unsupported language."))
            return redirect(_safe_next(request, reverse("core:home")))
        request.session[LANGUAGE_SESSION_KEY] = language
        profile, _created = UserProfile.objects.get_or_create(
            user=request.user
        )
        profile.language = language
        profile.save(update_fields=["language"])
        messages.success(request, _("Language updated."))
        return redirect(_safe_next(request, reverse("core:home")))


class ProfileView(PageMixin, View):
    template_name = "core/profile.html"
    nav = "profile"
    page_title = gettext_lazy("Your profile")
    page_subtitle = gettext_lazy("Personal preferences for this account")

    def get(self, request):
        from django.shortcuts import render

        profile, _created = UserProfile.objects.get_or_create(
            user=request.user
        )
        return render(
            request,
            self.template_name,
            {
                "profile": profile,
                "language_choices": [("", "Server default"), ("en", "English"), ("es", "Español")],
                "page_title": self.page_title,
                "page_subtitle": self.page_subtitle,
            },
        )

    def post(self, request):
        profile, _created = UserProfile.objects.get_or_create(
            user=request.user
        )
        language = request.POST.get("language", "").strip()
        if language not in {"", "en", "es"}:
            messages.error(request, "Unsupported language.")
            return redirect("core:profile")
        profile.language = language
        profile.save(update_fields=["language"])
        if language:
            request.session[LANGUAGE_SESSION_KEY] = language
        else:
            request.session.pop(LANGUAGE_SESSION_KEY, None)
        messages.success(request, "Language updated.")
        return redirect("core:profile")


class HealthView(TemplateView):
    def get(self, request, *args, **kwargs):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception as exc:  # pragma: no cover - defensive
            return JsonResponse(
                {"status": "error", "database": False, "error": str(exc)}, status=503
            )

        return JsonResponse(
            {
                "status": "ok",
                "version": settings.PRESERVARR_VERSION,
                "database": True,
            }
        )


class NotificationsListView(PageMixin, ListView):
    model = Notification
    template_name = "notifications/list.html"
    paginate_by = 50
    nav = "notifications"
    page_title = gettext_lazy("Notifications")
    page_subtitle = gettext_lazy("Background tasks and system messages")

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)

    def get_context_data(self, **kwargs):
        from apps.core.tasks import active_job_groups

        context = super().get_context_data(**kwargs)
        context["unread_count"] = self.get_queryset().filter(
            read_at__isnull=True
        ).count()
        context["active_jobs"] = list(active_job_groups())
        return context


class NotificationOpenView(View):
    """Mark a notification as read and follow its link."""

    http_method_names = ["get"]

    def get(self, request, pk):
        notification = get_object_or_404(
            Notification, pk=pk, user=request.user
        )
        notification.mark_read()
        target = notification.url
        if not target or not url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            target = reverse("core:notifications")
        return redirect(target)


class NotificationMarkAllReadView(View):
    http_method_names = ["post"]

    def post(self, request):
        request.user.notifications.filter(read_at__isnull=True).update(
            read_at=timezone.now()
        )
        next_url = request.POST.get("next")
        if not next_url or not url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            next_url = reverse("core:notifications")
        return redirect(next_url)


class JobCancelView(View):
    http_method_names = ["post"]

    def post(self, request):
        ids = [
            int(value)
            for value in request.POST.getlist("ids")
            if str(value).isdigit()
        ]
        jobs = BackgroundJob.objects.filter(
            pk__in=ids,
            status__in=[
                BackgroundJob.Status.QUEUED,
                BackgroundJob.Status.RUNNING,
            ],
        )
        if not request.user.is_staff:
            jobs = jobs.filter(user=request.user)
        count = jobs.count()
        for job in jobs:
            data = dict(job.data or {})
            data["cancelled"] = True
            job.data = data
            job.status = BackgroundJob.Status.CANCELLED
            job.message = _("Cancelled.")
            job.finished_at = timezone.now()
            job.save(
                update_fields=[
                    "data",
                    "status",
                    "message",
                    "finished_at",
                ]
            )
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"ok": True, "cancelled": count})
        messages.success(
            request,
            ngettext(
                "Cancelled %(count)s task.",
                "Cancelled %(count)s tasks.",
                count,
            )
            % {"count": count},
        )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("core:notifications")


def notifications_snapshot(request) -> dict:
    from apps.core.tasks import active_job_groups

    close_old_connections()
    unread = request.user.notifications.filter(read_at__isnull=True)
    latest = unread.first()
    jobs = [
        {
            "id": job.pk,
            "label": job.label,
            "status": job.status,
            "current": job.progress_current,
            "total": job.progress_total,
            "percent": job.percent,
            "detail": job.detail,
            "cancel_ids": list(job.job_ids),
            "cancel_url": reverse("core:job_cancel"),
        }
        for job in active_job_groups()
    ]
    return {
        "count": unread.count(),
        "latest": (
            {
                "id": latest.pk,
                "title": latest.title,
                "message": latest.message,
                "level": latest.level,
            }
            if latest
            else None
        ),
        "jobs": jobs,
    }


class NotificationPollView(View):
    """Fallback JSON endpoint for clients without EventSource."""

    http_method_names = ["get"]

    def get(self, request):
        return JsonResponse(notifications_snapshot(request))


@login_required
def live_stats(request):
    """Cheap counters for the sidebar and dashboard live updates."""
    close_old_connections()
    from apps.library.models import GameFile

    payload = {
        "unmatched_files_count": GameFile.objects.filter(
            game__isnull=True, ignored=False
        ).count(),
        "queue_active_count": DownloadItem.objects.exclude(
            status__in=[
                DownloadItem.Status.COMPLETED,
                DownloadItem.Status.SKIPPED,
                DownloadItem.Status.FAILED,
            ]
        ).count(),
    }
    if request.GET.get("dashboard") == "1":
        stats = dashboard_statistics()
        panels = dashboard_panels_context(request)
        payload["dashboard"] = {
            "game_count": stats["game_count"],
            "monitored_count": stats["monitored_count"],
            "owned_count": stats["owned_count"],
            "monitored_missing_count": stats["monitored_missing_count"],
            "platform_count": stats["platform_count"],
            "file_count": stats["file_count"],
            "library_size": stats["library_size"],
            "statuses": stats["statuses"],
            "recent_games_html": render_to_string(
                "includes/dashboard/recent_games.html",
                panels,
                request=request,
            ),
            "recent_history_html": render_to_string(
                "includes/dashboard/recent_history.html",
                panels,
                request=request,
            ),
            "root_folders_html": render_to_string(
                "includes/dashboard/root_folders.html",
                panels,
                request=request,
            ),
            "last_scan_html": render_to_string(
                "includes/dashboard/last_scan.html",
                panels,
                request=request,
            ),
        }
    return JsonResponse(payload)


@login_required
def notification_events(request):
    return sse_response(
        snapshot_stream(lambda: notifications_snapshot(request), interval=1.0)
    )
