# -*- coding: utf-8 -*-
"""
View mixins that wire paginated tag-filter lists to saved views.

The mixin keeps one identity for a tag across three surfaces: the typed
filter, the paginated result list and the saved view. All three go through
``core.tag_expressions``, and pagination walks a short-lived snapshot of ids
that is keyed by the user's current permission revision.
"""
from . import saved_views
from django.core.paginator import Paginator
from django.http import Http404


class SavedTagViewMixin:
    """
    Add ``save_view`` / ``view`` query-parameter handling to a ``FilterView``
    and pin pagination to the evaluated result snapshot.
    """

    saved_view_name = None
    saved_view_payload = None

    def get(self, request, *args, **kwargs):
        self.saved_view_name = request.GET.get("save_view") or request.GET.get(
            "view"
        )
        return super().get(request, *args, **kwargs)

    def get_filterset_kwargs(self, filterset_class):
        kwargs = super().get_filterset_kwargs(filterset_class)
        # Loading a saved view restores the stored expression as the filter
        # input, so it is parsed and permission-checked exactly like typing
        # it into the form.
        load_name = self.request.GET.get("view")
        if load_name and "tag" not in (kwargs.get("data") or {}):
            payload = saved_views.load_view(self.request.user, load_name)
            if payload is not None:
                data = kwargs["data"].copy()
                data["tag"] = payload["expression"]
                kwargs["data"] = data
                self.saved_view_payload = payload
                self._loaded_expression = payload["expression"]
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["saved_views"] = saved_views.list_views(self.request.user)
        context["tag_filter_errors"] = getattr(self, "tag_filter_errors", None)
        return context

    def paginate_queryset(self, queryset, page_size):
        # With a saved view, pin pagination to one id snapshot so both pages
        # reflect the same evaluation even if underlying data changes. The
        # snapshot key carries the user's permission revision, so a revoked
        # permission makes the cached ids unreachable and forces a fresh,
        # re-authorized evaluation.
        load_name = self.request.GET.get("view")
        save_name = self.request.GET.get("save_view")
        if not load_name and not save_name:
            return super().paginate_queryset(queryset, page_size)

        if load_name and not save_name:
            # A pure load of a view that was never saved, or was invalidated
            # by a permission change, must not manufacture a snapshot.
            if saved_views.load_view(self.request.user, load_name) is None:
                return super().paginate_queryset(queryset, page_size)
            view_name = load_name
        else:
            # A save request (optionally combined with a load) owns the
            # snapshot under the chosen name, even on the first request.
            view_name = save_name or load_name

        expression = self.request.GET.get("tag") or getattr(
            self, "_loaded_expression", ""
        )
        if save_name:
            # Persist before snapshotting, so an invalid expression is
            # rejected before any cache write happens.
            saved_views.save_view(
                self.request.user,
                view_name,
                expression,
                page=self.request.GET.get("page", 1),
                paginate_by=page_size,
            )

        snapshot = saved_views.get_cached_results(self.request.user, view_name)
        if snapshot is None:
            snapshot = list(queryset.values_list("pk", flat=True))
            saved_views.cache_results(self.request.user, view_name, snapshot)

        raw_page = self.request.GET.get("page") or 1
        if raw_page == "last":
            page_number = max(1, (len(snapshot) + page_size - 1) // page_size)
        else:
            try:
                page_number = int(raw_page)
            except (TypeError, ValueError):
                raise Http404("That page number is not valid.")
        page_number = max(1, page_number)
        start = (page_number - 1) * page_size
        page_ids = snapshot[start : start + page_size]
        if not page_ids:
            raise Http404("That page contains no results.")
        rows_by_id = {
            row.pk: row
            # Re-fetch through the view's permission-checked queryset, never
            # the plain manager, so a row hidden by permissions is dropped
            # even if its id survived in the snapshot.
            for row in queryset.filter(pk__in=page_ids)
        }
        page_rows = [rows_by_id[pk] for pk in page_ids if pk in rows_by_id]

        # A standard Paginator over the snapshot keeps every template (page
        # range, next/previous links) working unchanged.
        paginator = Paginator(snapshot, page_size)
        page_obj = paginator.page(page_number)
        # Replace the snapshot ids with real, permission-checked rows.
        page_obj.object_list = page_rows
        return (
            paginator,
            page_obj,
            page_rows,
            page_obj.has_other_pages(),
        )
