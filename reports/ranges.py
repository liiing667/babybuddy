# -*- coding: utf-8 -*-
"""Timezone-aware date ranges for reports.

The report pages used to let Plotly decide the visible date range in the
browser.  That mixes the browser's timezone with the timezone configured on the
account, which can move the last day onto the next day and hide evening
entries.  This module centralises the conversion so the chart and the detail
list use exactly the same, inclusive date window.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from typing import Iterable, Mapping, Optional

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


DEFAULT_REPORT_DAYS = 7
MAX_REPORT_DAYS = 366


class ReportRangeError(ValueError):
    """An invalid range supplied to a report."""

    def __init__(self, field: str, message: str):
        self.field = field
        self.message = message
        super().__init__(message)


def configured_timezone():
    """The timezone the application was originally configured with.

    Naive/legacy timestamps have no timezone of their own, so they keep being
    interpreted with ``settings.TIME_ZONE`` rather than silently switching to
    whatever timezone the account uses today.
    """

    try:
        return ZoneInfo(str(settings.TIME_ZONE))
    except (AttributeError, ValueError, ZoneInfoNotFoundError):
        return datetime_timezone.utc


def account_timezone(user=None):
    """Return the timezone configured for ``user``, or the configured default."""

    timezone_name = None
    if user is not None:
        try:
            timezone_name = user.settings.timezone
        except (AttributeError, ValueError):
            timezone_name = None
    if timezone_name:
        try:
            return ZoneInfo(timezone_name)
        except (ValueError, ZoneInfoNotFoundError):
            pass
    return configured_timezone()


def normalize_datetime(value, tz=None):
    """Return an aware datetime in ``tz``.

    ``datetime.date`` values are expanded to midnight in the requested
    timezone.  Naive datetimes are considered legacy values and are interpreted
    with the original application timezone before being converted.
    """

    tz = tz or timezone.get_current_timezone()
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, configured_timezone())
        return value.astimezone(tz)
    if isinstance(value, date):
        return timezone.make_aware(datetime.combine(value, time.min), tz)
    raise TypeError("Expected a date or datetime, got {!r}".format(value))


def local_date(value, tz=None):
    """Return the local calendar date for a date/datetime value."""

    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return normalize_datetime(value, tz).date()


def _parse_date(value: str, tz) -> date:
    value = value.strip()
    if not value:
        raise ValueError("empty date")

    if len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError("expected YYYY-MM-DD")

    # A browser date-time input may append a time and an offset.  Respect the
    # offset, then use the calendar date in the account timezone.
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("expected an ISO date or datetime")

    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, tz)
    return parsed.astimezone(tz).date()


def _parse_days(params: Mapping, default: int = DEFAULT_REPORT_DAYS) -> int:
    raw = params.get("days")
    if raw in (None, ""):
        return default
    try:
        days = int(raw)
    except (TypeError, ValueError):
        raise ReportRangeError("days", "Days must be a whole number.")
    if days < 1:
        raise ReportRangeError("days", "Days must be at least 1.")
    if days > MAX_REPORT_DAYS:
        raise ReportRangeError(
            "days", "Days must be {0} or fewer.".format(MAX_REPORT_DAYS)
        )
    return days


@dataclass(frozen=True)
class ReportRange:
    """An inclusive local-date range and its aware UTC boundaries."""

    start_date: date
    end_date: date
    timezone: object
    requested_end: date
    days: int

    @property
    def timezone_name(self) -> str:
        return str(self.timezone)

    @property
    def start(self) -> datetime:
        return timezone.make_aware(
            datetime.combine(self.start_date, time.min),
            self.timezone,
        )

    @property
    def end_exclusive(self) -> datetime:
        next_day = self.end_date + timedelta(days=1)
        return timezone.make_aware(datetime.combine(next_day, time.min), self.timezone)

    @property
    def end(self) -> datetime:
        return self.end_exclusive - timedelta(microseconds=1)

    def dates(self) -> Iterable[date]:
        current = self.start_date
        while current <= self.end_date:
            yield current
            current += timedelta(days=1)

    def local_date(self, value) -> date:
        return local_date(value, self.timezone)

    def contains(self, value) -> bool:
        return self.start_date <= self.local_date(value) <= self.end_date

    def point_lookup(self, field_name: str) -> dict:
        """Lookup arguments for a single datetime/date field.

        The end is expressed as an exclusive boundary, which includes every
        microsecond of the selected last day without depending on a
        ``99:59:59.999999`` value.
        """

        return {
            field_name + "__gte": self.start,
            field_name + "__lt": self.end_exclusive,
        }

    def date_lookup(self, field_name: str) -> dict:
        """Inclusive lookup arguments for a plain ``DateField``."""

        return {
            field_name + "__gte": self.start_date,
            field_name + "__lte": self.end_date,
        }

    def overlap_q(self, start_field: str, end_field: str = None) -> Q:
        """Match entries that overlap the selected range.

        Used for activities with a start and an end (sleep, feeding, tummy
        time).  An entry that began the night before or ends after the selected
        day still belongs to the report because part of it happened in the
        range.
        """

        end_field = end_field or start_field
        return Q(**{start_field + "__lt": self.end_exclusive}) & Q(
            **{end_field + "__gte": self.start}
        )


def report_range_from_params(
    params: Mapping,
    user=None,
    default_days: int = DEFAULT_REPORT_DAYS,
    default_end: Optional[date] = None,
) -> Optional[ReportRange]:
    """Build a report range from request query parameters.

    Supported parameters are ``end`` (or ``end_date``/``date``), ``start``
    (or ``start_date``) and ``days``.  ``end`` wins over ``start``: if only an
    end is selected, the range ends there and includes ``days`` days ending
    with that date.

    Returns ``None`` if no range was requested so the existing "show all data"
    behaviour of reports stays available.
    """

    tz = account_timezone(user)
    end_raw = (
        params.get("end")
        or params.get("end_date")
        or params.get("date")
    )
    start_raw = params.get("start") or params.get("start_date")

    if end_raw in (None, "") and start_raw in (None, ""):
        return None

    days = _parse_days(params, default_days)
    start_date = None
    end_date = None

    if start_raw not in (None, ""):
        try:
            start_date = _parse_date(str(start_raw), tz)
        except ValueError as error:
            raise ReportRangeError("start", "Invalid start date: {0}.".format(error))

    if end_raw not in (None, ""):
        try:
            end_date = _parse_date(str(end_raw), tz)
        except ValueError as error:
            raise ReportRangeError("end", "Invalid end date: {0}.".format(error))
    elif default_end is not None:
        end_date = local_date(default_end, tz)

    if end_date is None:
        if start_date is None:
            return None
        end_date = start_date + timedelta(days=days - 1)

    if start_date is None:
        start_date = end_date - timedelta(days=days - 1)

    if start_date > end_date:
        raise ReportRangeError(
            "start", "The first day must be on or before the last day."
        )

    return ReportRange(
        start_date=start_date,
        end_date=end_date,
        timezone=tz,
        requested_end=end_date,
        days=(end_date - start_date).days + 1,
    )


def default_report_end(user=None) -> date:
    """The end date shown when a report range form is first opened."""

    return timezone.localdate(timezone=account_timezone(user))
