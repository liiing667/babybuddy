# -*- coding: utf-8 -*-
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from rest_framework import status
from rest_framework.test import APIClient

from core import models, saved_views


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
class TagFilterAPITestCase(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username="admin", password="admin"
        )
        self.second = get_user_model().objects.create_user(
            username="second", password="second"
        )
        self.client = APIClient()
        self.client.force_login(self.admin)

        self.child = models.Child.objects.create(
            first_name="First", last_name="Last", birth_date=timezone.localdate()
        )
        self.special = models.Tag.objects.create(name="night, shift")
        self.plain = models.Tag.objects.create(name="nap")
        self.notes = []
        for index in range(5):
            note = models.Note.objects.create(
                child=self.child, note="note {0}".format(index)
            )
            note.tags.add(self.special if index % 2 == 0 else self.plain)
            self.notes.append(note)

    def tearDown(self):
        cache.clear()

    def test_special_character_tag_is_not_split(self):
        response = self.client.get(
            reverse("api:note-list"), {"tags": '"night, shift"'}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Three notes carry the single tag, not zero results from a split.
        self.assertEqual(response.data["count"], 3)
        returned = {row["id"] for row in response.data["results"]}
        expected = set(
            models.Note.objects.filter(tags=self.special).values_list(
                "pk", flat=True
            )
        )
        self.assertEqual(returned, expected)

    def test_invalid_expression_returns_400_with_position(self):
        response = self.client.get(
            reverse("api:note-list"), {"tags": '"unterminated'}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("tags", response.data)
        detail = response.data["tags"][0]
        self.assertEqual(detail["position"], 0)
        self.assertTrue(detail["message"])

    def test_dangling_or_returns_400_with_position(self):
        response = self.client.get(
            reverse("api:note-list"), {"tags": "nap OR"}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["tags"][0]["position"], 6)

    def test_negation_filter(self):
        response = self.client.get(
            reverse("api:note-list"), {"tags": "-nap"}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 3)

    def test_or_filter_matches_either_group(self):
        response = self.client.get(
            reverse("api:note-list"),
            {"tags": '"night, shift" OR nap'},
        )
        self.assertEqual(response.data["count"], 5)

    def test_saved_view_crud(self):
        url = reverse("api:saved-views")
        response = self.client.post(
            url,
            {"name": "shift", "expression": '"night, shift"', "page": 1},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = [item["name"] for item in response.data["results"]]
        self.assertIn("shift", names)

        response = self.client.post(
            url, {"name": "bad", "expression": '"x'}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["expression"][0]["position"], 0)

        response = self.client.delete(url, {"name": "shift"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.client.get(url).data["results"], [])

    def test_saved_views_are_isolated_between_accounts(self):
        url = reverse("api:saved-views")
        self.client.post(
            url, {"name": "private", "expression": "nap"}, format="json"
        )
        other_client = APIClient()
        other_client.force_login(self.second)
        response = other_client.get(url)
        self.assertEqual(response.data["results"], [])
        # The second account cannot load or delete the first one's view.
        self.assertIsNone(saved_views.load_view(self.second, "private"))

    def test_revoked_permission_does_not_leak_cached_records(self):
        # Seed a cached snapshot for the admin.
        saved_views.save_view(self.admin, "snap", "nap")
        saved_views.cache_results(self.admin, "snap", [self.notes[0].pk])
        self.assertEqual(
            saved_views.get_cached_results(self.admin, "snap"),
            [self.notes[0].pk],
        )
        # A permission revision bump (as emitted on group/permission changes)
        # makes the snapshot unreachable.
        saved_views.bump_permission_revision(self.admin.pk)
        self.assertIsNone(saved_views.get_cached_results(self.admin, "snap"))
        self.assertIsNone(saved_views.load_view(self.admin, "snap"))
