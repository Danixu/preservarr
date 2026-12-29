import json
import re
import string
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Substr
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views import View
from django.views.generic import DetailView, ListView

from apps.core.db import close_old_connections
from apps.core.mixins import (
    PageMixin,
    PreservarrDeleteView,
    PreservarrUpdateView,
    SearchListView,
)
from apps.core.models import BackgroundJob, SearchDocument
from apps.core.search import search_object_ids
from apps.core.sse import cached_snapshot, snapshot_stream, sse_response
from apps.core.tasks import (
    active_cover_job,
    active_job,
    start_cover_update,
    start_indexer_search,
    start_library_scan,
    start_metadata_update,
    start_platform_auto_search,
)
from apps.dats.index import DatIndex
from apps.dats.mame_source import is_mame_platform
from apps.downloadclients.models import DownloadItem
from apps.games.cache import (
    cached_filtered_game_ids,
    cached_platform_alphabet,
    cached_platform_game_counts,
    cached_platforms_game_counts,
    invalidate_catalogue_cache,
)
from apps.games.covers import fetch_cover_for_game
from apps.games.forms import GameForm
from apps.games.models import Game
from apps.games.regions import catalogue_games
from apps.indexers.auto import queue_release_download
from apps.indexers.models import Indexer
from apps.indexers.services import Release
from apps.library.completion import (
    complete_game_from_owned,
    missing_files_for_game,
    refresh_games_completion,
    refresh_platform_completion,
)
from apps.library.duplicates import (
    apply_duplicate_plan,
    build_duplicate_plan,
    ignore_duplicate,
    iter_duplicate_plan_cleanup,
)
from apps.library.models import GameFile, GameFileMember, IgnoredDuplicate
from apps.library.parts import (
    game_has_files,
    game_is_incomplete,
    release_supplies_missing,
)
from apps.library.renaming import (
    apply_rename_plan,
    build_rename_plan,
    iter_rename_plan_apply,
)
from apps.platforms.models import MAME_SET_LAYOUT_CHOICES, Platform
from apps.platforms.sorting import (
    PLATFORM_SORT_CHOICES,
    normalize_platform_sort,
    platform_order_fields,
)

MISSING_STATUSES = (Game.Status.MISSING,)

# Remember the poster/table choice across platforms and sessions.
VIEW_COOKIE = "preservarr_games_view"
VIEW_COOKIE_MAX_AGE = 60 * 60 * 24 * 365


class GamePlatformIndexView(PageMixin, ListView):
    """Games section landing page: browse the catalogue by platform."""

    model = Platform
    template_name = "games/platform_index.html"
    paginate_by = 24
    nav = "games"
    page_title = gettext_lazy("Games")
    page_subtitle = gettext_lazy("Choose a platform to browse its catalogue")

    def get_sort(self) -> str:
        return normalize_platform_sort(self.request.GET.get("sort"))

    def get_queryset(self):
        queryset = Platform.objects.managed()
        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query) | Q(manufacturer__icontains=query)
            )
        return queryset.order_by(*platform_order_fields(self.get_sort()))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        platforms = list(context["object_list"])
        counts = cached_platforms_game_counts(platforms)
        for platform in platforms:
            values = counts.get(platform.pk, {})
            platform.game_count = values.get("total", 0)
            platform.owned_count = values.get("owned", 0)
            platform.missing_count = values.get("missing", 0)
            platform.downloading_count = values.get("downloading", 0)
            platform.incomplete_count = values.get("incomplete", 0)
        context.update(
            {
                "search_query": self.request.GET.get("q", ""),
                "manage_platforms_url": reverse("platforms:list"),
                "sort": self.get_sort(),
                "sort_choices": PLATFORM_SORT_CHOICES,
            }
        )
        return context


class PlatformGamesView(PageMixin, ListView):
    """Catalogue of a single platform with owned/missing/downloading filters."""

    model = Game
    template_name = "games/platform_games.html"
    paginate_by = 60
    per_page_options = (30, 60, 120, 240)
    nav = "games"

    def dispatch(self, request, *args, **kwargs):
        self.platform = get_object_or_404(
            Platform.objects.annotate(
                excluded_count=Count("excluded_games")
            ),
            pk=kwargs["pk"],
            managed=True,
        )
        # The catalogue listing always reflects the active 1G1R and version
        # filters, including owned games that storage keeps for safety.
        self._catalogue_ids = cached_filtered_game_ids(self.platform)
        return super().dispatch(request, *args, **kwargs)

    def base_queryset(self):
        return catalogue_games(self.platform, ids=self._catalogue_ids)

    def get_paginate_by(self, queryset):
        options = set(self.per_page_options)
        options.add(self.paginate_by)
        try:
            value = int(self.request.GET.get("per_page", ""))
        except (TypeError, ValueError):
            value = 0
        if value in options and value > 0:
            return value
        return self.paginate_by

    def get_active_filter(self) -> str:
        status = self.request.GET.get("status", "all")
        return status if status in {
            "all",
            "owned",
            "missing",
            "downloading",
            "unverified",
            "incomplete",
        } else "all"

    def get_active_region(self) -> str:
        region = self.request.GET.get("region", "").strip()
        return region if region in Game.Region.values else ""

    def get_view_mode(self) -> str:
        view = self.request.GET.get("view")
        if view not in {"posters", "table"}:
            view = self.request.COOKIES.get(VIEW_COOKIE, "table")
        return view if view in {"posters", "table"} else "table"

    def get_sort(self) -> tuple[str, str]:
        sort = self.request.GET.get("sort", "title")
        allowed = {
            "title",
            "region",
            "year",
            "status",
            "verified",
            "files",
        }
        if sort not in allowed:
            sort = "title"
        default_dir = "desc" if sort in {"verified", "files"} else "asc"
        direction = self.request.GET.get("dir", default_dir)
        if direction not in {"asc", "desc"}:
            direction = default_dir
        return sort, direction

    def _mark_search_state(self, games):
        for game in games:
            game.has_missing_parts = False
            game.missing_files_display = []
        owned = [
            game
            for game in games
            if getattr(game, "file_count", 0) and game.status != Game.Status.DOWNLOADING
        ]
        if owned:
            files_by_game: dict[int, list[GameFile]] = {}
            rows = GameFile.objects.filter(
                game_id__in=[game.pk for game in owned]
            ).only(
                "game_id",
                "file_name",
                "extension",
                "archive_member",
                "crc32",
                "validation",
            ).prefetch_related("members")
            for game_file in rows:
                files_by_game.setdefault(game_file.game_id, []).append(
                    game_file
                )
            index = DatIndex.for_platform(self.platform)
            for game in owned:
                game_files = files_by_game.get(game.pk, [])
                game.has_missing_parts = game_is_incomplete(
                    game,
                    files=game_files,
                    index=index,
                )
                game.missing_files_display = (
                    missing_files_for_game(
                        game, files=game_files, index=index
                    )
                    if game.has_missing_parts
                    else []
                )
        for game in games:
            game.search_disabled = bool(
                game.status == Game.Status.DOWNLOADING
                or (
                    getattr(game, "file_count", 0)
                    and not game.has_missing_parts
                )
            )

    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        view = self.request.GET.get("view")
        if view in {"posters", "table"}:
            response.set_cookie(
                VIEW_COOKIE,
                view,
                max_age=VIEW_COOKIE_MAX_AGE,
                samesite="Lax",
            )
        return response

    def filtered_queryset(self):
        """Base queryset with the active status and search filters applied."""
        if hasattr(self, "_filtered_games"):
            return self._filtered_games

        queryset = self.base_queryset()
        active_filter = self.get_active_filter()

        if active_filter == "owned":
            queryset = queryset.filter(status=Game.Status.OWNED)
        elif active_filter == "missing":
            queryset = queryset.filter(status__in=MISSING_STATUSES)
        elif active_filter == "downloading":
            queryset = queryset.filter(status=Game.Status.DOWNLOADING)
        elif active_filter == "unverified":
            queryset = queryset.filter(
                files__isnull=False,
                files__validation__in=[
                    GameFile.Validation.INVALID,
                    GameFile.Validation.UNVERIFIED,
                    GameFile.Validation.UNSUPPORTED,
                ],
            ).distinct()
        elif active_filter == "incomplete":
            queryset = queryset.filter(set_incomplete=True)

        region = self.get_active_region()
        if region:
            queryset = queryset.filter(region=region)

        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                pk__in=search_object_ids(SearchDocument.KIND_GAME, query)
            )
        self._filtered_games = queryset
        return self._filtered_games

    def get_queryset(self):
        queryset = self.filtered_queryset().select_related("platform").annotate(
            file_count=Count("files", distinct=True),
            valid_file_count=Count(
                "files",
                filter=Q(files__validation="valid"),
                distinct=True,
            ),
            invalid_file_count=Count(
                "files",
                filter=Q(files__validation="invalid"),
                distinct=True,
            ),
            unverified_file_count=Count(
                "files",
                filter=Q(files__validation="unverified"),
                distinct=True,
            ),
            unsupported_file_count=Count(
                "files",
                filter=Q(files__validation="unsupported"),
                distinct=True,
            ),
        )
        queryset = queryset.annotate(
            status_rank=Case(
                When(status=Game.Status.OWNED, then=Value(0)),
                When(status=Game.Status.DOWNLOADING, then=Value(1)),
                When(status=Game.Status.MISSING, then=Value(2)),
                When(status=Game.Status.IGNORED, then=Value(3)),
                default=Value(4),
                output_field=IntegerField(),
            ),
            verification_rank=Case(
                When(invalid_file_count__gt=0, then=Value(0)),
                When(file_count=0, then=Value(2)),
                When(valid_file_count=F("file_count"), then=Value(4)),
                When(valid_file_count__gt=0, then=Value(3)),
                When(unsupported_file_count=F("file_count"), then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
        )
        sort, direction = self.get_sort()
        descending = direction == "desc"
        primary = {
            "title": "sort_title",
            "region": "region",
            "year": "release_year",
            "status": "status_rank",
            "verified": "verification_rank",
            "files": "file_count",
        }[sort]
        if descending:
            primary = f"-{primary}"
        order = [primary]
        if sort != "title":
            order.extend(["sort_title", "title"])
        return queryset.order_by(*order)

    def build_alphabet(self, queryset, per_page: int) -> list[dict]:
        """First page for each starting letter, based on the sort order."""
        rows = (
            queryset.annotate(initial=Substr("sort_title", 1, 1))
            .values("initial")
            .annotate(total=Count("id"))
            .order_by("initial")
        )

        offsets: dict[str, int] = {}
        first_non_letter: int | None = None
        cursor = 0
        for row in rows:
            initial = (row["initial"] or "").lower()
            if "a" <= initial <= "z":
                offsets.setdefault(initial, cursor)
            elif first_non_letter is None:
                first_non_letter = cursor
            cursor += row["total"]

        entries = [
            {
                "label": gettext_lazy("#"),
                "page": (
                    first_non_letter // per_page + 1
                    if first_non_letter is not None
                    else None
                ),
            }
        ]
        for letter in string.ascii_uppercase:
            offset = offsets.get(letter.lower())
            entries.append(
                {
                    "label": letter,
                    "page": offset // per_page + 1 if offset is not None else None,
                }
            )
        return entries

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        counts = cached_platform_game_counts(self.platform)
        sort, sort_dir = self.get_sort()
        params = self.request.GET.copy()
        params.pop("view", None)
        params.pop("page", None)
        params.pop("sort", None)
        params.pop("dir", None)
        sort_query = params.urlencode()

        view_params = self.request.GET.copy()
        view_params.pop("view", None)
        view_params.pop("page", None)
        view_query = view_params.urlencode()

        page_params = self.request.GET.copy()
        page_params.pop("page", None)
        page_params.pop("letter", None)
        pagination_query = page_params.urlencode()

        per_page = self.get_paginate_by(self.filtered_queryset())
        alphabet_signature = "|".join(
            (
                self.get_active_filter(),
                self.get_active_region(),
                self.request.GET.get("q", "").strip(),
                str(per_page or 1),
                sort,
                sort_dir,
            )
        )
        alphabet = cached_platform_alphabet(
            self.platform,
            alphabet_signature,
            lambda: self.build_alphabet(
                self.filtered_queryset(), per_page or 1
            ),
        )
        page_obj = context.get("page_obj")
        page_letters: set[str] = set()
        if page_obj is not None:
            page_games = list(page_obj.object_list)
            self._mark_search_state(page_games)
            page_obj.object_list = page_games
            for game in page_games:
                initial = (game.sort_title or "")[:1].lower()
                page_letters.add(
                    initial if "a" <= initial <= "z" else "#"
                )
        for entry in alphabet:
            if entry["label"] == "#":
                entry["active"] = "#" in page_letters
            else:
                entry["active"] = entry["label"].lower() in page_letters

        context.update(
            {
                "platform": self.platform,
                "is_mame": is_mame_platform(self.platform),
                "mame_layout_choices": MAME_SET_LAYOUT_CHOICES,
                "counts": counts,
                "active_filter": self.get_active_filter(),
                "region_filter": self.get_active_region(),
                "region_choices": Game.Region.choices,
                "view_mode": self.get_view_mode(),
                "per_page": per_page,
                "per_page_options": sorted(
                    set((*self.per_page_options, self.paginate_by))
                ),
                "query_string": sort_query,
                "view_query": view_query,
                "sort": sort,
                "sort_dir": sort_dir,
                "show_alphabet": sort == "title" and sort_dir == "asc",
                "pagination_query": pagination_query,
                "page_link_prefix": f"?{pagination_query}&" if pagination_query else "?",
                "alphabet": alphabet,
                "search_query": self.request.GET.get("q", ""),
                "cover_job": active_cover_job(self.platform),
                "metadata_job": active_job(
                    self.platform, BackgroundJob.Kind.METADATA
                ),
                "scan_job": active_job(
                    self.platform, BackgroundJob.Kind.SCAN
                ),
                "excluded_count": self.platform.excluded_count,
                "page_title": self.platform.name,
                "page_subtitle": _("Browse the platform catalogue"),
            }
        )
        return context


class GameSearchView(SearchListView):
    model = Game
    nav = "games"
    page_title = gettext_lazy("Search games")
    page_subtitle = gettext_lazy("Results across every platform")
    search_fields = ["title", "short_name", "developer", "publisher", "platform__name"]
    select_related = ["platform"]
    empty_message = gettext_lazy("Search for a game by title, platform, developer or publisher.")
    columns = [
        {"label": gettext_lazy("Game"), "field": "title", "subfield": "platform.name"},
        {"label": gettext_lazy("Region"), "field": "region"},
        {"label": gettext_lazy("Year"), "field": "release_year"},
        {"label": gettext_lazy("Status"), "field": "display_status_label", "kind": "badge"},
        {"label": gettext_lazy("Files"), "field": "file_count", "kind": "number"},
        {"label": gettext_lazy("Size"), "field": "total_size", "kind": "bytes"},
    ]

    def get_queryset(self):
        queryset = (
            Game.objects.select_related("platform")
            .annotate(
                file_count=Count("files", distinct=True),
                total_size=Sum("files__size_bytes"),
            )
            .order_by("sort_title", "title")
        )
        query = self.request.GET.get("q", "").strip()
        if not query:
            return queryset.none()
        if re.fullmatch(r"[0-9a-fA-F]{8}", query):
            return queryset.filter(
                files__crc32__iexact=query
            ).distinct()
        if re.fullmatch(r"[0-9a-fA-F]{32}", query):
            return queryset.filter(files__md5__iexact=query).distinct()
        if re.fullmatch(r"[0-9a-fA-F]{40}", query):
            return queryset.filter(files__sha1__iexact=query).distinct()
        return queryset.filter(
            pk__in=search_object_ids(SearchDocument.KIND_GAME, query)
        )


def _game_detail_context(game: Game) -> dict:
    from apps.dats.mame_catalogue import arcade_dependency_context
    from apps.library.arcade import (
        arcade_container_game,
        arcade_disks,
        arcade_missing_disk_names,
        arcade_missing_member_names,
        arcade_missing_sample_names,
        arcade_sample_set,
    )

    files = list(
        game.files.select_related("root").prefetch_related("members")
    )
    arcade = arcade_dependency_context(game)
    if arcade is not None and arcade.get("layout") == "merged" and not files:
        container = arcade_container_game(game)
        if container.pk != game.pk:
            files = list(
                container.files.select_related("root").prefetch_related(
                    "members"
                )
            )
    has_missing_parts = bool(
        files and game_is_incomplete(game, files=files)
    )
    missing_files = (
        missing_files_for_game(game, files=files)
        if has_missing_parts
        else []
    )
    if arcade is not None:
        arcade_files = []
        totals = {
            "total": 0,
            "valid": 0,
            "missing": 0,
            "extra": 0,
            "hash_mismatch": 0,
            "size_mismatch": 0,
            "nodump": 0,
            "optional_missing": 0,
            "unknown": 0,
            "mismatch": 0,
            "issues": 0,
        }
        for game_file in files:
            members = list(game_file.members.all())
            counts = game_file.member_counts
            for key in totals:
                totals[key] += counts.get(key, 0)
            arcade_files.append(
                {
                    "file": game_file,
                    "counts": counts,
                    "members": members,
                    "missing_members": [
                        member
                        for member in members
                        if member.status == GameFileMember.Status.MISSING
                    ],
                    "extra_members": [
                        member
                        for member in members
                        if member.status == GameFileMember.Status.EXTRA
                    ],
                    "mismatch_members": [
                        member
                        for member in members
                        if member.status
                        in {
                            GameFileMember.Status.HASH_MISMATCH,
                            GameFileMember.Status.SIZE_MISMATCH,
                        }
                    ],
                    "unknown_members": [
                        member
                        for member in members
                        if member.status == GameFileMember.Status.UNKNOWN
                    ],
                }
            )
        arcade["files"] = arcade_files
        missing_disks = list(
            arcade_missing_disk_names(game, files=files)
        )
        missing_names = list(
            arcade_missing_member_names(game, files=files)
        )
        disk_names = {disk.name for disk in arcade_disks(game)}
        sample_set, sample_names = arcade_sample_set(game)
        missing_samples = list(arcade_missing_sample_names(game))
        arcade["missing_disks"] = missing_disks
        arcade["missing_rom_members"] = [
            name for name in missing_names if name not in disk_names
        ]
        arcade["sample_set"] = sample_set
        arcade["sample_names"] = list(sample_names)
        arcade["missing_samples"] = missing_samples
        valid_files = sum(
            1
            for game_file in files
            if game_file.validation == GameFile.Validation.VALID
        )
        if not files:
            status, label, badge = (
                "empty",
                _("No archive"),
                "muted",
            )
        elif missing_names or missing_samples:
            status, label, badge = (
                "incomplete",
                _("Incomplete set"),
                "danger",
            )
        elif valid_files == len(files):
            status, label, badge = (
                "complete",
                _("Complete set"),
                "success",
            )
        elif valid_files:
            status, label, badge = (
                "partial",
                _("Partial set"),
                "warning",
            )
        elif any(
            game_file.validation == GameFile.Validation.INVALID
            for game_file in files
        ):
            status, label, badge = (
                "incomplete",
                _("Incomplete set"),
                "danger",
            )
        else:
            status, label, badge = (
                "unverified",
                _("Unverified set"),
                "muted",
            )
        arcade["completeness"] = {
            "status": status,
            "label": label,
            "badge": badge,
            "counts": totals,
        }
    return {
        "files": files,
        "has_missing_parts": has_missing_parts,
        "missing_files": missing_files,
        "search_disabled": bool(files) and not has_missing_parts,
        "related_games": catalogue_games(game.platform)
        .exclude(pk=game.pk)
        .select_related("platform")[:6],
        "arcade": arcade,
    }


class GameDetailView(PageMixin, DetailView):
    model = Game
    template_name = "games/detail.html"
    nav = "games"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        game = self.object
        context.update(_game_detail_context(game))
        context.update(
            {
                "page_title": game.title,
                "page_subtitle": f"{game.platform.name} · {game.get_region_display()}",
                "edit_form": GameForm(instance=game),
                "edit_modal_open": self.request.GET.get("edit") == "1",
            }
        )
        return context


class GameFileDeleteFromDiskView(View):
    http_method_names = ["post"]

    def post(self, request, pk, file_pk):
        from apps.core.models import AppSetting

        game = get_object_or_404(Game, pk=pk)
        game_file = get_object_or_404(GameFile, pk=file_pk, game=game)
        root = Path(game_file.root.path).resolve()
        path = game_file.full_path.resolve()
        if not path.is_relative_to(root):
            messages.error(
                request, _("The file is outside its library root.")
            )
            return redirect(game.get_absolute_url())

        siblings = GameFile.objects.filter(
            root=game_file.root,
            relative_path=game_file.relative_path,
        )
        records = siblings.count()
        try:
            path.unlink()
        except FileNotFoundError:
            messages.warning(
                request,
                _("%(file)s was already missing from disk.")
                % {"file": game_file.file_name},
            )
        except OSError as exc:
            messages.error(
                request,
                _("Could not delete %(file)s: %(error)s")
                % {"file": game_file.file_name, "error": exc},
            )
            return redirect(game.get_absolute_url())
        else:
            suffix = (
                f" and removed {records} file records"
                if records > 1
                else ""
            )
            messages.success(
                request,
                _("Deleted %(file)s from disk%(suffix)s.")
                % {"file": game_file.file_name, "suffix": suffix},
            )

        siblings.delete()
        if not game.files.exists():
            fields = {"status": Game.Status.MISSING}
            if AppSetting.get_solo().unmonitor_deleted:
                fields["monitored"] = False
            Game.objects.filter(pk=game.pk).update(**fields)
        refresh_platform_completion(game.platform, game_ids={game.pk})
        return redirect(game.get_absolute_url())


class GameCompleteSetView(View):
    """Copy missing files from another owned game in the same family."""

    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(
            Game.objects.select_related("platform"), pk=pk
        )
        result = complete_game_from_owned(game)
        refresh_platform_completion(game.platform, game_ids={game.pk})
        if result.errors:
            messages.warning(
                request,
                _("Some files could not be copied: %(errors)s")
                % {"errors": "; ".join(result.errors[:5])},
            )
        if result.written:
            messages.success(
                request,
                ngettext(
                    "Copied %(count)s missing file from another owned game.",
                    "Copied %(count)s missing files from other owned games.",
                    len(result.written),
                )
                % {"count": len(result.written)},
            )
        elif not result.errors:
            messages.info(
                request,
                _(
                    "No other owned game in this family has the missing "
                    "files."
                ),
            )
        return redirect(game.get_absolute_url())


class GameReleaseSearchView(PageMixin, View):
    """Show direct-download releases found for one game."""

    def get(self, request, pk):
        from django.shortcuts import render

        game = get_object_or_404(
            Game.objects.select_related("platform"), pk=pk
        )
        job, _started = start_indexer_search(game, request.user)
        return render(
            request,
            "games/releases.html",
            {
                "nav": "games",
                "game": game,
                "search_job": job,
                "page_title": _("Releases for %(title)s") % {"title": game.title},
                "page_subtitle": _("%(platform)s · downloads") % {"platform": game.platform.name},
            },
        )


def _redirect_back(request, fallback: str):
    target = request.POST.get("next")
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(target)
    return redirect(fallback)


def _download_summary(item):
    if item is None:
        return None
    return {
        "id": item.pk,
        "title": item.title,
        "target_file": item.target_file or item.title,
        "status": item.status,
        "status_label": item.get_status_display(),
        "progress": item.progress,
        "game": item.game.title if item.game_id else "",
        "hash": (item.external_id or "").lower(),
    }


def release_search_payload(job: BackgroundJob) -> dict:
    close_old_connections()
    data = job.data or {}
    game = Game.objects.filter(pk=data.get("game_id")).first()
    existing_items = (
        list(
            DownloadItem.objects.filter(game=game)
            .exclude(status=DownloadItem.Status.FAILED)
            .order_by("-added_at")
        )
        if game is not None
        else []
    )
    # Torrents already in the queue, even for another game. Matching releases
    # can reuse them instead of adding a duplicate torrent, and the user sees
    # their real state (queued, downloading, progress).
    torrent_items = list(
        DownloadItem.objects.exclude(
            status__in=[
                DownloadItem.Status.FAILED,
                DownloadItem.Status.SKIPPED,
            ]
        )
        .exclude(external_id="")
        .select_related("game")
        .order_by("-added_at")[:200]
    )
    return {
        "status": job.status,
        "message": job.message,
        "current": data.get("current", ""),
        "statuses": data.get("statuses", {}),
        "indexers": data.get("indexers", []),
        "releases": data.get("releases", []),
        "errors": data.get("errors", []),
        "progress_current": job.progress_current,
        "progress_total": job.progress_total,
        "existing_download": (
            _download_summary(existing_items[0]) if existing_items else None
        ),
        "existing_downloads": [
            _download_summary(item) for item in existing_items
        ],
        "torrent_downloads": [
            _download_summary(item) for item in torrent_items
        ],
    }


def _release_search_job(request, pk, job_id):
    game = get_object_or_404(Game, pk=pk)
    job = get_object_or_404(
        BackgroundJob,
        pk=job_id,
        kind=BackgroundJob.Kind.SEARCH,
        user=request.user,
        platform=game.platform,
    )
    return job


class GameReleaseSearchStartView(View):
    http_method_names = ["get"]

    def get(self, request, pk):
        game = get_object_or_404(
            Game.objects.select_related("platform"), pk=pk
        )
        job, _started = start_indexer_search(game, request.user)
        return JsonResponse(
            {
                "job_id": job.pk,
                "status_url": reverse(
                    "games:release_search_status",
                    args=[game.pk, job.pk],
                ),
                "events_url": reverse(
                    "games:release_search_events",
                    args=[game.pk, job.pk],
                ),
                "download_url": reverse(
                    "games:release_download", args=[game.pk]
                ),
                "cancel_url": reverse("core:job_cancel"),
            }
        )


class GameReleaseSearchStatusView(View):
    """Fallback JSON progress for clients without EventSource."""

    http_method_names = ["get"]

    def get(self, request, pk, job_id):
        job = _release_search_job(request, pk, job_id)
        return JsonResponse(release_search_payload(job))


@login_required
def platform_games_events(request, pk):
    platform = get_object_or_404(Platform, pk=pk, managed=True)
    ids = []
    for value in request.GET.get("ids", "").split(","):
        if value.isdigit():
            ids.append(int(value))
    ids = ids[:200]

    def snapshot():
        close_old_connections()
        games = (
            Game.objects.filter(platform=platform, pk__in=ids)
            .annotate(
                file_count=Count("files", distinct=True),
                valid_file_count=Count(
                    "files",
                    filter=Q(files__validation=GameFile.Validation.VALID),
                    distinct=True,
                ),
                invalid_file_count=Count(
                    "files",
                    filter=Q(
                        files__validation=GameFile.Validation.INVALID
                    ),
                    distinct=True,
                ),
                unverified_file_count=Count(
                    "files",
                    filter=Q(
                        files__validation=GameFile.Validation.UNVERIFIED
                    ),
                    distinct=True,
                ),
                unsupported_file_count=Count(
                    "files",
                    filter=Q(
                        files__validation=GameFile.Validation.UNSUPPORTED
                    ),
                    distinct=True,
                ),
            )
            .order_by("pk")
        )
        counts = cached_platform_game_counts(platform)
        return {
            "games": [
                {
                    "id": game.pk,
                    "status": game.status,
                    "status_label": game.display_status_label,
                    "status_badge": game.display_status_badge,
                    "file_count": game.file_count,
                    "verification_status": game.verification_status,
                }
                for game in games
            ],
            "counts": counts,
        }

    return sse_response(
        snapshot_stream(
            lambda: cached_snapshot(
                ("platform-games", platform.pk, tuple(ids)),
                snapshot,
                timeout=3.0,
            ),
            interval=3.0,
        )
    )


@login_required
def platform_index_events(request):
    ids = []
    for value in request.GET.get("ids", "").split(","):
        if value.isdigit():
            ids.append(int(value))
    ids = ids[:100]

    def snapshot():
        close_old_connections()
        platforms = Platform.objects.filter(
            pk__in=ids, managed=True
        ).order_by("pk")
        platforms = list(platforms)
        counts = cached_platforms_game_counts(platforms)
        return {
            "platforms": [
                {
                    "id": platform.pk,
                    "game_count": counts.get(platform.pk, {}).get(
                        "total", 0
                    ),
                    "owned_count": counts.get(platform.pk, {}).get(
                        "owned", 0
                    ),
                    "missing_count": counts.get(platform.pk, {}).get(
                        "missing", 0
                    ),
                    "downloading_count": counts.get(platform.pk, {}).get(
                        "downloading", 0
                    ),
                    "incomplete_count": counts.get(platform.pk, {}).get(
                        "incomplete", 0
                    ),
                }
                for platform in platforms
            ]
        }

    return sse_response(
        snapshot_stream(
            lambda: cached_snapshot(
                ("platform-index", tuple(ids)),
                snapshot,
                timeout=5.0,
            ),
            interval=5.0,
        )
    )


@login_required
def release_search_events(request, pk, job_id):
    job = _release_search_job(request, pk, job_id)

    def snapshot():
        job.refresh_from_db()
        return release_search_payload(job)

    return sse_response(snapshot_stream(snapshot, interval=1.5))


def _release_response(
    request, game, message, *, ok=True, status=200
):
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": ok, "message": message}, status=status)
    if ok:
        messages.success(request, message)
    else:
        messages.error(request, message)
    return redirect(game.get_absolute_url())


class GameReleaseDownloadView(View):
    """Queue a direct download for a release chosen by the user."""

    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(
            Game.objects.select_related("platform"), pk=pk
        )
        has_files = game_has_files(game)
        incomplete = game_is_incomplete(game) if has_files else False
        if has_files and not incomplete:
            return _release_response(
                request,
                game,
                _("%(game)s already has files in the library.")
                % {"game": game.title},
            )
        url = request.POST.get("url", "").strip()
        indexer = get_object_or_404(
            Indexer, pk=request.POST.get("indexer_id"), enabled=True
        )
        parsed = urlsplit(url)
        base = urlsplit(indexer.base_url)
        host = (parsed.hostname or "").lower()
        base_host = (base.hostname or "").lower()
        is_magnet = parsed.scheme == "magnet"
        is_torrent = indexer.protocol == Indexer.Protocol.TORRENT
        if not is_magnet and (
            parsed.scheme not in {"http", "https"}
            or not host
            or not base_host
            or not (host == base_host or host.endswith(f".{base_host}"))
        ):
            return _release_response(
                request,
                game,
                "That download URL is not valid.",
                ok=False,
                status=400,
            )
        if is_torrent and not is_magnet and not url:
            return _release_response(
                request,
                game,
                "That torrent URL is not valid.",
                ok=False,
                status=400,
            )

        filename = unquote(parsed.path.rsplit("/", 1)[-1])
        if not filename:
            filename = request.POST.get("title", "").strip() or "download"
        size = request.POST.get("size") or ""
        release = Release(
            indexer_id=indexer.pk,
            indexer_name=indexer.name,
            title=request.POST.get("title", "").strip() or filename,
            url=url,
            filename=filename,
            size=int(size) if size.isdigit() else None,
            protocol=indexer.protocol,
        )

        if has_files and not release_supplies_missing(game, release):
            return _release_response(
                request,
                game,
                _("%(game)s already has files in the library.")
                % {"game": game.title},
            )

        try:
            _job, status = queue_release_download(
                game, release, request.user
            )
        except Exception as exc:  # noqa: BLE001 - report to the UI
            return _release_response(
                request,
                game,
                f"Could not queue the download: {exc}",
                ok=False,
                status=500,
            )

        messages_by_status = {
            "already": _("%(game)s already has files in the library.")
            % {"game": game.title},
            "queued": _("This file is already in the download queue."),
            "no_client": _(
                "Configure an enabled qBittorrent client before sending "
                "torrents."
            ),
            "torrent_reuse": _(
                "File added to the existing torrent for %(game)s."
            )
            % {"game": game.title},
            "torrent_new": _(
                "Torrent queued for %(game)s; qBittorrent will download "
                "only the selected file."
            )
            % {"game": game.title},
            "direct": _(
                "Download queued for %(game)s. You will be notified "
                "when it finishes."
            )
            % {"game": game.title},
            "direct_running": _(
                "A download for %(game)s is already running."
            )
            % {"game": game.title},
        }
        message = messages_by_status.get(
            status, _("Download status: %(status)s.") % {"status": status}
        )
        ok = status not in {"no_client"}
        return _release_response(
            request,
            game,
            message,
            ok=ok,
            status=200 if ok else 400,
        )


class GameAutoSearchView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(
            Game.objects.select_related("platform"), pk=pk
        )
        if game_has_files(game) and not game_is_incomplete(game):
            messages.info(
                request,
                _("%(game)s already has files in the library.")
                % {"game": game.title},
            )
            return _redirect_back(request, game.get_absolute_url())
        if DownloadItem.objects.filter(game=game).exclude(
            status=DownloadItem.Status.FAILED
        ).exists():
            messages.info(
                request,
                _("%(game)s already has a download in the queue.")
                % {"game": game.title},
            )
            return _redirect_back(request, game.get_absolute_url())
        _job, started = start_indexer_search(
            game, request.user, auto=True
        )
        if started:
            messages.success(
                request,
                _(
                    "Automatic search queued for %(game)s. The best release "
                    "will be downloaded automatically."
                )
                % {"game": game.title},
            )
        else:
            messages.info(
                request,
                _("An automatic search for %(game)s is already running.")
                % {"game": game.title},
            )
        return _redirect_back(request, game.get_absolute_url())


class PlatformAutoSearchView(View):
    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        _job, started = start_platform_auto_search(platform, request.user)
        if started:
            messages.success(
                request,
                _(
                    "Automatic search queued for the missing monitored games "
                    "of %(platform)s."
                )
                % {"platform": platform.name},
            )
        else:
            messages.info(
                request,
                _("An automatic search for %(platform)s is already running.")
                % {"platform": platform.name},
            )
        return redirect("games:platform", pk=platform.pk)


class GameCoverUpdateView(View):
    """Download or force-refresh the cover of a single game."""

    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(Game, pk=pk)
        force = request.POST.get("force") == "1"
        had_cover = bool(game.cover_url)
        updated = fetch_cover_for_game(game, force=force)

        if updated:
            messages.success(
                request,
                _("Cover updated for %(game)s.") % {"game": game.title}
                if force
                else _("Cover added for %(game)s.") % {"game": game.title},
            )
        elif force and had_cover and not game.cover_url:
            messages.warning(
                request,
                _("The broken cover was removed, but no replacement was found."),
            )
        elif force:
            messages.info(
                request,
                _("No alternative cover found for %(game)s.")
                % {"game": game.title},
            )
        elif game.cover_url:
            messages.info(
                request,
                _("%(game)s already has a cover.") % {"game": game.title},
            )
        else:
            messages.warning(
                request,
                _("No cover found for %(game)s.") % {"game": game.title},
            )
        return redirect("games:detail", pk=game.pk)


class GameUpdateView(PreservarrUpdateView):
    model = Game
    form_class = GameForm
    nav = "games"
    template_name = "games/detail.html"
    cancel_url_name = "games:list"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        game = self.object
        context.update(_game_detail_context(game))
        context.update(
            {
                "page_title": game.title,
                "page_subtitle": (
                    f"{game.platform.name} · {game.get_region_display()}"
                ),
                "edit_form": context.get("form"),
                "edit_modal_open": True,
            }
        )
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        fetch_cover_for_game(self.object)
        return response


class PlatformCoverUpdateView(View):
    """Queue a cover update for every game on a platform."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        job, started = start_cover_update(platform, request.user)
        if started:
            messages.success(
                request,
                _(
                    "Updating covers for every game on %(platform)s in the "
                    "background. You will be notified when it finishes."
                )
                % {"platform": platform.name},
            )
        else:
            messages.info(
                request,
                _("A cover update is already running for %(platform)s.")
                % {"platform": platform.name},
            )
        return redirect("games:platform", pk=platform.pk)


class PlatformScanView(View):
    """Queue a disk scan for every folder of a platform."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        full = request.POST.get("full") == "1"
        job, started = start_library_scan(platform, request.user, full=full)
        if started:
            if full:
                message = _(
                    "Running a full scan of %(platform)s in the background. "
                    "Every indexed file will be verified again."
                ) % {"platform": platform.name}
            else:
                message = _(
                    "Scanning the library folder of %(platform)s in the "
                    "background. You will be notified when it finishes."
                ) % {"platform": platform.name}
            messages.success(request, message)
        else:
            messages.info(
                request,
                _("A library scan is already running for %(platform)s.")
                % {"platform": platform.name},
            )
        return redirect("games:platform", pk=platform.pk)


class PlatformMetadataUpdateView(View):
    """Queue a metadata refresh for every game on a platform."""

    http_method_names = ["post"]

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        job, started = start_metadata_update(platform, request.user)
        if started:
            messages.success(
                request,
                _(
                    "Updating metadata for every game on %(platform)s in the "
                    "background. You will be notified when it finishes."
                )
                % {"platform": platform.name},
            )
        else:
            messages.info(
                request,
                _("A metadata update is already running for %(platform)s.")
                % {"platform": platform.name},
            )
        return redirect("games:platform", pk=platform.pk)


class PlatformRenamePreviewView(View):
    """Return the rename plan for a platform so the UI can show a preview."""

    http_method_names = ("get",)

    def get(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        plan = build_rename_plan(platform)
        return JsonResponse(
            {
                "platform": platform.name,
                "counts": plan["counts"],
                "items": plan["items"],
            }
        )


class PlatformRenameApplyView(View):
    """Rename every ROM file of a platform following the preview plan."""

    http_method_names = ("post",)

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            language = translation.get_language()

            def stream():
                with translation.override(language):
                    for event in iter_rename_plan_apply(platform):
                        yield (
                            json.dumps(
                                event,
                                ensure_ascii=False,
                                separators=(",", ":"),
                                default=str,
                            )
                            + "\n"
                        )

            response = StreamingHttpResponse(
                stream(), content_type="application/x-ndjson"
            )
            response["Cache-Control"] = "no-cache"
            response["X-Accel-Buffering"] = "no"
            return response

        result = apply_rename_plan(platform)

        if result["renamed"]:
            messages.success(
                request,
                ngettext(
                    "Renamed %(count)s file on %(platform)s.",
                    "Renamed %(count)s files on %(platform)s.",
                    result["renamed"],
                )
                % {"count": result["renamed"], "platform": platform.name},
            )
        else:
            messages.info(request, _("No files needed renaming."))

        if result["failed"]:
            messages.warning(
                request,
                ngettext(
                    "%(count)s file could not be renamed.",
                    "%(count)s files could not be renamed.",
                    result["failed"],
                )
                % {"count": result["failed"]},
            )
        return redirect("games:platform", pk=platform.pk)


class PlatformDuplicatesPreviewView(View):
    """Return owned duplicate releases so the UI can show them first."""

    http_method_names = ("get",)

    def get(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        plan = build_duplicate_plan(platform)
        return JsonResponse(
            {
                "platform": platform.name,
                "counts": plan["counts"],
                "items": plan["items"],
            }
        )


class PlatformDuplicatesApplyView(View):
    """Delete the lower-priority duplicate releases of a platform."""

    http_method_names = ("post",)

    def post(self, request, pk):
        from apps.core.templatetags.preservarr import human_bytes

        platform = get_object_or_404(Platform, pk=pk, managed=True)
        selected_keys = (
            request.POST.getlist("items")
            if request.POST.get("selection") == "1"
            else None
        )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            language = translation.get_language()

            def stream():
                with translation.override(language):
                    for event in iter_duplicate_plan_cleanup(
                        platform, selected_keys=selected_keys
                    ):
                        yield (
                            json.dumps(
                                event,
                                ensure_ascii=False,
                                separators=(",", ":"),
                                default=str,
                            )
                            + "\n"
                        )

            response = StreamingHttpResponse(
                stream(), content_type="application/x-ndjson"
            )
            response["Cache-Control"] = "no-cache"
            response["X-Accel-Buffering"] = "no"
            return response

        result = apply_duplicate_plan(
            platform, selected_keys=selected_keys
        )
        if result["deleted_releases"] or result["deleted_files"]:
            messages.success(
                request,
                ngettext(
                    "Removed %(releases)s duplicate release and deleted "
                    "%(files)s file (%(size)s) from %(platform)s.",
                    "Removed %(releases)s duplicate releases and deleted "
                    "%(files)s files (%(size)s) from %(platform)s.",
                    result["deleted_releases"] or result["deleted_files"],
                )
                % {
                    "releases": result["deleted_releases"],
                    "files": result["deleted_files"],
                    "size": human_bytes(result["bytes_freed"]),
                    "platform": platform.name,
                },
            )
        else:
            messages.info(
                request,
                _("No duplicate releases needed removing."),
            )
        if result["failed"]:
            messages.warning(
                request,
                ngettext(
                    "%(count)s duplicate file could not be deleted.",
                    "%(count)s duplicate files could not be deleted.",
                    result["failed"],
                )
                % {"count": result["failed"]},
            )
        return redirect("games:platform", pk=platform.pk)


class PlatformDuplicatesIgnoreView(View):
    """Persistently ignore one duplicate cleanup suggestion."""

    http_method_names = ("post",)

    def post(self, request, pk):
        platform = get_object_or_404(Platform, pk=pk, managed=True)
        key = request.POST.get("key", "").strip()
        if not key:
            return JsonResponse(
                {"ok": False, "error": _("Missing duplicate key.")},
                status=400,
            )
        existing = IgnoredDuplicate.objects.filter(
            platform=platform, key=key
        ).exists()
        ignored = (
            ignore_duplicate(platform, key)
            if not existing
            else IgnoredDuplicate.objects.filter(
                platform=platform, key=key
            ).first()
        )
        if ignored is None:
            return JsonResponse(
                {"ok": False, "error": _("Duplicate no longer available.")},
                status=404,
            )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": True, "key": key})
        messages.info(
            request,
            _("This duplicate will be ignored in future cleanups."),
        )
        return redirect("games:platform", pk=platform.pk)


class GameBulkMonitorView(View):
    http_method_names = ["post"]

    def post(self, request):
        ids = [
            int(value)
            for value in request.POST.getlist("ids")
            if str(value).isdigit()
        ]
        monitor = request.POST.get("monitor") == "1"
        games = Game.objects.filter(pk__in=ids)
        count = games.count()
        if count:
            games.update(monitored=monitor)
            invalidate_catalogue_cache()
            messages.success(
                request,
                (
                    ngettext(
                        "Marked %(count)s game as monitored.",
                        "Marked %(count)s games as monitored.",
                        count,
                    )
                    if monitor
                    else ngettext(
                        "Unmonitored %(count)s game.",
                        "Unmonitored %(count)s games.",
                        count,
                    )
                )
                % {"count": count},
            )
        else:
            messages.info(request, _("Select at least one game."))
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:list")


class GameBulkStatusView(View):
    http_method_names = ["post"]

    def post(self, request):
        ids = [
            int(value)
            for value in request.POST.getlist("ids")
            if str(value).isdigit()
        ]
        status = request.POST.get("status")
        if status not in {Game.Status.IGNORED, Game.Status.MISSING}:
            messages.error(request, _("Unknown status."))
            return redirect("games:list")
        games = Game.objects.filter(pk__in=ids)
        count = games.count()
        if count:
            updates = {"status": status}
            if status == Game.Status.IGNORED:
                updates["monitored"] = False
            games.update(**updates)
            invalidate_catalogue_cache()
            messages.success(
                request,
                _("Updated %(count)s games.") % {"count": count},
            )
        else:
            messages.info(request, _("Select at least one game."))
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:list")


def _delete_game_files_from_disk(games) -> tuple[int, int, list[str]]:
    """Delete library files linked to ``games``; return stats and errors."""
    files = list(
        GameFile.objects.filter(game__in=games).select_related(
            "root", "game"
        )
    )
    deleted = 0
    missing = 0
    errors: list[str] = []
    seen: set[tuple[int, str]] = set()
    for game_file in files:
        key = (game_file.root_id, game_file.relative_path)
        if key in seen:
            continue
        seen.add(key)
        root = Path(game_file.root.path).resolve()
        path = game_file.full_path.resolve()
        if not path.is_relative_to(root):
            errors.append(
                f"{game_file.file_name}: outside its library root"
            )
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            missing += 1
        except OSError as exc:
            errors.append(f"{game_file.file_name}: {exc}")
        else:
            deleted += 1
    return deleted, missing, errors


class GameBulkDeleteFilesView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.core.models import AppSetting

        ids = [
            int(value)
            for value in request.POST.getlist("ids")
            if str(value).isdigit()
        ]
        games = Game.objects.filter(pk__in=ids)
        files = list(
            GameFile.objects.filter(game__in=games).select_related(
                "root", "game"
            )
        )
        deleted = 0
        missing = 0
        errors = []
        seen: set[tuple[int, str]] = set()
        for game_file in files:
            key = (game_file.root_id, game_file.relative_path)
            if key in seen:
                continue
            seen.add(key)
            root = Path(game_file.root.path).resolve()
            path = game_file.full_path.resolve()
            if not path.is_relative_to(root):
                errors.append(
                    f"{game_file.file_name}: outside its library root"
                )
                continue
            try:
                path.unlink()
            except FileNotFoundError:
                missing += 1
            except OSError as exc:
                errors.append(f"{game_file.file_name}: {exc}")
                continue
            else:
                deleted += 1
            GameFile.objects.filter(
                root_id=game_file.root_id,
                relative_path=game_file.relative_path,
            ).delete()

        remaining = Game.objects.filter(
            pk__in=ids, files__isnull=True
        )
        fields = {"status": Game.Status.MISSING}
        if AppSetting.get_solo().unmonitor_deleted:
            fields["monitored"] = False
        updated = remaining.update(**fields)
        refresh_games_completion(ids)
        if deleted or missing:
            invalidate_catalogue_cache()
            messages.success(
                request,
                _(
                    "Deleted %(deleted)s files from disk; %(missing)s were "
                    "already missing. %(games)s games marked as missing."
                )
                % {
                    "deleted": deleted,
                    "missing": missing,
                    "games": updated,
                },
            )
        else:
            messages.info(request, _("No files were deleted."))
        if errors:
            messages.warning(
                request,
                _("Some files could not be deleted: %(errors)s")
                % {"errors": "; ".join(errors[:5])},
            )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:list")


class GameBulkDeleteView(View):
    http_method_names = ["post"]

    def post(self, request):
        from apps.games.exclusions import exclude_games

        ids = [
            int(value)
            for value in request.POST.getlist("ids")
            if str(value).isdigit()
        ]
        delete_files = request.POST.get("delete_files") in {
            "1",
            "on",
            "true",
            "yes",
        }
        games = list(Game.objects.filter(pk__in=ids))
        count = len(games)
        if not count:
            messages.info(request, _("Select at least one game."))
        else:
            deleted_files = 0
            missing_files = 0
            file_errors: list[str] = []
            if delete_files:
                deleted_files, missing_files, file_errors = (
                    _delete_game_files_from_disk(games)
                )
            exclude_games(games)
            Game.objects.filter(pk__in=[game.pk for game in games]).delete()
            invalidate_catalogue_cache()
            message = ngettext(
                "Deleted %(count)s game.",
                "Deleted %(count)s games.",
                count,
            ) % {"count": count}
            if delete_files:
                message = f"{message} " + _(
                    "Deleted %(deleted)s files from disk; %(missing)s were "
                    "already missing."
                ) % {
                    "deleted": deleted_files,
                    "missing": missing_files,
                }
            messages.success(request, message)
            if file_errors:
                messages.warning(
                    request,
                    _("Some files could not be deleted: %(errors)s")
                    % {"errors": "; ".join(file_errors[:5])},
                )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:list")


class GameDeleteView(PreservarrDeleteView):
    model = Game
    nav = "games"
    page_title = gettext_lazy("Delete game")
    success_message = gettext_lazy("Game deleted.")

    def form_valid(self, form):
        from apps.games.exclusions import exclude_games

        delete_files = self.request.POST.get("delete_files") in {
            "1",
            "on",
            "true",
            "yes",
        }
        deleted_files = 0
        missing_files = 0
        file_errors: list[str] = []
        if delete_files:
            deleted_files, missing_files, file_errors = (
                _delete_game_files_from_disk([self.object])
            )
        exclude_games([self.object])
        response = super().form_valid(form)
        if delete_files:
            messages.info(
                self.request,
                _(
                    "Deleted %(deleted)s files from disk; %(missing)s were "
                    "already missing."
                )
                % {
                    "deleted": deleted_files,
                    "missing": missing_files,
                },
            )
        if file_errors:
            messages.warning(
                self.request,
                _("Some files could not be deleted: %(errors)s")
                % {"errors": "; ".join(file_errors[:5])},
            )
        return response

    def get_success_url(self):
        if self.object.platform_id:
            return reverse("games:platform", args=[self.object.platform_id])
        return reverse("games:list")


class PlatformExcludedGamesView(PageMixin, ListView):
    """Deleted games that future DAT updates will skip."""

    model = None
    template_name = "games/excluded_games.html"
    nav = "games"
    paginate_by = 100
    page_title = gettext_lazy("Deleted games")

    def dispatch(self, request, *args, **kwargs):
        from apps.platforms.models import Platform

        self.platform = get_object_or_404(
            Platform, pk=kwargs["pk"], managed=True
        )
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        from apps.games.models import ExcludedGame

        return ExcludedGame.objects.filter(
            platform=self.platform
        ).order_by("title", "pk")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "platform": self.platform,
                "page_title": _("Deleted games"),
                "page_subtitle": _(
                    "Games removed from the catalogue that DAT updates skip"
                ),
            }
        )
        return context


class PlatformExcludedGameRestoreView(View):
    http_method_names = ["post"]

    def post(self, request, pk, excluded_pk):
        from apps.games.exclusions import restore_excluded_game
        from apps.games.models import ExcludedGame
        from apps.platforms.models import Platform

        platform = get_object_or_404(Platform, pk=pk, managed=True)
        exclusion = get_object_or_404(
            ExcludedGame, pk=excluded_pk, platform=platform
        )
        title = exclusion.title
        result = restore_excluded_game(exclusion)
        if result.get("created"):
            messages.success(
                request,
                _("Restored %(game)s to the catalogue.") % {"game": title},
            )
        else:
            messages.success(
                request,
                _(
                    "Removed %(game)s from the deleted list. It will be "
                    "added again when the DAT is updated."
                )
                % {"game": title},
            )
        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:excluded", pk=platform.pk)


class GameMonitorToggleView(View):
    """Toggle monitoring for a single game from the catalogue table."""

    http_method_names = ["post"]

    def post(self, request, pk):
        game = get_object_or_404(Game, pk=pk)
        game.monitored = not game.monitored
        game.save(update_fields=["monitored"])

        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse(
                {
                    "monitored": game.monitored,
                    "status": game.display_status,
                    "label": game.display_status_label,
                    "badge": game.display_status_badge,
                }
            )

        target = request.POST.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(target)
        return redirect("games:platform", pk=game.platform_id)
