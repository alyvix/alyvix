# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measure nodes: custom measures, reading a measure, comparing it with limits, watching
requests of the browser.

They work with the recorder of the run (`alyvix.perf.SpanRecorder`), and `perf.watch_request`
with its browser: a run without them cannot use them.
"""

from alyvix.flow import NodeContext, NodeFailure
from alyvix.nodes.registry import Registry
from alyvix.perf import SpanRecorder
from alyvix.web import WebSession, actions

NODES = Registry()

# A measure with one of these did not end: limits say nothing about it.
_NOT_MEASURED = ("failed", "timed_out", "not_executed")


@NODES.node("perf.scope_begin")
def scope_begin(ctx: NodeContext) -> str:
    # The recorder starts the measure when the flow reaches this node, and keeps it open.
    ctx.service(SpanRecorder)
    return "then"


@NODES.node("perf.scope_end")
def scope_end(ctx: NodeContext) -> str:
    measure = ctx.service(SpanRecorder).end_scope(ctx.position, ctx.setting("scope", str))
    if measure is None:
        raise NodeFailure("measure_not_begun", "The measure to end was not begun.")
    ctx.set_output("measure", measure)
    return "then"


@NODES.node("perf.get_measure")
def get_measure(ctx: NodeContext) -> None:
    measure = ctx.service(SpanRecorder).measure_of(
        ctx.setting("graph", str),
        node=str(ctx.config.get("node", "")),
        group=str(ctx.config.get("group", "")),
    )
    if measure is None:
        raise NodeFailure(
            "measure_not_available", "The measure is not there yet: what it measures did not end."
        )
    ctx.set_output("measure", measure)


@NODES.node("perf.assert")
def assert_(ctx: NodeContext) -> str:
    measure = ctx.typed("measure", dict)
    status = str(measure.get("status"))
    if status not in _NOT_MEASURED:
        # Without limits of its own, the node uses those the measure was taken with.
        warning = ctx.input("warning_ms", measure.get("warning_ms"))
        critical = ctx.input("critical_ms", measure.get("critical_ms"))
        duration = measure.get("duration_ms")
        if not isinstance(duration, int | float):
            raise NodeFailure("type_mismatch", "The input 'measure' is not a measure.")
        status = "ok"
        if isinstance(critical, int | float) and duration > critical:
            status = "critical"
        elif isinstance(warning, int | float) and duration > warning:
            status = "warning"
        if status == "critical" and ctx.typed("fail_on_critical", bool):
            ctx.set_output("status", status)
            raise NodeFailure(
                "measure_critical",
                f"The measure '{measure.get('name')}' took {duration:g} ms: "
                f"the critical limit is {critical:g} ms.",
            )
        ctx.service(SpanRecorder).note_status(ctx.position, status)
    ctx.set_output("status", status)
    return "then"


@NODES.node("perf.watch_request")
def watch_request(ctx: NodeContext) -> str:
    # The watch is kept by the browser of the run; the browser does not start for it.
    actions.watch_request(
        ctx.service(WebSession),
        ctx.typed("name", str),
        ctx.typed("url_pattern", str),
        method=ctx.typed("method", str),
        warning_ms=_milliseconds(ctx, "warning_ms"),
        critical_ms=_milliseconds(ctx, "critical_ms"),
    )
    return "then"


def _milliseconds(ctx: NodeContext, pin: str) -> float | None:
    """An optional limit; the type of the pin makes it a float."""
    value = ctx.input(pin, None)
    if value is not None and not isinstance(value, float):
        raise NodeFailure("type_mismatch", f"The input '{pin}' has a value of the wrong type.")
    return value
