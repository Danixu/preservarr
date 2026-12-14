from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Q
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView


class PageMixin:
    """Shared context for page titles and sidebar highlighting."""

    nav = ""
    page_title = ""
    page_subtitle = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.setdefault("nav", self.nav)
        context.setdefault("page_title", self.page_title)
        context.setdefault("page_subtitle", self.page_subtitle)
        return context


class SearchListView(PageMixin, ListView):
    """List view with optional search, declared columns and action links."""

    template_name = "crud/list.html"
    paginate_by = 50
    search_fields: list[str] = []
    columns: list[dict] = []
    add_url_name: str | None = None
    add_label = gettext_lazy("Add")
    row_url_name: str | None = None
    edit_url_name: str | None = None
    delete_url_name: str | None = None
    delete_as_icon = False
    delete_label = gettext_lazy("Delete")
    delete_modal_title = gettext_lazy("Delete this entry?")
    delete_modal_warning = gettext_lazy(
        "This action cannot be undone. Related data may be removed as well."
    )
    bulk_actions = False
    bulk_primary_url_name: str | None = None
    bulk_primary_label = gettext_lazy("Delete selected")
    bulk_primary_title = gettext_lazy("Delete selected entries?")
    bulk_primary_warning = gettext_lazy("This action cannot be undone.")
    bulk_secondary_url_name: str | None = None
    bulk_secondary_label = gettext_lazy("Remove records")
    bulk_secondary_title = gettext_lazy("Remove selected records?")
    bulk_secondary_warning = gettext_lazy("This action cannot be undone.")
    empty_message = gettext_lazy("Nothing here yet.")
    select_related: list[str] = []
    filter_param: str | None = None
    filter_field: str | None = None
    filter_label = ""
    filter_all_label = gettext_lazy("All")
    full_text_kind: str | None = None
    extra_filters: list[dict] = []
    per_page_options = (25, 50, 100, 200)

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

    def load_filter_choices(self):
        return []

    def get_filter_choices(self):
        if not hasattr(self, "_filter_choices_cache"):
            self._filter_choices_cache = self.load_filter_choices()
        return self._filter_choices_cache

    def get_filter_value(self) -> str:
        if not self.filter_param:
            return ""
        value = self.request.GET.get(self.filter_param, "").strip()
        allowed = {str(choice[0]) for choice in self.get_filter_choices()}
        return value if value in allowed else ""

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.select_related:
            queryset = queryset.select_related(*self.select_related)
        query = self.request.GET.get("q", "").strip()
        if query and self.full_text_kind:
            from apps.core.search import search_object_ids

            queryset = queryset.filter(
                pk__in=search_object_ids(self.full_text_kind, query)
            )
        elif query and self.search_fields:
            filters = Q()
            for field in self.search_fields:
                filters |= Q(**{f"{field}__icontains": query})
            queryset = queryset.filter(filters)
        filter_value = self.get_filter_value()
        if self.filter_field and filter_value:
            queryset = queryset.filter(**{self.filter_field: filter_value})
        return queryset

    def get_context_data(self, **kwargs):
        from apps.core.roles import can_edit, is_admin

        context = super().get_context_data(**kwargs)
        actions_require_admin = getattr(self, "actions_require_admin", False)
        can_write = can_edit(self.request.user) and (
            is_admin(self.request.user) or not actions_require_admin
        )
        search_query = self.request.GET.get("q", "")
        filter_value = self.get_filter_value()
        filter_choices = self.get_filter_choices()
        extra_params = {}
        if search_query:
            extra_params["q"] = search_query
        if filter_value:
            extra_params[self.filter_param] = filter_value
        per_page = (
            context.get("paginator").per_page
            if context.get("paginator") is not None
            else self.paginate_by
        )
        if self.request.GET.get("per_page"):
            extra_params["per_page"] = per_page
        extra_filter_context = []
        for spec in self.extra_filters:
            param = spec.get("param", "")
            choices = list(spec.get("choices") or [])
            value = self.request.GET.get(param, "")
            allowed = {str(choice[0]) for choice in choices}
            if value not in allowed:
                value = ""
            if value:
                extra_params[param] = value
            extra_filter_context.append(
                {
                    "param": param,
                    "label": spec.get("label", ""),
                    "all_label": spec.get("all_label", self.filter_all_label),
                    "choices": choices,
                    "value": value,
                }
            )
        filter_params = (
            {self.filter_param: filter_value}
            if self.filter_param and filter_value
            else {}
        )
        saved_views = []
        if self.request.user.is_authenticated:
            from apps.core.models import SavedView

            saved_views = SavedView.objects.filter(
                user=self.request.user, path=self.request.path
            )
        context.update(
            {
                "columns": self.columns,
                "per_page": per_page,
                "per_page_options": sorted(
                    set((*self.per_page_options, self.paginate_by))
                ),
                "extra_filters": extra_filter_context,
                "saved_views": saved_views,
                "current_path": self.request.path,
                "current_query": self.request.GET.urlencode(),
                "search_query": search_query,
                "search_enabled": bool(self.search_fields),
                "filter_param": self.filter_param,
                "filter_label": self.filter_label,
                "filter_all_label": self.filter_all_label,
                "filter_choices": filter_choices,
                "filter_value": filter_value,
                "filter_query": urlencode(filter_params),
                "extra_query": urlencode(extra_params),
                "show_add": bool(self.add_url_name) and can_write,
                "show_row_actions": can_write,
                "show_bulk_actions": bool(self.bulk_actions) and can_write,
                "add_url": reverse(self.add_url_name) if self.add_url_name else None,
                "add_label": self.add_label,
                "row_url_name": self.row_url_name,
                "edit_url_name": self.edit_url_name,
                "delete_url_name": self.delete_url_name,
                "delete_as_icon": self.delete_as_icon,
                "delete_label": self.delete_label,
                "delete_modal_title": self.delete_modal_title,
                "delete_modal_warning": self.delete_modal_warning,
                "bulk_actions": self.bulk_actions,
                "bulk_primary_url": (
                    reverse(self.bulk_primary_url_name)
                    if self.bulk_primary_url_name
                    else None
                ),
                "bulk_primary_label": self.bulk_primary_label,
                "bulk_primary_title": self.bulk_primary_title,
                "bulk_primary_warning": self.bulk_primary_warning,
                "bulk_secondary_url": (
                    reverse(self.bulk_secondary_url_name)
                    if self.bulk_secondary_url_name
                    else None
                ),
                "bulk_secondary_label": self.bulk_secondary_label,
                "bulk_secondary_title": self.bulk_secondary_title,
                "bulk_secondary_warning": self.bulk_secondary_warning,
                "empty_message": self.empty_message,
                "total_count": (
                    context["paginator"].count
                    if context.get("paginator") is not None
                    else self.get_queryset().count()
                ),
            }
        )
        return context


class FormContextMixin(PageMixin):
    template_name = "crud/form.html"
    submit_label = gettext_lazy("Save")
    cancel_url_name: str | None = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "submit_label": self.submit_label,
                "cancel_url": (
                    reverse(self.cancel_url_name) if self.cancel_url_name else None
                ),
            }
        )
        return context


class PreservarrCreateView(FormContextMixin, CreateView):
    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            _("%(name)s created.") % {"name": self.object},
        )
        return response


class PreservarrUpdateView(FormContextMixin, UpdateView):
    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            _("%(name)s updated.") % {"name": self.object},
        )
        return response


class PreservarrDeleteView(PageMixin, DeleteView):
    template_name = "crud/confirm_delete.html"
    success_message = gettext_lazy("Entry deleted.")
    cancel_url_name: str | None = None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.cancel_url_name:
            context["cancel_url"] = reverse(self.cancel_url_name)
        elif self.success_url:
            context["cancel_url"] = str(self.success_url)
        return context

    def get_success_url(self):
        target = self.request.POST.get("next") or self.request.GET.get("next")
        if target and url_has_allowed_host_and_scheme(
            target,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return target
        return super().get_success_url()

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.success_message)
        return response
