# -*- coding: utf-8 -*-
from django.views.generic.detail import DetailView

from babybuddy.mixins import PermissionRequiredMixin
from core import models

from . import graphs, ranges


class ReportRangeMixin:
    """Apply an account-timezone date range consistently to report data.

    Report graphs and their detail list share the same filtered queryset so a
    selected end date cannot be shown on one day in the chart and the next day
    in the list.  The mixin is opt-in: without range parameters a report keeps
    showing all of its data.
    """

    report_date_field = None
    report_end_field = None
    report_overlap = False
    report_date_field_is_date = False
    report_detail_limit = 1000

    def get_report_range(self):
        if not hasattr(self, "_report_range"):
            try:
                self._report_range = ranges.report_range_from_params(
                    self.request.GET,
                    self.request.user,
                )
                self._report_range_error = None
            except ranges.ReportRangeError as error:
                self._report_range = None
                self._report_range_error = error
        return self._report_range

    def scope_report_queryset(self, queryset):
        report_range = self.get_report_range()
        if report_range is None or not self.report_date_field:
            return queryset
        if self.report_overlap:
            return queryset.filter(
                report_range.overlap_q(
                    self.report_date_field,
                    self.report_end_field,
                )
            )
        if self.report_date_field_is_date:
            return queryset.filter(
                **report_range.date_lookup(self.report_date_field)
            )
        return queryset.filter(**report_range.point_lookup(self.report_date_field))

    def _report_details(self, queryset, report_range):
        details = []
        if queryset is None:
            return details

        for instance in queryset[: self.report_detail_limit]:
            raw = getattr(instance, self.report_date_field, None)
            if raw is None:
                continue
            local = ranges.normalize_datetime(raw, report_range.timezone)
            if self.report_overlap:
                end_raw = getattr(instance, self.report_end_field, None) or raw
                local_end = ranges.normalize_datetime(end_raw, report_range.timezone)
                if (
                    local_end <= report_range.start
                    or local >= report_range.end_exclusive
                ):
                    continue
                if local < report_range.start:
                    local = report_range.start
            elif not (report_range.start <= local < report_range.end_exclusive):
                continue
            details.append(
                {
                    "date": local.date(),
                    "time": local.time(),
                    "datetime": local,
                    "object": instance,
                }
            )
        details.sort(key=lambda item: item["datetime"])
        return details

    def add_report_context(self, context, queryset=None):
        report_range = self.get_report_range()
        context["report_range"] = report_range
        context["report_range_error"] = getattr(self, "_report_range_error", None)
        context["report_default_end"] = ranges.default_report_end(self.request.user)
        context["report_timezone"] = str(
            ranges.account_timezone(self.request.user)
        )
        if report_range is not None:
            details = self._report_details(queryset, report_range)
            context["report_details"] = details
            context["report_detail_start"] = (
                details[0]["date"] if details else report_range.start_date
            )
            context["report_detail_end"] = (
                details[-1]["date"] if details else report_range.end_date
            )
        return context


class BMIChangeChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of BMI change over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_bmi",
    )
    template_name = "reports/bmi_change.html"
    report_date_field = "date"
    report_date_field_is_date = True

    def get_context_data(self, **kwargs):
        context = super(BMIChangeChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        objects = self.scope_report_queryset(models.BMI.objects.filter(child=child))
        if objects:
            context["html"], context["js"] = graphs.bmi_change(objects)
        self.add_report_context(context, objects)
        return context


class ChildReportList(PermissionRequiredMixin, DetailView):
    """
    Listing of available reports for a child.
    """

    model = models.Child
    permission_required = ("core.view_child",)
    template_name = "reports/report_list.html"


class DiaperChangeAmounts(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of diaper "amounts" - measurements of urine output.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_diaperchange",
    )
    template_name = "reports/diaperchange_amounts.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(DiaperChangeAmounts, self).get_context_data(**kwargs)
        child = context["object"]
        changes = self.scope_report_queryset(
            models.DiaperChange.objects.filter(child=child, amount__gt=0)
        )
        if changes and changes.count() > 0:
            context["html"], context["js"] = graphs.diaperchange_amounts(changes)
        self.add_report_context(context, changes)
        return context


class DiaperChangeLifetimesChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of diaper "lifetimes" - time between diaper changes.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_diaperchange",
    )
    template_name = "reports/diaperchange_lifetimes.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(DiaperChangeLifetimesChildReport, self).get_context_data(
            **kwargs
        )
        child = context["object"]
        changes = self.scope_report_queryset(
            models.DiaperChange.objects.filter(child=child)
        )
        if changes and changes.count() > 1:
            context["html"], context["js"] = graphs.diaperchange_lifetimes(changes)
        self.add_report_context(context, changes)
        return context


class DiaperChangeTypesChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of diaper changes by day and type.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_diaperchange",
    )
    template_name = "reports/diaperchange_types.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(DiaperChangeTypesChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        changes = self.scope_report_queryset(
            models.DiaperChange.objects.filter(child=child)
        )
        if changes:
            context["html"], context["js"] = graphs.diaperchange_types(changes)
        self.add_report_context(context, changes)
        return context


class DiaperChangeIntervalsChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of diaper change intervals.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_diaperchange",
    )
    template_name = "reports/diaperchange_intervals.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(DiaperChangeIntervalsChildReport, self).get_context_data(
            **kwargs
        )
        child = context["object"]
        changes = self.scope_report_queryset(
            models.DiaperChange.objects.filter(child=child)
        )
        if changes:
            context["html"], context["js"] = graphs.diaperchange_intervals(changes)
        self.add_report_context(context, changes)
        return context


class FeedingAmountsChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of daily feeding amounts over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_feeding",
    )
    template_name = "reports/feeding_amounts.html"
    report_date_field = "end"

    def __init__(self):
        super(FeedingAmountsChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(FeedingAmountsChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Feeding.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.feeding_amounts(instances)
        self.add_report_context(context, instances)
        return context


class FeedingDurationChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of feeding durations over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_feeding",
    )
    template_name = "reports/feeding_duration.html"
    report_date_field = "start"

    def __init__(self):
        super(FeedingDurationChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(FeedingDurationChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Feeding.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.feeding_duration(instances)
        self.add_report_context(context, instances)
        return context


class FeedingIntervalsChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of diaper change intervals.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_feeding",
    )
    template_name = "reports/feeding_intervals.html"
    report_date_field = "start"

    def get_context_data(self, **kwargs):
        context = super(FeedingIntervalsChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Feeding.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.feeding_intervals(instances)
        self.add_report_context(context, instances)
        return context


class FeedingPatternChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of feeding pattern.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_feeding",
    )
    template_name = "reports/feeding_pattern.html"
    report_date_field = "start"
    report_end_field = "end"
    report_overlap = True

    def __init__(self):
        super(FeedingPatternChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(FeedingPatternChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Feeding.objects.filter(child=child).order_by("start")
        )
        if instances:
            context["html"], context["js"] = graphs.feeding_pattern(instances)
        self.add_report_context(context, instances)
        return context


class HeadCircumferenceChangeChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of head circumference change over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_headcircumference",
    )
    template_name = "reports/head_circumference_change.html"
    report_date_field = "date"
    report_date_field_is_date = True

    def get_context_data(self, **kwargs):
        context = super(HeadCircumferenceChangeChildReport, self).get_context_data(
            **kwargs
        )
        child = context["object"]
        objects = self.scope_report_queryset(
            models.HeadCircumference.objects.filter(child=child)
        )
        if objects:
            (
                context["html"],
                context["js"],
            ) = graphs.head_circumference_change(objects)
        self.add_report_context(context, objects)
        return context


class HeightChangeChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of height change over time.
    """

    def __init__(
        self, sex=None, target_url="reports:report-height-change-child"
    ) -> None:
        self.model = models.Child
        self.permission_required = (
            "core.view_child",
            "core.view_height",
        )
        self.template_name = "reports/height_change.html"
        self.sex = sex
        self.target_url = target_url
        self.report_date_field = "date"
        self.report_date_field_is_date = True

    def get_context_data(self, **kwargs):
        context = super(HeightChangeChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        birthday = child.birth_date
        actual_heights = self.scope_report_queryset(
            models.Height.objects.filter(child=child)
        )
        percentile_heights = models.HeightPercentile.objects.filter(sex=self.sex)
        context["target_url"] = self.target_url
        if actual_heights:
            context["html"], context["js"] = graphs.height_change(
                actual_heights, percentile_heights, birthday, child.due_date
            )
        self.add_report_context(context, actual_heights)
        return context


class HeightChangeChildBoyReport(HeightChangeChildReport):
    def __init__(self):
        super(HeightChangeChildBoyReport, self).__init__(
            sex="boy", target_url="reports:report-height-change-child-boy"
        )


class HeightChangeChildGirlReport(HeightChangeChildReport):
    def __init__(self):
        super(HeightChangeChildGirlReport, self).__init__(
            sex="girl", target_url="reports:report-height-change-child-girl"
        )


class PumpingAmounts(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of pumping milk amounts collected.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_pumping",
    )
    template_name = "reports/pumping_amounts.html"
    report_date_field = "start"

    def get_context_data(self, **kwargs):
        context = super(PumpingAmounts, self).get_context_data(**kwargs)
        child = context["object"]
        changes = self.scope_report_queryset(
            models.Pumping.objects.filter(child=child)
        )
        if changes and changes.count() > 0:
            context["html"], context["js"] = graphs.pumping_amounts(changes)
        self.add_report_context(context, changes)
        return context


class SleepPatternChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of sleep pattern comparing sleep to wake times by day.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_sleep",
    )
    template_name = "reports/sleep_pattern.html"
    report_date_field = "start"
    report_end_field = "end"
    report_overlap = True

    def __init__(self):
        super(SleepPatternChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(SleepPatternChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Sleep.objects.filter(child=child).order_by("start")
        )
        if instances:
            context["html"], context["js"] = graphs.sleep_pattern(instances)
        self.add_report_context(context, instances)
        return context


class SleepTotalsChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of total sleep by day.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_sleep",
    )
    template_name = "reports/sleep_totals.html"
    report_date_field = "start"
    report_end_field = "end"
    report_overlap = True

    def __init__(self):
        super(SleepTotalsChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(SleepTotalsChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Sleep.objects.filter(child=child).order_by("start")
        )
        if instances:
            context["html"], context["js"] = graphs.sleep_totals(instances)
        self.add_report_context(context, instances)
        return context


class TemperatureChangeChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of temperature change over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_temperature",
    )
    template_name = "reports/temperature_change.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(TemperatureChangeChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        objects = self.scope_report_queryset(
            models.Temperature.objects.filter(child=child)
        )
        if objects:
            context["html"], context["js"] = graphs.temperature_change(objects)
        self.add_report_context(context, objects)
        return context


class TummyTimeDurationChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of tummy time durations over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_tummytime",
    )
    template_name = "reports/tummytime_duration.html"
    report_date_field = "start"

    def __init__(self):
        super(TummyTimeDurationChildReport, self).__init__()
        self.html = ""
        self.js = ""

    def get_context_data(self, **kwargs):
        context = super(TummyTimeDurationChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.TummyTime.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.tummytime_duration(instances)
        self.add_report_context(context, instances)
        return context


class WeightChangeChildReport(ReportRangeMixin, PermissionRequiredMixin, DetailView):
    """
    Graph of weight change over time.
    """

    def __init__(
        self, sex=None, target_url="reports:report-weight-change-child"
    ) -> None:
        self.model = models.Child
        self.permission_required = (
            "core.view_child",
            "core.view_weight",
        )
        self.template_name = "reports/weight_change.html"
        self.sex = sex
        self.target_url = target_url
        self.report_date_field = "date"
        self.report_date_field_is_date = True

    def get_context_data(self, **kwargs):
        context = super(WeightChangeChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        birthday = child.birth_date
        actual_weights = self.scope_report_queryset(
            models.Weight.objects.filter(child=child)
        )
        percentile_weights = models.WeightPercentile.objects.filter(sex=self.sex)
        context["target_url"] = self.target_url
        if actual_weights:
            context["html"], context["js"] = graphs.weight_change(
                actual_weights, percentile_weights, birthday, child.due_date
            )
        self.add_report_context(context, actual_weights)
        return context


class WeightChangeChildBoyReport(WeightChangeChildReport):
    def __init__(self):
        super(WeightChangeChildBoyReport, self).__init__(
            sex="boy", target_url="reports:report-weight-change-child-boy"
        )


class WeightChangeChildGirlReport(WeightChangeChildReport):
    def __init__(self):
        super(WeightChangeChildGirlReport, self).__init__(
            sex="girl", target_url="reports:report-weight-change-child-girl"
        )


class MedicationFrequencyChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of medication frequency over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_medication",
    )
    template_name = "reports/medication_frequency.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(MedicationFrequencyChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Medication.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.medication_frequency(instances)
        self.add_report_context(context, instances)
        return context


class MedicationIntervalsChildReport(
    ReportRangeMixin, PermissionRequiredMixin, DetailView
):
    """
    Graph of medication intervals over time.
    """

    model = models.Child
    permission_required = (
        "core.view_child",
        "core.view_medication",
    )
    template_name = "reports/medication_intervals.html"
    report_date_field = "time"

    def get_context_data(self, **kwargs):
        context = super(MedicationIntervalsChildReport, self).get_context_data(**kwargs)
        child = context["object"]
        instances = self.scope_report_queryset(
            models.Medication.objects.filter(child=child)
        )
        if instances:
            context["html"], context["js"] = graphs.medication_intervals(instances)
        self.add_report_context(context, instances)
        return context
