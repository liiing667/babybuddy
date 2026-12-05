# -*- coding: utf-8 -*-
"""
REST endpoints for saved tag-filter views.

A saved view stores the raw tag expression and its pagination state. Loading
one always re-evaluates the expression through the shared parser against the
current permissions, so the stored view and a freshly typed filter can never
diverge.
"""
from rest_framework import status, views
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core import saved_views
from core.saved_views import SavedViewError


class SavedTagViewView(views.APIView):
    """Manage the current user's saved tag-filter views."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        """List the saved view names available to this user."""
        names = saved_views.list_views(request.user)
        payload = [
            {"name": name, **view}
            for name in names
            if (view := saved_views.load_view(request.user, name)) is not None
        ]
        return Response({"results": payload})

    def post(self, request):
        """Save a view. Invalid expressions are rejected with positions."""
        name = request.data.get("name")
        expression = request.data.get("expression", "")
        if not name:
            return Response(
                {"name": ["This field is required."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            payload = saved_views.save_view(
                request.user,
                name,
                expression,
                page=request.data.get("page", 1),
                paginate_by=request.data.get("paginate_by"),
            )
        except SavedViewError as error:
            return Response(
                {"expression": error.errors or [str(error)]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(payload, status=status.HTTP_201_CREATED)

    def delete(self, request):
        name = request.data.get("name") or request.query_params.get("name")
        if not name:
            return Response(
                {"name": ["This field is required."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        saved_views.delete_view(request.user, name)
        return Response(status=status.HTTP_204_NO_CONTENT)
