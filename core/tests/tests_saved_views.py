# -*- coding: utf-8 -*-
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from core import models, saved_views
from core.tag_expressions import parse_tag_expression


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class SavedViewCacheTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="supervisor", password="x"
        )
        self.other = get_user_model().objects.create_user(
            username="second", password="x"
        )
        self.child = models.Child.objects.create(
            first_name="First", last_name="Last", birth_date=timezone.localdate()
        )
        self.tag = models.Tag.objects.create(name="night, shift")
        self.plain = models.Tag.objects.create(name="nap")
        self.notes = []
        for index in range(6):
            note = models.Note.objects.create(
                child=self.child, note="note {0}".format(index)
            )
            note.tags.add(self.tag if index % 2 == 0 else self.plain)
            self.notes.append(note)

    def tearDown(self):
        cache.clear()

    def test_special_character_tag_filters_as_one_identity(self):
        parsed = parse_tag_expression('"night, shift"')
        self.assertTrue(parsed.is_valid)
        result = parsed.filter_queryset(models.Note.objects.all(), models.Tag)
        self.assertEqual(
            set(result.values_list("pk", flat=True)),
            set(note.pk for note in self.notes[0::2]),
        )

    def test_missing_tag_does_not_match_anything(self):
        parsed = parse_tag_expression("does-not-exist")
        result = parsed.filter_queryset(models.Note.objects.all(), models.Tag)
        self.assertFalse(result.exists())

    def test_negation_and_or(self):
        only_nap = parse_tag_expression("-" + '"night, shift"').filter_queryset(
            models.Note.objects.all(), models.Tag
        )
        self.assertEqual(
            set(only_nap.values_list("pk", flat=True)),
            set(note.pk for note in self.notes[1::2]),
        )
        either = parse_tag_expression(
            '"night, shift" OR nap'
        ).filter_queryset(models.Note.objects.all(), models.Tag)
        self.assertEqual(either.count(), 6)

    def test_save_and_load_round_trip(self):
        payload = saved_views.save_view(
            self.user, "night shift", '"night, shift"', page=2, paginate_by=2
        )
        self.assertEqual(payload["expression"], '"night, shift"')
        loaded = saved_views.load_view(self.user, "night shift")
        self.assertEqual(loaded["page"], 2)
        self.assertIn("night shift", saved_views.list_views(self.user))

    def test_invalid_expression_cannot_be_saved(self):
        with self.assertRaises(saved_views.SavedViewError) as ctx:
            saved_views.save_view(self.user, "bad", '"unterminated')
        self.assertTrue(ctx.exception.errors)
        self.assertIsNone(saved_views.load_view(self.user, "bad"))

    def test_views_are_isolated_per_user(self):
        saved_views.save_view(self.user, "mine", "nap")
        self.assertIsNone(saved_views.load_view(self.other, "mine"))
        self.assertNotIn("mine", saved_views.list_views(self.other))

    def test_cached_results_use_revision_key(self):
        saved_views.save_view(self.user, "snap", "nap")
        saved_views.cache_results(self.user, "snap", [1, 2, 3])
        self.assertEqual(
            saved_views.get_cached_results(self.user, "snap"), [1, 2, 3]
        )
        # Another account can never resolve the first account's cache key.
        saved_views.save_view(self.other, "snap", "nap")
        self.assertIsNone(saved_views.get_cached_results(self.other, "snap"))

    def test_permission_change_invalidates_cache(self):
        saved_views.save_view(self.user, "snap", "nap")
        saved_views.cache_results(self.user, "snap", [1, 2, 3])
        before = saved_views.get_permission_revision(self.user)

        # Granting a model permission triggers the m2m signal.
        permission = Permission.objects.get(codename="view_tag")
        self.user.user_permissions.add(permission)

        self.assertGreater(
            saved_views.get_permission_revision(self.user), before
        )
        self.assertIsNone(saved_views.get_cached_results(self.user, "snap"))
        self.assertIsNone(saved_views.load_view(self.user, "snap"))

    def test_group_change_invalidates_member_cache(self):
        group = Group.objects.create(name="shift-supervisors")
        self.user.groups.add(group)
        saved_views.save_view(self.user, "g", "nap")
        saved_views.cache_results(self.user, "g", [9])

        permission = Permission.objects.get(codename="view_note")
        group.permissions.add(permission)

        self.assertIsNone(saved_views.get_cached_results(self.user, "g"))
        self.assertIsNone(saved_views.load_view(self.user, "g"))

    def test_tag_deletion_invalidates_cache(self):
        saved_views.save_view(self.user, "snap", "nap")
        saved_views.cache_results(self.user, "snap", [1])
        self.plain.delete()
        self.assertIsNone(saved_views.get_cached_results(self.user, "snap"))

    def test_tag_rename_invalidates_cache(self):
        saved_views.save_view(self.user, "snap", "nap")
        saved_views.cache_results(self.user, "snap", [1])
        self.plain.name = "renamed"
        self.plain.save()
        self.assertIsNone(saved_views.get_cached_results(self.user, "snap"))

    def test_delete_view_removes_payload_and_snapshot(self):
        saved_views.save_view(self.user, "snap", "nap")
        saved_views.cache_results(self.user, "snap", [1])
        saved_views.delete_view(self.user, "snap")
        self.assertIsNone(saved_views.load_view(self.user, "snap"))
        self.assertIsNone(saved_views.get_cached_results(self.user, "snap"))
        self.assertNotIn("snap", saved_views.list_views(self.user))

    def test_view_named_index_does_not_collide_with_index_key(self):
        saved_views.save_view(self.user, "index", "nap")
        saved_views.save_view(self.user, "other", "nap")
        names = saved_views.list_views(self.user)
        self.assertIn("index", names)
        self.assertIn("other", names)
        self.assertIsNotNone(saved_views.load_view(self.user, "index"))
