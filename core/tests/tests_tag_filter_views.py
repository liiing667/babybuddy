# -*- coding: utf-8 -*-
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core import models, saved_views


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class TagFilterViewTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="admin", password="admin"
        )
        self.second_user = get_user_model().objects.create_superuser(
            username="second", password="second"
        )
        self.client = Client()
        self.client.force_login(self.user)
        self.child = models.Child.objects.create(
            first_name="First", last_name="Last", birth_date=timezone.localdate()
        )
        self.special = models.Tag.objects.create(name="night, shift")
        self.notes = []
        # Five tagged notes plus one untagged; pagination count is forced to
        # two per page so two pages are required to cover the result set.
        for index in range(5):
            note = models.Note.objects.create(
                child=self.child, note="tagged {0}".format(index)
            )
            note.tags.add(self.special)
            self.notes.append(note)
        untagged = models.Note.objects.create(child=self.child, note="plain")
        self.notes.append(untagged)
        settings_obj = self.user.settings
        settings_obj.pagination_count = 2
        settings_obj.save()

    def tearDown(self):
        cache.clear()

    def test_special_tag_filter_list_page(self):
        # A quoted name containing a comma keeps one identity instead of being
        # split into two non-existent tags.
        response = self.client.get('/notes/?filtered=1&tag="night%2C%20shift"')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "tagged 0")
        self.assertNotContains(response, "plain")

    def test_bare_comma_name_is_not_split_and_matches_nothing(self):
        # Unquoted, "night, shift" is one (unknown) name — never split into
        # "night" and " shift", and never a false success with other rows.
        response = self.client.get(
            "/notes/?filtered=1&tag=" + "night%2C%20shift"
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "plain")
        self.assertContains(response, "No notes found.")

    def test_invalid_expression_returns_400_with_position(self):
        response = self.client.get('/notes/?filtered=1&tag="unterminated')
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.context["tag_filter_errors"])
        self.assertEqual(
            response.context["tag_filter_errors"][0]["position"], 0
        )

    def test_two_pages_share_one_filter_identity(self):
        url = '/notes/?filtered=1&tag="night%2C%20shift"&view=shift&save_view=shift'
        first = self.client.get(url + "&page=1")
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(saved_views.load_view(self.user, "shift"))
        second = self.client.get(url + "&page=2")
        self.assertEqual(second.status_code, 200)

        snapshot = saved_views.get_cached_results(self.user, "shift")
        self.assertEqual(len(snapshot), 5)
        first_ids = {row.pk for row in first.context["object_list"]}
        second_ids = {row.pk for row in second.context["object_list"]}
        self.assertEqual(len(first_ids), 2)
        self.assertEqual(len(second_ids), 2)
        self.assertTrue(first_ids.isdisjoint(second_ids))
        # Both pages only contain tagged notes.
        for pk in first_ids | second_ids:
            self.assertTrue(
                models.Note.objects.get(pk=pk).tags.filter(
                    pk=self.special.pk
                ).exists()
            )

    def test_saved_view_reloads_same_expression(self):
        saved_views.save_view(self.user, "shift", '"night, shift"')
        response = self.client.get("/notes/?view=shift")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "plain")
        form_value = response.context["filter"].form["tag"].value()
        self.assertEqual(form_value, '"night, shift"')

    def test_permission_revocation_hides_cached_snapshot(self):
        saved_views.save_view(self.user, "shift", '"night, shift"')
        saved_views.cache_results(
            self.user, "shift", [note.pk for note in self.notes[:5]]
        )
        saved_views.bump_permission_revision(self.user.pk)
        # The saved view is now treated as absent; loading it cannot fall back
        # to stale cached rows.
        self.assertIsNone(saved_views.load_view(self.user, "shift"))
        self.assertIsNone(saved_views.get_cached_results(self.user, "shift"))
        response = self.client.get("/notes/?view=shift")
        self.assertEqual(response.status_code, 200)
        # Without the stored expression the unfiltered list applies, but no
        # cached row content is ever served.
        self.assertIsNone(response.context.get("tag_filter_errors"))

    def test_second_account_cannot_load_first_account_saved_view(self):
        saved_views.save_view(self.user, "shift", '"night, shift"')
        other_client = Client()
        other_client.force_login(self.second_user)

        # The second account's saved-view index is empty.
        self.assertEqual(saved_views.list_views(self.second_user), [])
        # Asking for the first account's view name resolves to nothing, so the
        # unfiltered list is returned rather than another user's filter.
        response = other_client.get("/notes/?view=shift")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "plain")
        self.assertIsNone(
            saved_views.get_cached_results(self.second_user, "shift")
        )
