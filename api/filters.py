# -*- coding: utf-8 -*-
from core import models
from core.tag_expressions import parse_tag_expression
from django_filters import rest_framework as filters
from rest_framework.exceptions import ValidationError


class ChildFieldFilter(filters.FilterSet):
    class Meta:
        abstract = True
        fields = ["child"]


class TagsFieldFilter(filters.FilterSet):
    tags = filters.CharFilter(
        field_name="tags__name",
        label="tag",
        method="filter_tag_expression",
        help_text=(
            "A tag expression. Quote names containing spaces or commas, "
            'e.g. tags="nap, home" OR night. Combine with AND/OR and prefix '
            "a term with - or NOT to exclude it."
        ),
    )

    def filter_tag_expression(self, queryset, name, value):
        parsed = parse_tag_expression(value)
        if not parsed.is_valid:
            # DRF turns this into a 400 whose body points at the exact
            # characters the client must correct, instead of silently
            # splitting the value into non-existent tags.
            raise ValidationError(
                {
                    "tags": [
                        {
                            "message": item["message"],
                            "position": item["position"],
                        }
                        for item in parsed.errors
                    ]
                }
            )
        return parsed.filter_queryset(queryset, models.Tag, name)

    class Meta:
        abstract = True


class TimeFieldFilter(ChildFieldFilter):
    date = filters.IsoDateTimeFilter(field_name="time", label="DateTime")
    date_max = filters.IsoDateTimeFilter(
        field_name="time", label="Max. DateTime", lookup_expr="lte"
    )
    date_min = filters.IsoDateTimeFilter(
        field_name="time", label="Min. DateTime", lookup_expr="gte"
    )

    class Meta:
        abstract = True
        fields = sorted(ChildFieldFilter.Meta.fields + ["date", "date_max", "date_min"])


class StartEndFieldFilter(ChildFieldFilter):
    end = filters.IsoDateTimeFilter(field_name="end", label="End DateTime")
    end_max = filters.IsoDateTimeFilter(
        field_name="end", label="Max. End DateTime", lookup_expr="lte"
    )
    end_min = filters.IsoDateTimeFilter(
        field_name="end", label="Min. End DateTime", lookup_expr="gte"
    )
    start = filters.IsoDateTimeFilter(field_name="start", label="Start DateTime")
    start_max = filters.IsoDateTimeFilter(
        field_name="start", lookup_expr="lte", label="Max. End DateTime"
    )
    start_min = filters.IsoDateTimeFilter(
        field_name="start", lookup_expr="gte", label="Min. Start DateTime"
    )

    class Meta:
        abstract = True
        fields = sorted(
            ChildFieldFilter.Meta.fields
            + ["end", "end_max", "end_min", "start", "start_max", "start_min"]
        )


class AppDataFilter(ChildFieldFilter):
    updated_max = filters.IsoDateTimeFilter(
        field_name="updated", label="Max. Updated DateTime", lookup_expr="lte"
    )
    updated_min = filters.IsoDateTimeFilter(
        field_name="updated", label="Min. Updated DateTime", lookup_expr="gte"
    )

    class Meta(ChildFieldFilter.Meta):
        model = models.AppData
        fields = sorted(
            ChildFieldFilter.Meta.fields + ["app", "key", "updated_max", "updated_min"]
        )


class DiaperChangeFilter(TimeFieldFilter, TagsFieldFilter):
    class Meta(TimeFieldFilter.Meta):
        model = models.DiaperChange
        fields = sorted(
            TimeFieldFilter.Meta.fields + ["wet", "solid", "color", "amount"]
        )


class FeedingFilter(StartEndFieldFilter, TagsFieldFilter):
    class Meta(StartEndFieldFilter.Meta):
        model = models.Feeding
        fields = sorted(StartEndFieldFilter.Meta.fields + ["type", "method"])


class MedicationFilter(TimeFieldFilter, TagsFieldFilter):
    class Meta(TimeFieldFilter.Meta):
        model = models.Medication
        fields = sorted(TimeFieldFilter.Meta.fields + ["name", "dosage_unit"])


class NoteFilter(TimeFieldFilter, TagsFieldFilter):
    class Meta(TimeFieldFilter.Meta):
        model = models.Note


class PumpingFilter(StartEndFieldFilter):
    class Meta(StartEndFieldFilter.Meta):
        model = models.Pumping


class SleepFilter(StartEndFieldFilter, TagsFieldFilter):
    class Meta(StartEndFieldFilter.Meta):
        model = models.Sleep


class TemperatureFilter(TimeFieldFilter, TagsFieldFilter):
    class Meta(TimeFieldFilter.Meta):
        model = models.Temperature


class TimerFilter(StartEndFieldFilter):
    class Meta(StartEndFieldFilter.Meta):
        model = models.Timer
        fields = sorted(StartEndFieldFilter.Meta.fields + ["name", "user"])


class TummyTimeFilter(StartEndFieldFilter, TagsFieldFilter):
    class Meta(StartEndFieldFilter.Meta):
        model = models.TummyTime
