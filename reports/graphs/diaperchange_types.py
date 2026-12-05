# -*- coding: utf-8 -*-
from django.utils.translation import gettext as _
from django.utils.translation import get_language

import plotly.offline as plotly
import plotly.graph_objs as go

from reports import utils
from reports.ranges import local_date


def diaperchange_types(changes):
    """
    Create a graph showing types of totals for diaper changes.
    :param changes: a QuerySet of Diaper Change instances.
    :returns: a tuple of the graph's html and javascript.
    """
    # ``TruncDate`` in the database uses the database timezone (usually UTC).
    # An entry shortly after midnight in the account's timezone would then be
    # counted on the previous day.  Group the already-loaded entries with the
    # active account timezone so the chart and the detail list agree.
    totals = {}
    for change in changes:
        day = local_date(change.time)
        totals.setdefault(
            day,
            {"wet": 0, "solid": 0, "total": 0},
        )
        totals[day]["wet"] += 1 if change.wet else 0
        totals[day]["solid"] += 1 if change.solid else 0
        totals[day]["total"] += 1

    dates = sorted(totals, reverse=True)

    solid_trace = go.Scatter(
        mode="markers",
        name=_("Solid"),
        x=dates,
        y=[totals[day]["solid"] for day in dates],
    )
    wet_trace = go.Scatter(
        mode="markers",
        name=_("Wet"),
        x=dates,
        y=[totals[day]["wet"] for day in dates],
    )
    total_trace = go.Scatter(
        name=_("Total"),
        x=dates,
        y=[totals[day]["total"] for day in dates],
    )

    layout_args = utils.default_graph_layout_options()
    layout_args["barmode"] = "stack"
    layout_args["title"] = "<b>" + _("Diaper Change Types") + "</b>"
    layout_args["xaxis"]["title"] = _("Date")
    layout_args["xaxis"]["type"] = "date"
    layout_args["xaxis"]["autorange"] = True
    layout_args["xaxis"]["autorangeoptions"] = utils.autorangeoptions(total_trace.x)
    layout_args["xaxis"]["rangeselector"] = utils.rangeselector_date()
    layout_args["yaxis"]["title"] = _("Number of changes")

    fig = go.Figure(
        {
            "data": [solid_trace, wet_trace, total_trace],
            "layout": go.Layout(**layout_args),
        }
    )
    output = plotly.plot(
        fig,
        output_type="div",
        include_plotlyjs=False,
        config={"locale": get_language()},
    )
    return utils.split_graph_output(output)
