# -*- coding: utf-8 -*-
"""
Saved tag-filter views and their permission-aware cache.

A saved view stores the *raw* tag expression (plus pagination state), never a
pre-resolved list of tag primary keys. The expression is re-parsed and
re-evaluated on every use, so revoking a tag or changing permissions changes
the results without stale rows leaking through.

Cache keys are namespaced by user and carry that user's current permission
revision. The revision is bumped whenever the user's permissions change,
which makes every cached entry unreachable after a permission change — the
cached rows can never be served to an account that should no longer see them.
"""
from django.core.cache import cache

from .tag_expressions import parse_tag_expression


SAVED_VIEW_PREFIX = "core:saved-view:"
SAVED_VIEW_INDEX_PREFIX = "core:saved-view-index:"
RESULT_PREFIX = "core:tag-results:"
# Result snapshots are short lived: they only bridge pagination within one
# working session, never act as a source of truth.
RESULT_TIMEOUT = 300


def permission_revision_key(user_id):
    return "core:perm-rev:{0}".format(user_id)


def get_permission_revision(user):
    """
    Return the user's current permission revision, creating one on first use.
    """
    if not user.is_authenticated:
        return 0
    key = permission_revision_key(user.pk)
    revision = cache.get(key)
    if revision is None:
        revision = 1
        cache.set(key, revision, None)
    return revision


def bump_permission_revision(user_id):
    """
    Invalidate every cached view/result belonging to ``user_id``.

    Called from permission-change signals (group/m2m changes and user saves).
    """
    key = permission_revision_key(user_id)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 2, None)


def _saved_view_key(user, name):
    # Fixed-width user segment keeps keys collision-free regardless of any
    # colons a user chooses inside a view name.
    return "{0}{1:010d}/{2}".format(SAVED_VIEW_PREFIX, user.pk, name)


def _result_key(user, name):
    return "{0}{1:010d}/{2}/{3}".format(
        RESULT_PREFIX, user.pk, get_permission_revision(user), name
    )


class SavedViewError(ValueError):
    """Raised when a saved view cannot be created or loaded."""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or []


def save_view(user, name, expression, page=1, paginate_by=None):
    """
    Validate and persist a saved view for ``user``.

    The expression is parsed before anything is stored. A syntactically
    invalid expression raises :class:`SavedViewError` carrying the correctable
    parser positions, so an illegal view can never be saved successfully.
    """
    parsed = parse_tag_expression(expression)
    if not parsed.is_valid:
        raise SavedViewError(
            "The tag expression is not valid.", parsed.errors
        )
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        raise SavedViewError("The page number is not valid.")
    payload = {
        "expression": expression or "",
        "page": page,
        "paginate_by": paginate_by,
        "permission_revision": get_permission_revision(user),
    }
    cache.set(_saved_view_key(user, name), payload, None)
    _register_view_name(user, name)
    return payload


def load_view(user, name):
    """
    Return the saved view payload or ``None`` if it does not exist.

    Views saved before the user's last permission change are treated as
    missing: their key still exists, but serving them would bypass the new
    permission check, so they are ignored and removed.
    """
    payload = cache.get(_saved_view_key(user, name))
    if payload is None:
        return None
    if payload.get("permission_revision") != get_permission_revision(user):
        cache.delete(_saved_view_key(user, name))
        return None
    return payload


def list_views(user):
    """Return the names of the user's currently valid saved views."""
    # The DB cache backend has no key enumeration, so view names are tracked in
    # a small per-user index.
    index_key = "{0}{1:010d}".format(SAVED_VIEW_INDEX_PREFIX, user.pk)
    names = cache.get(index_key) or []
    valid = [name for name in names if load_view(user, name) is not None]
    if len(valid) != len(names):
        cache.set(index_key, valid, None)
    return valid


def delete_view(user, name):
    cache.delete(_saved_view_key(user, name))
    cache.delete(_result_key(user, name))
    index_key = "{0}{1:010d}".format(SAVED_VIEW_INDEX_PREFIX, user.pk)
    names = cache.get(index_key) or []
    if name in names:
        cache.set(index_key, [n for n in names if n != name], None)


def _register_view_name(user, name):
    index_key = "{0}{1:010d}".format(SAVED_VIEW_INDEX_PREFIX, user.pk)
    names = cache.get(index_key) or []
    if name not in names:
        names.append(name)
        cache.set(index_key, names, None)


def cache_results(user, name, row_ids):
    """
    Store the ordered entry ids of one evaluated saved view.

    Only ids are cached, never the entries themselves; every page re-fetches
    its rows through the normal permission-checked queryset.
    """
    _register_view_name(user, name)
    cache.set(_result_key(user, name), list(row_ids), RESULT_TIMEOUT)


def get_cached_results(user, name):
    """Return the cached id list, or ``None`` on miss or stale permissions."""
    return cache.get(_result_key(user, name))
