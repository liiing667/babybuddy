# -*- coding: utf-8 -*-
from django.utils.translation import gettext as _

import django_filters

from core import models
from core.tag_expressions import parse_tag_expression


class TagExpressionValidationError(Exception):
    """Carries parser errors (with positions) out of a filterset clean run."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__("Invalid tag expression.")


class TagExpressionFilter(django_filters.Filter):
    """
    Filter entry lists on a tag expression shared with the API and saved
    views.

    The value is parsed as one expression rather than split on commas, so a
    tag whose name contains commas or other special characters keeps a single
    identity. Syntax errors are collected (with correctable positions) and
    raised together instead of silently returning an empty, "successful" page.
    """

    def __init__(self, *args, field_name="tags__name", **kwargs):
        kwargs.setdefault("label", _("Tag"))
        super().__init__(*args, field_name=field_name, **kwargs)

    def filter(self, qs, value):
        if value in (None, ""):
            return qs
        parsed = parse_tag_expression(value)
        if not parsed.is_valid:
            raise TagExpressionValidationError(parsed.errors)
        return parsed.filter_queryset(qs, models.Tag, self.field_name)


class TagFilter(django_filters.FilterSet):
    tag = TagExpressionFilter()


class BMIFilter(TagFilter):
    class Meta:
        model = models.BMI
        fields = ["child"]


class DiaperChangeFilter(TagFilter):
    class Meta:
        model = models.DiaperChange
        fields = ["child", "wet", "solid", "color"]


class FeedingFilter(TagFilter):
    class Meta:
        model = models.Feeding
        fields = ["child", "type", "method"]


class HeadCircumferenceFilter(TagFilter):
    class Meta:
        model = models.HeadCircumference
        fields = ["child"]


class HeightFilter(TagFilter):
    class Meta:
        model = models.Height
        fields = ["child"]


class MedicationFilter(TagFilter):
    class Meta:
        model = models.Medication
        fields = ["child", "name", "dosage_unit"]


class NoteFilter(TagFilter):
    class Meta:
        model = models.Note
        fields = ["child"]


class PumpingFilter(TagFilter):
    class Meta:
        model = models.Pumping
        fields = ["child"]


class SleepFilter(TagFilter):
    class Meta:
        model = models.Sleep
        fields = ["child"]


class TagAdminFilter(django_filters.FilterSet):
    class Meta:
        model = models.Tag
        fields = {"name": ["contains"]}


class TemperatureFilter(TagFilter):
    class Meta:
        model = models.Temperature
        fields = ["child"]


class TummyTimeFilter(TagFilter):
    class Meta:
        model = models.TummyTime
        fields = ["child"]


class WeightFilter(TagFilter):
    class Meta:
        model = models.Weight
        fields = ["child"]
