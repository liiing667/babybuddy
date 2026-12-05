# -*- coding: utf-8 -*-
import datetime
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core import models
from reports import ranges


class ReportRangeTestCase(TestCase):
    def setUp(self):
        self.shanghai = datetime.timezone(datetime.timedelta(hours=8))

    def test_range_is_inclusive_in_account_timezone(self):
        # The test settings use UTC, so construct the account range directly.
        report_range = ranges.ReportRange(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 1, 7),
            timezone=self.shanghai,
            requested_end=datetime.date(2024, 1, 7),
            days=7,
        )

        self.assertEqual(report_range.start_date, datetime.date(2024, 1, 1))
        self.assertEqual(report_range.end_date, datetime.date(2024, 1, 7))
        self.assertEqual(
            report_range.start,
            datetime.datetime(2024, 1, 1, tzinfo=self.shanghai),
        )
        self.assertEqual(
            report_range.end_exclusive,
            datetime.datetime(2024, 1, 8, tzinfo=self.shanghai),
        )
        self.assertTrue(
            report_range.contains(
                datetime.datetime(2024, 1, 7, 23, 59, 59, tzinfo=self.shanghai)
            )
        )
        self.assertFalse(
            report_range.contains(
                datetime.datetime(2024, 1, 8, 0, 0, 1, tzinfo=self.shanghai)
            )
        )

    @override_settings(TIME_ZONE="UTC")
    def test_naive_legacy_time_uses_configured_timezone(self):
        legacy = datetime.datetime(2024, 1, 7, 23, 30)
        normalized = ranges.normalize_datetime(legacy, self.shanghai)
        self.assertEqual(
            normalized,
            datetime.datetime(2024, 1, 8, 7, 30, tzinfo=self.shanghai),
        )
        self.assertEqual(normalized.date(), datetime.date(2024, 1, 8))


class ReportViewRangeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="report-range",
            password="password",
            is_superuser=True,
        )
        cls.user.settings.timezone = "Asia/Shanghai"
        cls.user.settings.save()

        cls.child = models.Child.objects.create(
            first_name="Range",
            last_name="Child",
            birth_date=datetime.date(2023, 1, 1),
        )

        cls.shanghai = datetime.timezone(datetime.timedelta(hours=8))
        for value, wet in (
            (datetime.datetime(2023, 12, 31, 23, 30), True),
            (datetime.datetime(2024, 1, 1, 0, 15), True),
            (datetime.datetime(2024, 1, 7, 23, 45), False),
            (datetime.datetime(2024, 1, 8, 0, 15), True),
        ):
            models.DiaperChange.objects.create(
                child=cls.child,
                time=value.replace(tzinfo=cls.shanghai),
                wet=wet,
                solid=not wet,
            )

    def setUp(self):
        self.client = Client()
        self.client.login(username="report-range", password="password")

    def test_report_chart_and_details_use_same_last_day(self):
        url = reverse(
            "reports:report-diaperchange-types-child",
            args=[self.child.slug],
        )
        response = self.client.get(url, {"end": "2024-01-07", "days": 7})

        self.assertEqual(response.status_code, 200)
        details = response.context["report_details"]
        detail_dates = [detail["date"] for detail in details]
        self.assertEqual(
            detail_dates,
            [datetime.date(2024, 1, 1), datetime.date(2024, 1, 7)],
        )

        js = response.context["js"]
        chart_dates = set(re.findall(r"2024-01-\d{2}", js))
        # Plotly's Python driver may serialise the date as either an ISO string
        # or a repr when exercised with a lightweight test double; accept both
        # without hiding an off-by-one day.
        chart_dates.update(
            "2024-01-{:02d}".format(int(day))
            for day in re.findall(r"datetime\.date\(2024, 1, (\d{1,2})\)", js)
        )
        self.assertEqual(chart_dates, {"2024-01-01", "2024-01-07"})

    def test_detail_list_honors_account_timezone(self):
        timezone.activate("Asia/Shanghai")
        try:
            report_range = ranges.report_range_from_params(
                {"end": "2024-01-07", "days": 7},
                self.user,
            )
            self.assertEqual(report_range.timezone_name, "Asia/Shanghai")
            details = [
                ranges.local_date(instance.time, report_range.timezone)
                for instance in models.DiaperChange.objects.filter(
                    child=self.child
                ).order_by("time")
                if report_range.contains(instance.time)
            ]
            self.assertEqual(
                details,
                [datetime.date(2024, 1, 1), datetime.date(2024, 1, 7)],
            )
        finally:
            timezone.deactivate()

    def test_switching_account_timezone_moves_the_boundary(self):
        url = reverse(
            "reports:report-diaperchange-types-child",
            args=[self.child.slug],
        )
        original = self.user.settings.timezone
        try:
            self.user.settings.timezone = "America/Los_Angeles"
            self.user.settings.save()
            response = self.client.get(url, {"end": "2024-01-07", "days": 7})
        finally:
            self.user.settings.timezone = original
            self.user.settings.save()

        self.assertEqual(response.status_code, 200)
        detail_dates = [
            detail["date"] for detail in response.context["report_details"]
        ]
        # The same instant just after midnight in Shanghai is still the
        # previous evening in Los Angeles, so both entries now belong to the
        # selected last day rather than being pushed to the next day.
        self.assertEqual(
            detail_dates[-1],
            datetime.date(2024, 1, 7),
        )
