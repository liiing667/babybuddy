import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core import models


class FeedingListTimelineTestCase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="feeding-list-user",
            password="password",
            is_superuser=True,
        )
        self.user.settings.pagination_count = 10
        self.user.settings.save()
        self.client.force_login(self.user)

        self.child = models.Child.objects.create(
            first_name="Test", last_name="Child", birth_date=datetime.date(2023, 1, 1)
        )

        def stamp(day, hour, minute=0):
            return timezone.make_aware(
                datetime.datetime(2023, 1, day, hour, minute),
                datetime.timezone.utc,
            )

        def create_feeding(start, end=None):
            return models.Feeding.objects.create(
                child=self.child,
                start=start,
                end=end or start,
                type="formula",
                method="bottle",
            )

        create_feeding(stamp(1, 8))
        create_feeding(stamp(1, 19))
        for hour in range(8, 18):
            create_feeding(stamp(2, hour))
        # Backfilled after the day-2 feedings existed: starts on day 1 and
        # ends on day 2, so it is the cross-day baseline for page 1's oldest
        # row and the previous same-day feeding for its own row on page 2.
        create_feeding(stamp(1, 22, 30), stamp(2, 0, 30))

    def render(self):
        response = self.client.get("/feedings/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode().replace("\xa0", " ")

    def test_previous_interval_preserved_across_page_boundary(self):
        content = self.render()
        self.assertIn("9 hours, 30 minutes ago", content)
        # Refresh must recompute the same cross-page baseline.
        self.assertIn("9 hours, 30 minutes ago", self.render())

    def test_same_day_short_intervals_still_computed(self):
        page_two = self.client.get("/feedings/", {"page": 2})
        self.assertEqual(page_two.status_code, 200)
        content = page_two.content.decode().replace("\xa0", " ")
        self.assertIn("3 hours, 30 minutes ago", content)
        self.assertIn("11 hours ago", content)
