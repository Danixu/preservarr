from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordResetConfirmView
from django.contrib.sessions.models import Session
from django.core.cache import caches
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Count, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views import View
from django.views.generic import ListView, TemplateView, UpdateView

from apps.core.db import close_old_connections
from apps.core.forms import (
    ApiKeyCreateForm,
    AppSettingForm,
    PreservarrAuthenticationForm,
    UserAdminForm,
    WebhookForm,
)
from apps.core.middleware import LANGUAGE_SESSION_KEY
from apps.core.mixins import (
    PageMixin,
    PreservarrCreateView,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.models import (
    ApiKey,
    AppSetting,
    BackgroundJob,
    Notification,
    ScheduledTask,
    UserProfile,
    Webhook,
)
from apps.core.roles import is_last_admin, profile_for
from apps.core.sse import cached_snapshot, snapshot_stream, sse_response
from apps.core.totp import (
    consume_recovery_code,
    generate_recovery_codes,
    generate_secret,
    hash_recovery_codes,
    provisioning_uri,
    verify_totp,
)
from apps.downloadclients.models import DownloadItem
from apps.games.models import Game
from apps.games.regions import REGION_CHOICES, normalize_region_priority
from apps.history.models import HistoryEvent
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform

DASHBOARD_STATS_TTL = 60


def dashboard_statistics() -> dict:
    """Numeric dashboard totals, shared by the page and the live endpoint.

    The aggregates are cheap but requested repeatedly by the live dashboard,
    so the result is cached for a short time under the catalogue revision.
    Any catalogue change (scan, import, game edit) bumps that revision and
    forces a fresh computation.
    """
    from apps.games.cache import catalogue_cache_version

    cache = caches["catalogue"]
    key = f"preservarr:dashboard:stats:{catalogue_cache_version()}"
    cached = cache.get(key)
    if cached is not None:
        return dict(cached)
    stats = _compute_dashboard_statistics()
    cache.set(key, stats, timeout=DASHBOARD_STATS_TTL)
    return stats


def _compute_dashboard_statistics() -> dict:
    status_values = list(Game.Status.values)
    aggregates = {
        f"status_{status}": Count("id", filter=Q(status=status))
        for status in status_values
    }
    aggregates.update(
        {
            "game_count": Count("id"),
            "monitored_count": Count("id", filter=Q(monitored=True)),
            "monitored_missing": Count(
                "id",
                filter=Q(status=Game.Status.MISSING, monitored=True),
            ),
            "unmonitored_missing": Count(
                "id",
                filter=Q(status=Game.Status.MISSING, monitored=False),
            ),
        }
    )
    game_stats = Game.objects.aggregate(**aggregates)
    status_counts = {
        status: game_stats[f"status_{status}"] for status in status_values
    }
    library_stats = GameFile.objects.aggregate(
        files=Count("id"), size=Sum("size_bytes")
    )
    statuses = {
        "monitored": game_stats["monitored_missing"],
        "missing": game_stats["unmonitored_missing"],
        "downloading": status_counts.get(Game.Status.DOWNLOADING, 0),
        "owned": status_counts.get(Game.Status.OWNED, 0),
        "ignored": status_counts.get(Game.Status.IGNORED, 0),
    }
    return {
        "status_counts": status_counts,
        "statuses": statuses,
        "game_count": game_stats["game_count"],
        "monitored_count": game_stats["monitored_count"],
        "owned_count": statuses["owned"],
        "monitored_missing_count": statuses["monitored"],
        "platform_count": Platform.objects.managed().count(),
        "file_count": library_stats["files"] or 0,
        "library_size": library_stats["size"] or 0,
    }


def dashboard_panels_context(request) -> dict:
    """Context for the dashboard panels that refresh live."""
    # Keep the panel to the latest 100 games, but paginate the queryset so the
    # database only returns the visible page instead of loading all 100 rows.
    recent_page = Paginator(
        Game.objects.select_related("platform").order_by("-added_at")[:100],
        5,
    ).get_page(request.GET.get("recent_page") or 1)
    return {
        "root_folders": RootFolder.objects.select_related("platform")[:6],
        "recent_games_page": recent_page,
        "recent_games": recent_page.object_list,
        "recent_history": HistoryEvent.objects.select_related("game")[:8],
        "last_scan": LibraryScan.objects.select_related("root").first(),
    }


class LogsView(PageMixin, TemplateView):
    template_name = "core/logs.html"
    nav = "logs"
    page_title = gettext_lazy("Server logs")
    page_subtitle = gettext_lazy("Recent messages written by the application")

    def get_context_data(self, **kwargs):
        from apps.core.logs import LEVELS, read_logs

        context = super().get_context_data(**kwargs)
        result = read_logs(
            file_name=self.request.GET.get("file", ""),
            level=self.request.GET.get("level", ""),
            query=self.request.GET.get("q", ""),
            limit=self.request.GET.get("limit", 500),
        )
        context.update(result)
        context.update(
            {
                "level": self.request.GET.get("level", "").upper(),
                "query": self.request.GET.get("q", ""),
                "limit": self.request.GET.get("limit", "500"),
                "levels": sorted(LEVELS),
            }
        )
        return context


class IntegrityView(PageMixin, TemplateView):
    template_name = "core/integrity.html"
    nav = "integrity"
    page_title = gettext_lazy("Library integrity")
    page_subtitle = gettext_lazy("Full verification and file problems")

    def get_context_data(self, **kwargs):
        from apps.core.models import IntegrityIssue, IntegrityScan
        from apps.library.integrity import issue_counts

        context = super().get_context_data(**kwargs)
        scan = IntegrityScan.objects.order_by("-started_at").first()
        status = self.request.GET.get("status", "open")
        kind = self.request.GET.get("kind", "")
        issues = IntegrityIssue.objects.none()
        counts = {}
        if scan is not None:
            counts = issue_counts(scan)
            issues = scan.issues.select_related(
                "platform", "game", "game_file"
            ).order_by("kind", "path", "pk")
            if status:
                issues = issues.filter(status=status)
            if kind:
                issues = issues.filter(kind=kind)
        page = Paginator(issues, 100).get_page(
            self.request.GET.get("page") or 1
        )
        context.update(
            {
                "scan": scan,
                "issues_page": page,
                "issues": page.object_list,
                "counts": counts,
                "kinds": IntegrityIssue.Kind.choices,
                "statuses": IntegrityIssue.Status.choices,
                "selected_kind": kind,
                "selected_status": status,
                "scan_history": IntegrityScan.objects.order_by(
                    "-started_at"
                )[:10],
                "quarantine_dir": str(
                    settings.PRESERVARR_INTEGRITY_QUARANTINE_DIR
                ),
                "active_job": BackgroundJob.objects.filter(
                    kind=BackgroundJob.Kind.INTEGRITY,
                    status__in=[
                        BackgroundJob.Status.QUEUED,
                        BackgroundJob.Status.RUNNING,
                    ],
                    created_at__gte=timezone.now() - timedelta(hours=6),
                ).first(),
            }
        )
        return context


class IntegrityRunView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.tasks import start_integrity_scan

        _job, started = start_integrity_scan(request.user)
        if started:
            messages.success(request, _("Library integrity scan queued."))
        else:
            messages.info(
                request,
                _("An integrity scan is already queued or running."),
            )
        return redirect("core:integrity")


class IntegrityIssueActionView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        from apps.core.models import IntegrityIssue
        from apps.library.integrity import (
            IntegrityError,
            ignore_issue,
            quarantine_issue,
        )

        issue = get_object_or_404(IntegrityIssue, pk=pk)
        action = request.POST.get("action", "")
        try:
            if action == "quarantine":
                destination = quarantine_issue(issue)
                messages.success(
                    request,
                    _("File moved to quarantine: %(path)s")
                    % {"path": destination},
                )
            elif action == "ignore":
                ignore_issue(issue)
                messages.success(request, _("Issue ignored."))
            else:
                messages.error(request, _("Unknown integrity action."))
        except IntegrityError as exc:
            messages.error(
                request, _("Could not handle the issue: %(error)s")
                % {"error": exc}
            )
        return redirect("core:integrity")


class HealthStatusView(PageMixin, TemplateView):
    template_name = "core/health.html"
    nav = "health"
    page_title = gettext_lazy("Health")
    page_subtitle = gettext_lazy("System checks and alert thresholds")

    def get_context_data(self, **kwargs):
        from apps.core.health import health_overview

        context = super().get_context_data(**kwargs)
        context.update(health_overview())
        context["health_jobs"] = BackgroundJob.objects.filter(
            kind=BackgroundJob.Kind.HEALTH
        )[:5]
        return context


class HealthRunView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.tasks import start_health_check

        _job, started = start_health_check(request.user)
        if started:
            messages.success(request, _("System health checks queued."))
        else:
            messages.info(
                request, _("Health checks are already queued or running.")
            )
        return redirect("core:health_status")


class BackupsView(PageMixin, TemplateView):
    template_name = "core/backups.html"
    nav = "backups"
    page_title = gettext_lazy("Backups")
    page_subtitle = gettext_lazy("Database, covers and DAT archives")

    def get_context_data(self, **kwargs):
        from apps.core.backups import list_backups, storage_usage

        context = super().get_context_data(**kwargs)
        context.update(
            {
                "backups": list_backups(),
                "usage": storage_usage(),
                "retention": settings.PRESERVARR_BACKUP_RETENTION,
                "backup_dir": str(settings.PRESERVARR_BACKUP_DIR),
                "database_engine": connection.vendor,
                "backup_jobs": BackgroundJob.objects.filter(
                    kind=BackgroundJob.Kind.BACKUP
                )[:5],
            }
        )
        return context


class BackupCreateView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.tasks import start_backup

        _job, started = start_backup(request.user)
        if started:
            messages.success(
                request,
                _("An instance backup has been queued."),
            )
        else:
            messages.info(
                request,
                _("A backup is already queued or running."),
            )
        return redirect("core:backups")


class BackupDownloadView(View):
    def get(self, request, name):
        from apps.core.backups import BackupError, backup_path

        try:
            path = backup_path(name)
        except BackupError as exc:
            raise Http404(str(exc)) from exc
        return FileResponse(
            path.open("rb"),
            as_attachment=True,
            filename=path.name,
            content_type="application/gzip",
        )


class BackupDeleteView(View):
    http_method_names = ["post"]

    def post(self, request, name):
        from apps.core.backups import BackupError, backup_path

        try:
            path = backup_path(name)
            path.unlink()
        except (BackupError, OSError) as exc:
            messages.error(
                request, _("Could not delete the backup: %(error)s") % {
                    "error": exc
                }
            )
        else:
            messages.success(request, _("Backup deleted."))
        return redirect("core:backups")


class BackupRestoreView(View):
    http_method_names = ["post"]

    def post(self, request):
        import tempfile
        from pathlib import Path

        from django.contrib.auth import get_user_model, login

        from apps.core.backups import (
            BackupError,
            backup_directory,
            backup_path,
            restore_backup,
        )

        upload = request.FILES.get("archive")
        name = (request.POST.get("name") or "").strip()
        if not upload and not name:
            messages.error(request, _("Choose a backup to restore."))
            return redirect("core:backups")
        if request.POST.get("confirm") != "yes":
            messages.error(
                request,
                _("Confirm that you understand the restore replaces live data."),
            )
            return redirect("core:backups")

        max_upload_bytes = int(
            getattr(
                settings,
                "PRESERVARR_MAX_BACKUP_UPLOAD_BYTES",
                2 * 1024**3,
            )
        )
        temporary = None
        try:
            if upload is not None:
                upload_name = (upload.name or "").lower()
                if not upload_name.endswith((".tar.gz", ".tgz")):
                    raise BackupError(
                        _("The backup must be a .tar.gz or .tgz archive.")
                    )
                if not upload.size or upload.size > max_upload_bytes:
                    raise BackupError(
                        _("The backup file is empty or exceeds the size limit.")
                    )
                upload.seek(0)
                if upload.read(2) != b"\x1f\x8b":
                    raise BackupError(
                        _("The uploaded file is not a gzip archive.")
                    )
                upload.seek(0)
                with tempfile.NamedTemporaryFile(
                    prefix="preservarr-upload-",
                    suffix=".tar.gz",
                    dir=backup_directory(),
                    delete=False,
                ) as handle:
                    temporary = Path(handle.name)
                    written = 0
                    for chunk in upload.chunks():
                        written += len(chunk)
                        if written > max_upload_bytes:
                            raise BackupError(
                                _(
                                    "The backup file exceeds the size limit."
                                )
                            )
                        handle.write(chunk)
                source = temporary
            else:
                source = backup_path(name)
            result = restore_backup(source)
        except BackupError as exc:
            messages.error(
                request, _("Restore failed: %(error)s") % {"error": exc}
            )
            return redirect("core:backups")
        except Exception as exc:  # pragma: no cover - report to the UI
            messages.error(
                request, _("Restore failed: %(error)s") % {"error": exc}
            )
            return redirect("core:backups")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

        user = (
            get_user_model()
            .objects.filter(pk=request.user.pk, is_active=True)
            .first()
        )
        if user is not None:
            user.backend = "django.contrib.auth.backends.ModelBackend"
            login(request, user)
            messages.success(
                request,
                _(
                    "Backup restored. A safety copy was saved as "
                    "%(name)s."
                )
                % {"name": result["safety_backup"]},
            )
            return redirect("core:backups")
        return redirect("core:login")


class MetricsView(PageMixin, TemplateView):
    template_name = "core/metrics.html"
    nav = "metrics"
    page_title = gettext_lazy("Metrics")
    page_subtitle = gettext_lazy("Library, queue and service health")

    def get_context_data(self, **kwargs):
        from apps.core.metrics import metrics_context
        from apps.core.snapshots import metric_history

        context = super().get_context_data(**kwargs)
        context.update(metrics_context())
        days_param = self.request.GET.get("days", "30")
        try:
            days = int(days_param)
        except (TypeError, ValueError):
            days = 30
        if days not in {7, 30, 90, 365}:
            days = 30
        context["history"] = metric_history(days)
        context["history_days"] = days
        context["history_day_choices"] = [
            (7, _("Last 7 days")),
            (30, _("Last 30 days")),
            (90, _("Last 90 days")),
            (365, _("Last year")),
        ]
        context["prometheus_enabled"] = settings.PRESERVARR_PROMETHEUS_ENABLED
        return context


class MetricsSnapshotView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.snapshots import record_snapshot

        snapshot = record_snapshot()
        messages.success(
            request,
            _("Metrics snapshot for %(date)s saved.") % {"date": snapshot.date},
        )
        return redirect("core:metrics")


class PrometheusMetricsView(View):
    """Optional Prometheus exporter, disabled unless explicitly enabled."""

    def get(self, request):
        from apps.core.snapshots import prometheus_payload

        if not settings.PRESERVARR_PROMETHEUS_ENABLED:
            raise Http404("Prometheus metrics are disabled.")
        expected = settings.PRESERVARR_PROMETHEUS_TOKEN
        if expected:
            authorization = request.headers.get("Authorization", "")
            provided = ""
            if authorization.lower().startswith("bearer "):
                provided = authorization[7:].strip()
            provided = provided or request.headers.get(
                "X-Preservarr-Token", ""
            )
            provided = provided or request.GET.get("token", "")
            if provided != expected:
                response = HttpResponse(
                    "Unauthorized\n", status=401, content_type="text/plain"
                )
                response["WWW-Authenticate"] = "Bearer"
                return response
        return HttpResponse(
            prometheus_payload(),
            content_type="text/plain; version=0.0.4; charset=utf-8",
        )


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


class PreservarrPasswordResetConfirmView(PasswordResetConfirmView):
    """Invalidate existing sessions after a password reset."""

    def form_valid(self, form):
        response = super().form_valid(form)
        from apps.core.security import delete_user_sessions

        if self.user is not None:
            delete_user_sessions(self.user)
        return response


class PreservarrLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = PreservarrAuthenticationForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["no_users"] = not get_user_model().objects.exists()
        return context

    def post(self, request, *args, **kwargs):
        from apps.core.security import is_login_locked

        if is_login_locked(request):
            form = self.get_form()
            form.add_error(
                None,
                _("Too many failed sign-in attempts. Try again later."),
            )
            return self.form_invalid(form)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        from apps.core.security import record_login_failure

        record_login_failure(self.request)
        return super().form_invalid(form)

    def form_valid(self, form):
        from apps.core.security import clear_login_failures

        clear_login_failures(self.request)
        user = form.get_user()
        remember = bool(form.cleaned_data.get("remember_me"))
        profile = profile_for(user)
        if profile.totp_enabled and profile.totp_secret:
            # Do not authenticate yet: the second step verifies the code.
            self.request.session["preservarr_2fa_user"] = user.pk
            self.request.session["preservarr_2fa_next"] = self.get_success_url()
            self.request.session["preservarr_2fa_remember"] = remember
            return redirect("core:login_2fa")
        return self.complete_login(user, remember)

    def complete_login(self, user, remember: bool):
        auth_login(self.request, user)
        # None uses SESSION_COOKIE_AGE; 0 expires when the browser closes.
        self.request.session.set_expiry(None if remember else 0)
        from apps.core.security import session_metadata

        self.request.session.update(session_metadata(self.request))
        self.record_login(user)
        return redirect(self.get_success_url())

    def record_login(self, user) -> None:
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.LOGIN,
            _("Signed in."),
            source="web",
            user=user,
            data={"username": user.get_username()},
        )


class Login2FAView(View):
    """Second login step for users with TOTP enabled."""

    template_name = "registration/login_2fa.html"

    def get_user(self, request):
        user_id = request.session.get("preservarr_2fa_user")
        if not user_id:
            return None
        return get_user_model().objects.filter(pk=user_id, is_active=True).first()

    def get(self, request):
        if self.get_user(request) is None:
            return redirect("core:login")
        return render(
            request,
            self.template_name,
            {"error": None, "next": request.session.get("preservarr_2fa_next", "")},
        )

    def post(self, request):
        from apps.core.security import (
            clear_2fa_failures,
            is_2fa_locked,
            record_2fa_failure,
            session_metadata,
        )

        user = self.get_user(request)
        if user is None:
            return redirect("core:login")
        if is_2fa_locked(request, user):
            return render(
                request,
                self.template_name,
                {
                    "error": _("Too many invalid codes. Try again later."),
                    "next": request.session.get("preservarr_2fa_next", ""),
                },
            )
        profile = profile_for(user)
        code = request.POST.get("code", "").strip()
        remaining = None
        valid = bool(profile.totp_secret) and verify_totp(
            profile.totp_secret, code
        )
        if not valid:
            remaining = consume_recovery_code(
                profile.totp_recovery_codes, code
            )
            valid = remaining is not None
        if not valid:
            record_2fa_failure(request, user)
            return render(
                request,
                self.template_name,
                {
                    "error": _("Invalid or expired code. Try again."),
                    "next": request.session.get("preservarr_2fa_next", ""),
                },
            )
        clear_2fa_failures(request, user)
        if remaining is not None:
            profile.totp_recovery_codes = remaining
            profile.save(update_fields=["totp_recovery_codes"])

        remember = bool(request.session.get("preservarr_2fa_remember"))
        next_url = request.session.get("preservarr_2fa_next") or str(
            settings.LOGIN_REDIRECT_URL
        )
        for key in (
            "preservarr_2fa_user",
            "preservarr_2fa_next",
            "preservarr_2fa_remember",
        ):
            request.session.pop(key, None)
        auth_login(request, user)
        request.session.set_expiry(None if remember else 0)
        request.session.update(session_metadata(request))
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.LOGIN,
            _("Signed in with two-factor authentication."),
            source="web",
            user=user,
            data={"username": user.get_username()},
        )
        if not url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            next_url = str(settings.LOGIN_REDIRECT_URL)
        return redirect(next_url)


class SavedViewCreateView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.models import SavedView

        name = (request.POST.get("name") or "").strip()[:100]
        path = (request.POST.get("path") or "").strip()
        query = (request.POST.get("query") or "").strip()[:2048]
        if not name or not path.startswith("/") or path.startswith("//"):
            messages.error(request, _("Enter a name for the saved view."))
            return redirect(path or "core:home")
        SavedView.objects.update_or_create(
            user=request.user,
            path=path,
            name=name,
            defaults={"query": query},
        )
        messages.success(request, _("Saved view created."))
        return redirect(f"{path}?{query}" if query else path)

    def get(self, request):
        return redirect("core:home")


class SavedViewDeleteView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        from apps.core.models import SavedView

        view = get_object_or_404(SavedView, pk=pk, user=request.user)
        path = view.path
        view.delete()
        messages.success(request, _("Saved view deleted."))
        target = request.POST.get("next") or path
        if not url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            target = path
        return redirect(target)


class PasskeyRegistrationOptionsView(View):
    def get(self, request):
        from apps.core.passkeys import registration_options

        try:
            options = registration_options(request, request.user)
        except Exception as exc:  # noqa: BLE001 - report to the UI
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(options, content_type="application/json")


class PasskeyRegistrationVerifyView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.passkeys import (
            PasskeyError,
            complete_registration,
            parse_json_body,
        )

        try:
            payload = parse_json_body(request)
            passkey = complete_registration(
                request,
                request.user,
                payload.get("credential") or {},
                payload.get("name") or "",
            )
        except PasskeyError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        from apps.core.security import rotate_session_after_credential_change

        rotate_session_after_credential_change(request, request.user)
        return JsonResponse(
            {
                "id": passkey.pk,
                "name": passkey.name,
                "created_at": passkey.created_at.isoformat(),
            }
        )


class PasskeyAuthenticationOptionsView(View):
    def get(self, request):
        from apps.core.passkeys import authentication_options

        try:
            options = authentication_options(request)
        except Exception as exc:  # noqa: BLE001 - report to the UI
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(options, content_type="application/json")


class PasskeyAuthenticationVerifyView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.passkeys import (
            PasskeyError,
            complete_authentication,
            parse_json_body,
        )
        from apps.core.security import session_metadata

        try:
            payload = parse_json_body(request)
            user = complete_authentication(
                request, payload.get("credential") or {}
            )
        except PasskeyError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        if not user.is_active:
            return JsonResponse({"error": "This account is inactive."}, status=403)
        auth_login(request, user)
        request.session.update(session_metadata(request))
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.LOGIN,
            _("Signed in with a passkey."),
            source="web",
            user=user,
            data={"username": user.get_username()},
        )
        next_url = request.GET.get("next") or ""
        if not url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            next_url = str(settings.LOGIN_REDIRECT_URL)
        return JsonResponse({"redirect": next_url})


class PasskeyDeleteView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        from apps.core.models import Passkey

        passkey = get_object_or_404(Passkey, pk=pk, user=request.user)
        passkey.delete()
        from apps.core.security import rotate_session_after_credential_change

        rotate_session_after_credential_change(request, request.user)
        messages.success(request, _("Passkey deleted."))
        return redirect("core:profile")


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
            from apps.core.tasks import start_catalogue_filter

            _job, started = start_catalogue_filter(self.request.user)
            if started:
                messages.info(
                    self.request,
                    _(
                        "Catalogue filters are being updated in the "
                        "background. You will be notified when it finishes."
                    ),
                )
            else:
                messages.info(
                    self.request,
                    _("A catalogue filter update is already running."),
                )

        if old_language != self.object.metadata_language:
            from apps.games.metadata import (
                metadata_provider_configured,
            )
            from apps.platforms.models import Platform

            if metadata_provider_configured():
                from apps.core.tasks import start_metadata_update

                queued = 0
                for platform in Platform.objects.managed():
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
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("Settings updated."),
            source="web",
            data={"changed": list(form.changed_data)},
        )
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
                "api_key_form": ApiKeyCreateForm(),
                "webhooks": Webhook.objects.all(),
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


def _profile_sessions(user, current_key: str) -> list[dict]:
    """List the database sessions that belong to ``user``."""
    sessions = []
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        try:
            data = session.get_decoded()
        except Exception:
            continue
        if str(data.get("_auth_user_id")) != str(user.pk):
            continue
        last_seen = data.get("preservarr_session_last_seen")
        try:
            from datetime import datetime

            last_seen = datetime.fromisoformat(last_seen) if last_seen else None
        except (TypeError, ValueError):
            last_seen = None
        sessions.append(
            {
                "key": session.session_key,
                "expire_date": session.expire_date,
                "current": session.session_key == current_key,
                "ip": data.get("preservarr_session_ip", ""),
                "device": data.get("preservarr_session_device", ""),
                "last_seen": last_seen,
            }
        )
    return sorted(sessions, key=lambda item: item["expire_date"], reverse=True)


class ProfileView(PageMixin, View):
    template_name = "core/profile.html"
    nav = "profile"
    page_title = gettext_lazy("Your profile")
    page_subtitle = gettext_lazy("Personal preferences and account security")

    def get(self, request):
        profile = profile_for(request.user)
        pending_secret = request.session.get("preservarr_totp_secret", "")
        recovery_codes = request.session.pop(
            "preservarr_new_recovery_codes", None
        )
        return render(
            request,
            self.template_name,
            {
                "profile": profile,
                "passkeys": request.user.passkeys.all(),
                "language_choices": [
                    ("", _("Server default")),
                    ("en", "English"),
                    ("es", "Español"),
                ],
                "page_title": self.page_title,
                "page_subtitle": self.page_subtitle,
                "sessions": _profile_sessions(
                    request.user, request.session.session_key
                ),
                "recent_logins": HistoryEvent.objects.filter(
                    user=request.user,
                    event_type=HistoryEvent.EventType.LOGIN,
                )[:8],
                "pending_secret": pending_secret,
                "provisioning_uri": (
                    provisioning_uri(
                        pending_secret,
                        request.user.get_username(),
                        AppSetting.get_solo().instance_name,
                    )
                    if pending_secret
                    else ""
                ),
                "recovery_codes": recovery_codes,
            },
        )

    def post(self, request):
        profile = profile_for(request.user)
        action = request.POST.get("action", "language")

        if action == "start_2fa":
            if profile.totp_enabled:
                messages.info(request, _("Two-factor authentication is already enabled."))
            else:
                secret = generate_secret()
                request.session["preservarr_totp_secret"] = secret
                messages.info(
                    request,
                    _("Scan the secret in your authenticator app and confirm the code."),
                )
            return redirect("core:profile")

        if action == "enable_2fa":
            secret = request.session.get("preservarr_totp_secret", "")
            code = request.POST.get("code", "").strip()
            if not secret:
                messages.error(request, _("Start the setup again to get a new secret."))
            elif not verify_totp(secret, code):
                messages.error(request, _("The code is not valid. Try again."))
            else:
                recovery = generate_recovery_codes()
                profile.totp_secret = secret
                profile.totp_enabled = True
                profile.totp_recovery_codes = hash_recovery_codes(recovery)
                profile.save(
                    update_fields=[
                        "totp_secret",
                        "totp_enabled",
                        "totp_recovery_codes",
                    ]
                )
                from apps.core.security import (
                    rotate_session_after_credential_change,
                )

                rotate_session_after_credential_change(
                    request, request.user
                )
                request.session.pop("preservarr_totp_secret", None)
                request.session["preservarr_new_recovery_codes"] = recovery
                messages.success(
                    request,
                    _("Two-factor authentication enabled. Store the recovery codes."),
                )
            return redirect("core:profile")

        if action == "disable_2fa":
            password = request.POST.get("password", "")
            if not request.user.check_password(password):
                messages.error(request, _("The password is not correct."))
            else:
                profile.totp_secret = ""
                profile.totp_enabled = False
                profile.totp_recovery_codes = []
                profile.save(
                    update_fields=[
                        "totp_secret",
                        "totp_enabled",
                        "totp_recovery_codes",
                    ]
                )
                from apps.core.security import (
                    rotate_session_after_credential_change,
                )

                rotate_session_after_credential_change(
                    request, request.user
                )
                request.session.pop("preservarr_totp_secret", None)
                messages.success(request, _("Two-factor authentication disabled."))
            return redirect("core:profile")

        if action == "notification_preferences":
            profile.notify_health = "notify_health" in request.POST
            profile.notify_api = "notify_api" in request.POST
            profile.save(
                update_fields=["notify_health", "notify_api"]
            )
            messages.success(
                request, _("Notification preferences saved.")
            )
            return redirect("core:profile")

        if action == "revoke_sessions":
            current_key = request.session.session_key
            removed = 0
            for item in _profile_sessions(request.user, current_key):
                if not item["current"]:
                    Session.objects.filter(session_key=item["key"]).delete()
                    removed += 1
            messages.success(
                request,
                ngettext(
                    "Signed out %(count)s other session.",
                    "Signed out %(count)s other sessions.",
                    removed,
                )
                % {"count": removed},
            )
            return redirect("core:profile")

        language = request.POST.get("language", "").strip()
        if language not in {"", "en", "es"}:
            messages.error(request, _("Unsupported language."))
            return redirect("core:profile")
        profile.language = language
        profile.save(update_fields=["language"])
        if language:
            request.session[LANGUAGE_SESSION_KEY] = language
        else:
            request.session.pop(LANGUAGE_SESSION_KEY, None)
        messages.success(request, _("Language updated."))
        return redirect("core:profile")


class UserListView(SearchListView):
    model = get_user_model()
    nav = "users"
    page_title = gettext_lazy("Users")
    page_subtitle = gettext_lazy("Accounts and roles for this instance")
    search_fields = ["username", "first_name", "last_name", "email"]
    select_related = ["preservarr_profile"]
    add_url_name = "core:user_add"
    add_label = gettext_lazy("Add user")
    edit_url_name = "core:user_edit"
    delete_url_name = "core:user_delete"
    empty_message = gettext_lazy("No users yet.")

    def get_queryset(self):
        return super().get_queryset().order_by("username")

    columns = [
        {"label": gettext_lazy("User"), "field": "username", "subfield": "email"},
        {"label": gettext_lazy("Name"), "field": "first_name", "subfield": "last_name"},
        {"label": gettext_lazy("Role"), "field": "preservarr_profile.role_label", "kind": "badge"},
        {"label": gettext_lazy("Active"), "field": "is_active", "kind": "bool"},
        {"label": gettext_lazy("Last sign in"), "field": "last_login", "kind": "datetime"},
    ]


class UserCreateView(PreservarrCreateView):
    model = get_user_model()
    form_class = UserAdminForm
    nav = "users"
    page_title = gettext_lazy("Add user")
    page_subtitle = gettext_lazy("Create an account and choose its role")
    cancel_url_name = "core:users"
    success_url = reverse_lazy("core:users")

    def form_valid(self, form):
        response = super().form_valid(form)
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("User %(username)s created.") % {"username": self.object.username},
            source="web",
            data={"role": form.cleaned_data.get("role")},
        )
        return response


class UserUpdateView(PreservarrUpdateView):
    model = get_user_model()
    form_class = UserAdminForm
    nav = "users"
    page_title = gettext_lazy("Edit user")
    page_subtitle = gettext_lazy("Account details, role and password")
    cancel_url_name = "core:users"
    success_url = reverse_lazy("core:users")

    def form_valid(self, form):
        role = form.cleaned_data.get("role")
        active = form.cleaned_data.get("is_active")
        if is_last_admin(self.object) and (
            role != UserProfile.Role.ADMIN or not active
        ):
            messages.error(
                self.request,
                _(
                    "You cannot remove or deactivate the last administrator."
                ),
            )
            return self.form_invalid(form)
        response = super().form_valid(form)
        from apps.core.security import (
            delete_user_sessions,
            rotate_session_after_credential_change,
        )

        if form.cleaned_data.get("password1"):
            if self.object.pk == self.request.user.pk:
                rotate_session_after_credential_change(
                    self.request, self.object
                )
            else:
                delete_user_sessions(self.object)
        elif not active:
            delete_user_sessions(self.object)

        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("User %(username)s updated.") % {"username": self.object.username},
            source="web",
            data={"role": role, "active": bool(active)},
        )
        return response


class UserDeleteView(PreservarrDeleteView):
    model = get_user_model()
    nav = "users"
    page_title = gettext_lazy("Delete user")
    success_url = reverse_lazy("core:users")
    success_message = gettext_lazy("User deleted.")

    def form_valid(self, form):
        if self.object.pk == self.request.user.pk:
            messages.error(
                self.request, _("You cannot delete your own account.")
            )
            return redirect("core:users")
        if is_last_admin(self.object):
            messages.error(
                self.request,
                _("You cannot delete the last administrator."),
            )
            return redirect("core:users")
        username = self.object.username
        response = super().form_valid(form)
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("User %(username)s deleted.") % {"username": username},
            source="web",
        )
        return response


class ApiKeyCreateView(View):
    """Create an API key and show it once, after creation."""

    def get(self, request):
        return render(
            request,
            "crud/form.html",
            {
                "form": ApiKeyCreateForm(),
                "nav": "settings",
                "page_title": _("Create API key"),
                "page_subtitle": _("Choose a name, scope and optional expiry"),
                "submit_label": _("Create key"),
                "cancel_url": reverse("core:settings"),
            },
        )

    def post(self, request):
        form = ApiKeyCreateForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                "crud/form.html",
                {
                    "form": form,
                    "nav": "settings",
                    "page_title": _("Create API key"),
                    "page_subtitle": _("Choose a name, scope and optional expiry"),
                    "submit_label": _("Create key"),
                    "cancel_url": reverse("core:settings"),
                },
            )
        expires_days = form.cleaned_data.get("expires_days")
        api_key = ApiKey.objects.create(
            name=form.cleaned_data["name"],
            scopes=[form.cleaned_data["scope"]],
            expires_at=(
                timezone.now() + timedelta(days=expires_days)
                if expires_days
                else None
            ),
            user=request.user,
        )
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("API key %(name)s created.") % {"name": api_key.name},
            source="web",
            data={
                "scopes": api_key.scopes,
                "expires_at": api_key.expires_at.isoformat()
                if api_key.expires_at
                else None,
            },
        )
        return render(
            request,
            "core/api_key_created.html",
            {
                "api_key": api_key,
                "nav": "settings",
                "page_title": _("API key created"),
                "page_subtitle": _("Copy it now: it will not be shown again."),
            },
        )


class ApiKeyRotateView(View):
    """Generate a new secret for an existing API key."""

    http_method_names = ["post"]

    def post(self, request, pk):
        api_key = get_object_or_404(ApiKey, pk=pk)
        api_key.rotate()
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("API key %(name)s rotated.") % {"name": api_key.name},
            source="web",
            data={"scopes": api_key.scopes},
        )
        return render(
            request,
            "core/api_key_created.html",
            {
                "api_key": api_key,
                "rotated": True,
                "nav": "settings",
                "page_title": _("API key rotated"),
                "page_subtitle": _("Copy it now: it will not be shown again."),
            },
        )


class ApiKeyDeleteView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        api_key = get_object_or_404(ApiKey, pk=pk)
        name = api_key.name
        api_key.delete()
        messages.success(
            request, _("API key “%(name)s” revoked.") % {"name": name}
        )
        from apps.history.models import HistoryEvent
        from apps.history.services import record

        record(
            HistoryEvent.EventType.SETTINGS,
            _("API key %(name)s revoked.") % {"name": name},
            source="web",
        )
        return redirect("core:settings")


class WebhookCreateView(PreservarrCreateView):
    model = Webhook
    form_class = WebhookForm
    nav = "settings"
    page_title = gettext_lazy("Add webhook")
    page_subtitle = gettext_lazy("Send notifications to an external service")
    cancel_url_name = "core:settings"
    success_url = reverse_lazy("core:settings")


class WebhookUpdateView(PreservarrUpdateView):
    model = Webhook
    form_class = WebhookForm
    nav = "settings"
    page_title = gettext_lazy("Edit webhook")
    page_subtitle = gettext_lazy("Endpoint, level and delivery settings")
    cancel_url_name = "core:settings"
    success_url = reverse_lazy("core:settings")


class WebhookDeleteView(PreservarrDeleteView):
    model = Webhook
    nav = "settings"
    page_title = gettext_lazy("Delete webhook")
    success_url = reverse_lazy("core:settings")
    success_message = gettext_lazy("Webhook deleted.")


class HealthLiveView(View):
    """Liveness probe: only checks that the web process responds."""

    http_method_names = ["get", "head"]

    def get(self, request, *args, **kwargs):
        return JsonResponse(
            {"status": "ok", "version": settings.PRESERVARR_VERSION}
        )


class HealthReadyView(View):
    """Readiness probe: checks database, cache and data directory access."""

    http_method_names = ["get", "head"]

    def get(self, request, *args, **kwargs):
        from apps.core.health import readiness_status

        ready, checks = readiness_status()
        return JsonResponse(
            {
                "status": "ok" if ready else "unavailable",
                "version": settings.PRESERVARR_VERSION,
                "checks": checks,
            },
            status=200 if ready else 503,
        )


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
                BackgroundJob.Status.WAITING,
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
        from apps.games.cache import catalogue_cache_version

        revision = str(catalogue_cache_version())
        payload["revision"] = revision
        if request.GET.get("revision") != revision:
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
    user_id = request.user.pk

    def snapshot():
        return cached_snapshot(
            ("notifications", user_id),
            lambda: notifications_snapshot(request),
            timeout=2.0,
        )

    return sse_response(snapshot_stream(snapshot, interval=3.0))
