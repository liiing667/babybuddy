# -*- coding: utf-8 -*-
"""
Cache invalidation signals for saved tag-filter views.

Any change that could alter what a user is allowed to see bumps that user's
permission revision. Cached result keys embed the revision, so a bumped
revision makes old cached rows unreachable instead of leaking them.
"""
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from . import saved_views


def _affected_user_ids(**kwargs):
    """Yield user ids touched by an m2m/permission change."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group

    user_model = get_user_model()
    instance = kwargs.get("instance")
    action = kwargs.get("action")
    if action not in ("post_add", "post_remove", "post_clear"):
        return
    # Direct User <-> Permission / User <-> Group changes.
    if isinstance(instance, user_model):
        yield instance.pk
        return
    # A Group's membership or its permissions changed: every member is
    # affected.
    try:
        if isinstance(instance, Group):
            for user_id in instance.user_set.values_list("pk", flat=True):
                yield user_id
    except ImportError:  # pragma: no cover - auth is always installed
        pass


@receiver(
    m2m_changed,
    dispatch_uid="core.saved_views.permission_m2m_changed",
)
def permission_m2m_changed(sender, **kwargs):
    model = kwargs.get("model")
    if model is None:
        return
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group, Permission

    if model not in (Permission, Group, get_user_model()):
        return
    for user_id in _affected_user_ids(**kwargs):
        saved_views.bump_permission_revision(user_id)


def user_saved(sender, instance, **kwargs):
    # is_active / is_staff / superuser flags all gate what a user may see.
    saved_views.bump_permission_revision(instance.pk)


def connect_user_signals(user_model):
    """Connect user-lifecycle signals once the auth app is ready."""
    post_save.connect(
        user_saved,
        sender=user_model,
        dispatch_uid="core.saved_views.user_saved",
    )


def connect_tag_signals(tag_model):
    """Connect tag lifecycle signals once the model is ready."""
    post_delete.connect(
        tag_changed,
        sender=tag_model,
        dispatch_uid="core.saved_views.tag_deleted",
    )
    post_save.connect(
        tag_changed,
        sender=tag_model,
        dispatch_uid="core.saved_views.tag_saved",
    )


def tag_changed(sender, **kwargs):
    """
    A tag was created, renamed or removed.

    Any of those can change what a stored expression resolves to, so drop the
    permission revision of every active user: their cached snapshots become
    unreachable and a fresh, re-authorized evaluation is forced.
    """
    from django.contrib.auth import get_user_model

    for user_id in (
        get_user_model()
        .objects.filter(is_active=True)
        .values_list("pk", flat=True)
    ):
        saved_views.bump_permission_revision(user_id)
