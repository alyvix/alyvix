# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The span recorder: the tree of spans of a run, their statuses, limits and rollups, the
measures as data, the values and the log lines."""

import copy
import itertools
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest
from flows import DESCRIPTORS, START, Outcome, document, function, graph, node, run
from specs import FIXTURES, validator_for

from alyvix.flow import (
    Interpreter,
    NodeContext,
    NodeFailure,
    NodeTimeout,
    Position,
    RunResult,
    Secret,
    compile_testcase,
)
from alyvix.perf import MAX_VALUE_CHARACTERS, SpanRecorder, stable_measures
from alyvix.perf.recorder import _plain

_TESTCASE = validator_for("testcase.schema.json")
_SPAN = validator_for("report.schema.json#/$defs/span")
_VALUE = validator_for("report.schema.json#/$defs/value")
_LOG = validator_for("report.schema.json#/$defs/log")

# A node type that exists only here: it takes the time its config says, and can fail.
_DESCRIPTORS: dict[str, Mapping[str, Any]] = DESCRIPTORS | {
    "test.step": {
        "title": "Step",
        "exec": {"inputs": ["in"], "outputs": ["then", "on_failure"]},
        "data_inputs": [],
        "data_outputs": [{"id": "measure", "type": "measure"}],
        "measurable": True,
        "screenshot": True,
    },
    # Pure: asks the interpreter to stop while the node that reads it prepares its inputs.
    "test.stop_now": {"data_inputs": [], "data_outputs": [{"id": "value", "type": "integer"}]},
}
ENTRY = node("entry", "flow.function_entry")
# What a test keeps of an event of the recorder.
_EVENT_KEYS = {
    "span.started": "span_id",
    "span.finished": "span_id",
    "value.changed": "name",
    "log": "message",
}


def _kept(event: str, line: Mapping[str, Any]) -> object:
    """The number or name of an event; of a node event, the node and how it ended."""
    if event in _EVENT_KEYS:
        return line[_EVENT_KEYS[event]]
    return " ".join([line["ref"]["node"], line.get("status", "")]).strip()


@dataclass
class Recorded:
    """A run with a recorder, on a clock that only the steps move."""

    recorder: SpanRecorder
    result: RunResult
    # Values written by test.record nodes.
    seen: list[object]
    # The events the recorder sent, as (event, number or name).
    events: list[tuple[str, object]] = field(default_factory=list)

    def tree(self) -> list[tuple[object, ...]]:
        """Every span as (kind, name, status, name of the span around it)."""
        names = {span["span_id"]: span["name"] for span in self.recorder.spans}
        return [
            (span["kind"], span["name"], span["status"], names.get(span["parent_span_id"]))
            for span in self.recorder.spans
        ]

    def span(self, name: str) -> dict[str, Any]:
        found = [span for span in self.recorder.spans if span["name"] == name]
        assert len(found) == 1, f"{len(found)} spans are named {name}"
        return found[0]

    def statuses(self) -> dict[str, str]:
        return {span["name"]: span["status"] for span in self.recorder.spans}


def step(node_id: str, ms: float = 0, **fields: Any) -> dict[str, Any]:
    """A measured node that takes `ms` milliseconds. `fail` makes it fail after that time."""
    config = {"ms": ms, "fail": fields.pop("fail", "")}
    return node(node_id, "test.step", config=config, **{"title": node_id, **fields})


def record(
    testcase: dict[str, Any],
    *,
    secrets: dict[str, str] | None = None,
    camera_ms: float | None = None,
    prepare_ms: float | None = None,
    settle_ms: float | None = None,
) -> Recorded:
    """`camera_ms`: the run has a camera, and each of its pictures takes this time.
    `prepare_ms`: the run prepares something at its start, for this time, and logs a line.
    `settle_ms`: the run waits this time after each node."""
    _TESTCASE.validate(testcase)
    now = [0.0]

    def camera() -> int:
        assert camera_ms is not None
        now[0] += camera_ms / 1000
        return 0

    def prepare() -> None:
        assert prepare_ms is not None
        now[0] += prepare_ms / 1000
        recorder.runtime_log("info", "Ready.")

    def settle() -> None:
        assert settle_ms is not None
        now[0] += settle_ms / 1000

    events: list[tuple[str, object]] = []
    program = compile_testcase(testcase)
    recorder = SpanRecorder(
        program,
        _DESCRIPTORS,
        name="case",
        emit=lambda event, line: events.append((event, _kept(event, line))),
        secrets=(secrets or {}).values(),
        camera=None if camera_ms is None else camera,
        prepare=None if prepare_ms is None else prepare,
        settle=None if settle_ms is None else settle,
        clock=lambda: now[0],
    )

    def run_step(ctx: NodeContext) -> str:
        now[0] += ctx.setting("ms", int) / 1000
        extra = ctx.config.get("unmeasured_ms")
        if isinstance(extra, int):
            now[0] += extra / 1000
            ctx.unmeasured(extra)
        if ctx.config["fail"] == "timeout":
            raise NodeTimeout("timeout", "The step took too long.")
        if ctx.config["fail"]:
            raise NodeFailure(str(ctx.config["fail"]), "The step broke.")
        return "then"

    def stop_now(ctx: NodeContext) -> None:
        assert outcome.interpreter is not None
        outcome.interpreter.request_stop()
        ctx.set_output("value", 1)

    outcome = Outcome()
    outcome.interpreter = Interpreter(
        program,
        _DESCRIPTORS,
        outcome.implementations() | {"test.step": run_step, "test.stop_now": stop_now},
        secrets=secrets,
        observer=recorder,
        services={SpanRecorder: recorder},
    )
    result = outcome.interpreter.run()
    # What the recorder gives is what the report files hold.
    for span in recorder.spans:
        _SPAN.validate(span)
    for value in recorder.values:
        _VALUE.validate(value)
    for line in recorder.logs:
        _LOG.validate(line)
    assert [span["span_id"] for span in recorder.spans] == list(range(1, len(recorder.spans) + 1))
    return Recorded(recorder, result, outcome.seen, events)


def chain(*nodes: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """A graph where each node follows the one before it, from the start node."""
    ids = ["start", *(item["id"] for item in nodes)]
    edges = [f"{before}.then -> {after}" for before, after in itertools.pairwise(ids)]
    return graph([START, *nodes], [*edges, *fields.pop("edges", [])], **fields)


def group(nodes: list[str], **measure: Any) -> dict[str, Any]:
    """A group that is measured."""
    return {"id": "g1", "name": "Login", "nodes": nodes, "measure": {"enabled": True, **measure}}


# The tree ----------------------------------------------------------------------------------


def test_a_run_gives_a_run_span_with_its_graphs_and_its_measured_nodes() -> None:
    done = record(document(chain(step("a", 5), node("r", "test.record"), step("b", 7))))
    assert done.tree() == [
        ("run", "case", "ok", None),
        ("graph", "main", "ok", "case"),
        ("node", "a", "ok", "main"),
        ("node", "b", "ok", "main"),
        ("graph", "exit", "ok", "case"),
    ]
    assert done.span("a") == {
        "span_id": 3,
        "parent_span_id": 2,
        "kind": "node",
        "ref": {"graph": "main", "node": "a"},
        "name": "a",
        "iteration": [],
        "start_offset_us": 0,
        "wall_us": 5000,
        "duration_us": 5000,
        "timing_source": "wall",
        "status": "ok",
    }
    assert done.span("b")["start_offset_us"] == 5000
    assert done.span("main")["duration_us"] == 12000
    assert done.span("case") == {
        "span_id": 1,
        "parent_span_id": None,
        "kind": "run",
        "ref": {},
        "name": "case",
        "iteration": [],
        "start_offset_us": 0,
        "wall_us": 12000,
        "duration_us": 12000,
        "timing_source": "wall",
        "status": "ok",
    }
    assert (done.recorder.exit, done.recorder.state) == ("ok", 0)


def test_the_name_of_a_span_is_the_measure_name_then_the_title_then_the_automatic_name() -> None:
    # Without a title: the title of the type and the number of an id that an editor gave, or
    # the whole id when it has another form.
    numbered = node("n7", "test.step", config={"ms": 0, "fail": ""})
    plain = node("plain", "test.step", config={"ms": 0, "fail": ""})
    named = step("titled", measure={"enabled": True, "name": "Open the page"})
    last = step("off", measure={"enabled": False})
    done = record(document(chain(numbered, plain, step("login", title="Log in"), named, last)))
    assert [span["name"] for span in done.recorder.spans if span["kind"] == "node"] == [
        "Step 7",
        "Step plain",
        "Log in",
        "Open the page",
    ]


def test_a_node_in_a_loop_has_the_keys_of_the_loop() -> None:
    main = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 2}), step("a", 1)],
        ["start.then -> loop", "loop.body -> a"],
    )
    done = record(document(main))
    assert [span["iteration"] for span in done.recorder.spans if span["kind"] == "node"] == [
        [0],
        [1],
    ]


def test_the_recorder_sends_an_event_when_a_span_starts_and_when_it_ends() -> None:
    done = record(document(chain(step("a"))))
    assert done.events == [
        ("span.started", 1),
        ("span.started", 2),
        ("node.started", "start"),
        ("node.finished", "start ok"),
        ("node.started", "a"),
        ("span.started", 3),
        ("node.finished", "a ok"),
        ("span.finished", 3),
        ("span.finished", 2),
        ("span.started", 4),
        ("node.started", "start"),
        ("node.finished", "start ok"),
        ("span.finished", 4),
        ("span.finished", 1),
    ]


def test_every_node_that_runs_tells_its_start_and_its_end_also_without_a_span() -> None:
    hidden = group(["a", "late"], children=False)
    steps = [step("a"), step("late", fail="timeout"), step("never")]
    done = record(document(chain(*steps, groups=[hidden])))
    assert [event for event in done.events if event[0].startswith("node.")][:6] == [
        ("node.started", "start"),
        ("node.finished", "start ok"),
        ("node.started", "a"),
        ("node.finished", "a ok"),
        ("node.started", "late"),
        ("node.finished", "late timed_out"),
    ]
    # The spans of the two steps stay inside the group that hides them.
    assert "a" not in done.statuses()
    assert ("node.started", "never") not in done.events


def test_the_flow_holds_every_node_that_ran_in_order_with_its_span_when_it_has_one() -> None:
    hidden = group(["a"], children=False)
    steps = [step("a"), step("late", 7, fail="timeout"), step("never")]
    done = record(document(chain(*steps, groups=[hidden])))
    flow = done.recorder.flow
    assert [(line["ref"], line["status"]) for line in flow] == [
        ({"graph": "main", "node": "start"}, "ok"),
        ({"graph": "main", "node": "a"}, "ok"),
        ({"graph": "main", "node": "late"}, "timed_out"),
        # The start nodes of the graphs that run after a failure.
        ({"graph": "fail", "node": "start"}, "ok"),
        ({"graph": "exit", "node": "start"}, "ok"),
    ]
    # Only a node with a measure names a span; a node that never ran has no line.
    late = done.span("late")
    assert [line.get("span_id") for line in flow[:3]] == [None, None, late["span_id"]]
    assert (flow[2]["start_offset_us"], flow[2]["wall_us"]) == (
        late["start_offset_us"],
        late["wall_us"],
    )
    for line in flow:
        validator_for("report.schema.json#/$defs/step").validate(line)


def test_a_node_of_a_function_names_the_calls_that_lead_to_it() -> None:
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"], name="Log in")
    done = record(document(chain(call(), step("after", 1)), functions={"f": f}))
    inside = [line for line in done.recorder.flow if line["ref"]["graph"] == "f"]
    assert inside
    assert {tuple(sorted(call.items())) for line in inside for call in line["call_stack"]} == {
        (("graph", "main"), ("node", "call"))
    }
    caller = next(line for line in done.recorder.flow if line["ref"]["node"] == "call")
    # The call node ends after the nodes of its function.
    assert caller["start_offset_us"] + caller["wall_us"] >= max(
        line["start_offset_us"] + line["wall_us"] for line in inside
    )


# Limits and statuses -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ms", "status", "state"),
    [(4, "ok", 0), (5, "ok", 0), (6, "warning", 1), (10, "warning", 1), (11, "critical", 2)],
)
def test_a_node_over_a_limit_is_warning_or_critical_and_so_is_the_run(
    ms: int, status: str, state: int
) -> None:
    limits = {"enabled": True, "warning_ms": 5, "critical_ms": 10}
    done = record(document(chain(step("a", ms, measure=limits), step("b", 1))))
    assert done.statuses() == {"case": status, "main": status, "a": status, "b": "ok", "exit": "ok"}
    assert (done.span("a")["warning_ms"], done.span("a")["critical_ms"]) == (5, 10)
    assert "warning_ms" not in done.span("main")
    assert done.result.ok
    assert (done.recorder.exit, done.recorder.state) == (status, state)


def test_the_limits_of_the_test_case_are_the_limits_of_a_node_without_its_own() -> None:
    f = function([ENTRY, step("inner", 3)], ["entry.then -> inner"])
    call = node("call", "flow.call_function", config={"function": "f"})
    own = step("own", 3, measure={"enabled": True, "warning_ms": 50})
    testcase = document(chain(call, own), functions={"f": f})
    testcase["settings"]["measures"] |= {"warning_ms": 2, "critical_ms": 100}
    done = record(testcase)
    assert done.statuses() == {
        "case": "warning",
        "main": "warning",
        # A call and a graph have no limits unless they are given to them.
        "A function call": "warning",
        "inner": "warning",
        "own": "ok",
        "exit": "ok",
    }
    assert (done.span("inner")["warning_ms"], done.span("inner")["critical_ms"]) == (2, 100)
    assert (done.span("own")["warning_ms"], done.span("own")["critical_ms"]) == (50, 100)
    assert "warning_ms" not in done.span("A function call")


def test_a_graph_with_limits_of_its_own_does_not_take_the_status_of_its_nodes() -> None:
    slow = step("a", 6, measure={"enabled": True, "warning_ms": 5})
    main = chain(slow, measure={"enabled": True, "name": "Whole test", "critical_ms": 100})
    done = record(document(main))
    assert done.statuses() == {"case": "ok", "Whole test": "ok", "a": "warning", "exit": "ok"}


# Failures ----------------------------------------------------------------------------------


def test_a_failure_that_nothing_handles_fails_the_spans_around_it() -> None:
    done = record(document(chain(step("a", 2, fail="broken"), step("b"))))
    assert done.tree() == [
        ("run", "case", "failed", None),
        ("graph", "main", "failed", "case"),
        ("node", "a", "failed", "main"),
        ("node", "b", "not_executed", "main"),
        ("graph", "fail", "ok", "case"),
        ("graph", "exit", "ok", "case"),
    ]
    assert (done.span("a")["error_code"], done.span("a")["error_message"]) == (
        "broken",
        "The step broke.",
    )
    # The spans around a failed span are failed, but the error is not theirs.
    assert "error_code" not in done.span("main")
    assert done.span("b") == {
        "span_id": 4,
        "parent_span_id": 2,
        "kind": "node",
        "ref": {"graph": "main", "node": "b"},
        "name": "b",
        "iteration": [],
        "status": "not_executed",
    }
    assert (done.recorder.exit, done.recorder.state) == ("failed", 3)


def test_a_failure_of_a_node_without_a_span_fails_the_graph() -> None:
    main = chain(node("broken", "flow.fail", inputs={"message": "No.", "code": "no"}))
    done = record(document(main))
    assert done.statuses() == {"case": "failed", "main": "failed", "fail": "ok", "exit": "ok"}


def test_a_handled_failure_stays_on_its_span_and_does_not_fail_the_run() -> None:
    main = chain(step("a", fail="broken"), edges=["a.on_failure -> b"])
    main["nodes"].append(step("b"))
    done = record(document(main))
    assert done.statuses() == {"case": "ok", "main": "ok", "a": "failed", "b": "ok", "exit": "ok"}
    assert done.span("a")["attributes"] == {"handled": True}
    assert done.result.ok


def test_a_failure_that_a_try_handles_does_not_fail_the_run() -> None:
    main = graph(
        [START, node("try", "flow.try"), step("a", fail="broken"), step("b")],
        ["start.then -> try", "try.body -> a", "try.finally -> b"],
    )
    done = record(document(main))
    assert done.statuses() == {"case": "ok", "main": "ok", "a": "failed", "b": "ok", "exit": "ok"}
    assert done.span("a")["attributes"] == {"handled": True}


def test_a_failure_of_a_node_that_continues_fails_the_run_and_the_flow_goes_on() -> None:
    done = record(document(chain(step("a", fail="broken", on_failure="continue"), step("b"))))
    assert done.statuses() == {
        "case": "failed",
        "main": "failed",
        "a": "failed",
        "b": "ok",
        "exit": "ok",
    }
    assert "attributes" not in done.span("a")
    # The flow reached its end: the `fail` graph did not run.
    assert done.result.ok
    assert done.recorder.state == 3


def test_a_stop_request_fails_the_graph_and_the_rest_is_not_executed() -> None:
    ask = node("ask", "test.request", config={"kind": "stop"})
    done = record(document(chain(step("a"), ask, step("b")), exit_=chain(step("last"))))
    assert done.statuses() == {
        "case": "failed",
        "main": "failed",
        "a": "ok",
        "b": "not_executed",
        "exit": "ok",
        "last": "ok",
    }
    assert done.result.error_code == "stop_requested"


def test_the_report_of_the_fixture_has_the_same_shape() -> None:
    slow = step("n2", 10_000, fail="timeout", timeout_ms=10_000, title="open_login")
    after = step("n3", title="fill Password")
    limits = {"enabled": True, "warning_ms": 2000, "critical_ms": 4000}
    slow["measure"] = limits
    main = chain(slow, after, groups=[group(["n2", "n3"], rollup="wall_clock")])
    done = record(document(main))
    fixture = FIXTURES / "reports" / "portal_login_timeout" / "spans.jsonl"
    wanted = [_shape(json.loads(line)) for line in fixture.read_text("utf-8").splitlines()]
    assert [_shape(span) for span in done.recorder.spans] == wanted
    assert done.span("open_login")["timeout_ms"] == 10_000


def _shape(span: dict[str, Any]) -> tuple[object, ...]:
    limits = (span.get("warning_ms"), span.get("critical_ms"), span.get("timeout_ms"))
    return (
        span["span_id"],
        span["parent_span_id"],
        span["kind"],
        tuple(sorted(span["ref"].items())),
        span["name"] if span["kind"] != "run" else "",
        span["status"],
        limits,
        "start_offset_us" in span,
        span.get("error_code") is not None,
    )


# Groups ------------------------------------------------------------------------------------


def test_a_group_with_a_measure_holds_the_spans_of_its_nodes() -> None:
    main = chain(step("a", 5), step("b", 7), step("c", 2), groups=[group(["a", "b"], name="In")])
    done = record(document(main))
    assert done.tree() == [
        ("run", "case", "ok", None),
        ("graph", "main", "ok", "case"),
        ("group", "In", "ok", "main"),
        ("node", "a", "ok", "In"),
        ("node", "b", "ok", "In"),
        ("node", "c", "ok", "main"),
        ("graph", "exit", "ok", "case"),
    ]
    inside = done.span("In")
    assert inside["ref"] == {"graph": "main", "group": "g1"}
    assert (inside["start_offset_us"], inside["wall_us"], inside["duration_us"]) == (
        0,
        12000,
        12000,
    )


def test_a_group_ends_with_its_last_node() -> None:
    testcase = document(chain(step("a"), step("b"), groups=[group(["a"])]))
    now = [0.0]
    recorder = SpanRecorder(
        compile_testcase(testcase), _DESCRIPTORS, name="case", clock=lambda: now[0]
    )
    recorder.run_started()
    recorder.graph_started("main")
    a, b = (Position("main", name, (), ()) for name in "ab")
    recorder.before_node(a)
    now[0] = 0.005
    recorder.after_node(a, None, False)
    # Time that belongs to no node of the group.
    now[0] = 0.008
    recorder.before_node(b)
    (inside,) = [span for span in recorder.spans if span["kind"] == "group"]
    assert inside["wall_us"] == 5000


def test_a_group_in_the_body_of_a_loop_is_a_span_for_each_turn() -> None:
    loop = node("loop", "flow.for_range", inputs={"end": 2})
    main = graph(
        [START, loop, step("a", 3)],
        ["start.then -> loop", "loop.body -> a"],
        groups=[group(["a"])],
    )
    spans = record(document(main)).recorder.spans
    assert [
        (span["iteration"], span["duration_us"]) for span in spans if span["kind"] == "group"
    ] == [([0], 3000), ([1], 3000)]
    # A loop inside the group: one span, which holds the turns.
    main["groups"] = [group(["loop", "a"])]
    spans = record(document(main)).recorder.spans
    assert [
        (span["iteration"], span["duration_us"]) for span in spans if span["kind"] == "group"
    ] == [([], 6000)]


def test_a_group_without_a_measure_has_no_span() -> None:
    plain = {"id": "g1", "name": "Login", "nodes": ["a"]}
    assert record(document(chain(step("a"), groups=[plain]))).tree()[2] == (
        "node",
        "a",
        "ok",
        "main",
    )
    off = {"id": "g1", "name": "Login", "nodes": ["a"], "measure": {"enabled": False}}
    assert record(document(chain(step("a"), groups=[off]))).tree()[2] == ("node", "a", "ok", "main")


def test_the_measure_of_a_group_is_its_time_or_the_sum_of_its_spans() -> None:
    unmeasured = step("x", 3, measure={"enabled": False})
    nodes = (step("a", 5), unmeasured, step("b", 7))
    summed = record(
        document(chain(*nodes, groups=[group(["a", "x", "b"], rollup="sum_of_children")]))
    )
    assert (summed.span("Login")["wall_us"], summed.span("Login")["duration_us"]) == (15000, 12000)
    whole = record(document(chain(*nodes, groups=[group(["a", "x", "b"], rollup="wall_clock")])))
    assert (whole.span("Login")["wall_us"], whole.span("Login")["duration_us"]) == (15000, 15000)


def test_the_limits_of_a_group_are_compared_with_its_measure() -> None:
    slow = step("a", 6, measure={"enabled": True, "warning_ms": 5})
    for limit, status in ((100, "ok"), (4, "critical")):
        groups = [group(["a"], critical_ms=limit)]
        done = record(document(chain(slow, groups=groups)))
        assert done.statuses() == {
            "case": status,
            "main": status,
            "Login": status,
            "a": "warning",
            "exit": "ok",
        }


def test_a_group_that_hides_its_nodes_is_one_span_and_still_fails_with_them() -> None:
    groups = [group(["a", "b"], children=False)]
    done = record(document(chain(step("a", 5), step("b", 7), groups=groups)))
    assert done.tree()[2:4] == [("group", "Login", "ok", "main"), ("graph", "exit", "ok", "case")]
    assert done.span("Login")["duration_us"] == 12000
    broken = record(document(chain(step("a", fail="broken"), step("b"), groups=groups)))
    assert broken.statuses() == {
        "case": "failed",
        "main": "failed",
        "Login": "failed",
        "fail": "ok",
        "exit": "ok",
    }


def test_a_group_that_the_flow_did_not_reach_is_not_executed_with_its_nodes() -> None:
    main = chain(step("a", fail="broken"), step("b"), step("c"), groups=[group(["b", "c"])])
    done = record(document(main))
    assert done.tree()[2:6] == [
        ("node", "a", "failed", "main"),
        ("group", "Login", "not_executed", "main"),
        ("node", "b", "not_executed", "Login"),
        ("node", "c", "not_executed", "Login"),
    ]
    assert "start_offset_us" not in done.span("Login")


# Groups in groups --------------------------------------------------------------------------


def nested(page: list[str], form: list[str], **measures: Any) -> list[dict[str, Any]]:
    """The group "Form" with these nodes, in the group "Page" with these other nodes. Both
    are measured; `page_measure` and `form_measure` are the measures they have instead."""
    on = {"enabled": True}
    return [
        {
            "id": "form",
            "name": "Form",
            "parent": "page",
            "nodes": form,
            "measure": measures.get("form_measure", on),
        },
        {
            "id": "page",
            "name": "Page",
            "nodes": page,
            "measure": measures.get("page_measure", on),
        },
    ]


OFF = {"enabled": False}


def test_a_measured_group_in_a_measured_group_is_a_span_inside_its_span() -> None:
    steps = (step("a", 1), step("b", 2), step("c", 4), step("d", 8), step("e", 16))
    done = record(document(chain(*steps, groups=nested(["a", "d"], ["b", "c"]))))
    assert done.tree()[1:-1] == [
        ("graph", "main", "ok", "case"),
        ("group", "Page", "ok", "main"),
        ("node", "a", "ok", "Page"),
        ("group", "Form", "ok", "Page"),
        ("node", "b", "ok", "Form"),
        ("node", "c", "ok", "Form"),
        ("node", "d", "ok", "Page"),
        ("node", "e", "ok", "main"),
    ]
    for name, duration in (("page", 15.0), ("form", 6.0)):
        measure = done.recorder.measure_of("main", group=name)
        assert measure is not None
        assert measure["duration_ms"] == duration
    # The spans directly inside the page: a, the form and d.
    groups = nested(
        ["a", "d"], ["b", "c"], page_measure={"enabled": True, "rollup": "sum_of_children"}
    )
    assert record(document(chain(*steps, groups=groups))).span("Page")["duration_us"] == 15000


def test_a_group_without_a_measure_is_passed_over_in_the_tree() -> None:
    steps = (step("a"), step("b"), step("c"))
    inner = record(document(chain(*steps, groups=nested(["a", "c"], ["b"], page_measure=OFF))))
    assert inner.tree()[2:6] == [
        ("node", "a", "ok", "main"),
        ("group", "Form", "ok", "main"),
        ("node", "b", "ok", "Form"),
        ("node", "c", "ok", "main"),
    ]
    outer = record(document(chain(*steps, groups=nested(["a", "c"], ["b"], form_measure=OFF))))
    assert outer.tree()[2:6] == [
        ("group", "Page", "ok", "main"),
        ("node", "a", "ok", "Page"),
        ("node", "b", "ok", "Page"),
        ("node", "c", "ok", "Page"),
    ]


def test_a_group_that_hides_what_is_inside_hides_the_groups_too() -> None:
    hiding = {"enabled": True, "children": False}
    groups = nested(["a"], ["b", "c"], page_measure=hiding)
    done = record(document(chain(step("a", 1), step("b", 2), step("c", 4), groups=groups)))
    assert done.tree()[2:-1] == [("group", "Page", "ok", "main")]
    assert done.span("Page")["duration_us"] == 7000
    assert done.recorder.measure_of("main", group="form") is None
    # Also when the flow stops in the page, before the form or inside it.
    for name in ("a", "b"):
        steps = [step(item, fail="broken" if item == name else "") for item in ("a", "b", "c")]
        broken = record(document(chain(*steps, groups=groups)))
        assert broken.tree()[2:3] == [("group", "Page", "failed", "main")]
        assert broken.tree()[3][0] == "graph"


def test_a_group_ends_with_the_last_node_of_a_group_inside_it() -> None:
    names = ("loop", "b", "after")
    groups = nested(["loop"], ["b"])
    testcase = document(chain(*(step(name) for name in names), groups=groups))
    now = [0.0]
    recorder = SpanRecorder(
        compile_testcase(testcase), _DESCRIPTORS, name="case", clock=lambda: now[0]
    )
    recorder.run_started()
    recorder.graph_started("main")
    loop, b, after = (Position("main", name, (), ()) for name in names)

    def lasted() -> dict[str, int]:
        return {span["name"]: span["wall_us"] for span in recorder.spans if span["kind"] == "group"}

    # The page ends with a node of its own, which ends after the form.
    recorder.before_node(loop)
    recorder.before_node(b)
    now[0] = 0.005
    recorder.after_node(b, None, False)
    now[0] = 0.006
    recorder.after_node(loop, None, False)
    now[0] = 0.009
    recorder.before_node(after)
    assert lasted() == {"Form": 5000, "Page": 6000}
    recorder.after_node(after, None, False)
    # The page ends with a node of the form.
    recorder.spans.clear()
    recorder.before_node(b)
    now[0] = 0.011
    recorder.after_node(b, None, False)
    now[0] = 0.020
    recorder.before_node(after)
    assert lasted() == {"Form": 2000, "Page": 2000}


def test_groups_in_groups_begin_again_with_the_turns_of_the_loops_around_them() -> None:
    loop = node("loop", "flow.for_range", inputs={"end": 2})
    main = graph(
        [START, loop, step("a", 1), step("b", 2)],
        ["start.then -> loop", "loop.body -> a", "a.then -> b"],
    )

    def spans() -> list[tuple[str, list[int], int]]:
        return [
            (span["name"], span["iteration"], span["duration_us"])
            for span in record(document(main)).recorder.spans
            if span["kind"] == "group"
        ]

    # The loop is around both groups.
    main["groups"] = nested([], ["a", "b"])
    assert spans() == [
        ("Page", [0], 3000),
        ("Form", [0], 3000),
        ("Page", [1], 3000),
        ("Form", [1], 3000),
    ]
    # The loop is in the page, around the form.
    main["groups"] = nested(["loop"], ["a", "b"])
    assert spans() == [("Page", [], 6000), ("Form", [0], 3000), ("Form", [1], 3000)]
    # The loop is in the form.
    main["groups"] = nested([], ["loop", "a", "b"])
    assert spans() == [("Page", [], 6000), ("Form", [], 6000)]


def test_groups_in_groups_that_the_flow_did_not_reach_are_not_executed() -> None:
    names = ("a", "b", "c", "d")

    def tree(stop: str, **groups: list[str]) -> list[tuple[object, ...]]:
        steps = [step(name, fail="broken" if name == stop else "") for name in names]
        found = record(document(chain(*steps, groups=nested(**groups)))).tree()
        return [line for line in found if line[0] in ("group", "node") and line[1] != stop]

    # The flow was in neither.
    assert tree("a", page=["d"], form=["b", "c"]) == [
        ("group", "Page", "not_executed", "main"),
        ("group", "Form", "not_executed", "Page"),
        ("node", "b", "not_executed", "Form"),
        ("node", "c", "not_executed", "Form"),
        ("node", "d", "not_executed", "Page"),
    ]
    # The flow was in the page, not in the form.
    assert tree("a", page=["a", "d"], form=["b", "c"]) == [
        ("group", "Page", "failed", "main"),
        ("group", "Form", "not_executed", "Page"),
        ("node", "b", "not_executed", "Form"),
        ("node", "c", "not_executed", "Form"),
        ("node", "d", "not_executed", "Page"),
    ]
    # The flow was in both.
    assert tree("a", page=["c"], form=["a", "b"]) == [
        ("group", "Page", "failed", "main"),
        ("group", "Form", "failed", "Page"),
        ("node", "b", "not_executed", "Form"),
        ("node", "c", "not_executed", "Page"),
        ("node", "d", "not_executed", "main"),
    ]


def test_groups_in_groups_on_a_branch_that_was_not_taken_have_no_span() -> None:
    main = graph(
        [
            START,
            node("if", "flow.if", inputs={"condition": False}),
            step("a"),
            step("b"),
            step("c"),
        ],
        ["start.then -> if", "if.true -> a", "a.then -> b", "if.false -> c"],
        groups=nested(["a"], ["b"]),
    )
    assert record(document(main)).tree()[2:-1] == [("node", "c", "ok", "main")]


def test_groups_in_groups_of_a_function_that_was_not_called_are_not_executed() -> None:
    f = function([ENTRY, step("inner")], ["entry.then -> inner"], groups=nested([], ["inner"]))
    done = record(document(chain(step("a", fail="broken"), call()), functions={"f": f}))
    assert done.tree()[3:7] == [
        ("function_call", "A function call", "not_executed", "main"),
        ("group", "Page", "not_executed", "A function call"),
        ("group", "Form", "not_executed", "Page"),
        ("node", "inner", "not_executed", "Form"),
    ]


# Function calls ----------------------------------------------------------------------------


def test_the_time_of_a_picture_is_in_no_measure() -> None:
    pictured = step("inner", 4, screenshots={"on_success": True})
    f = function([ENTRY, pictured], ["entry.then -> inner"], name="Log in")
    main = chain(
        call(),
        step("a", 10, screenshots={"on_success": True}),
        step("b", 10),
        groups=[group(["a", "b"], name="Pair")],
    )
    done = record(document(main, functions={"f": f}), camera_ms=200)
    assert done.span("inner")["screenshots"] == {"on_success": 0}
    assert done.span("a")["screenshots"] == {"on_success": 0}
    assert "screenshots" not in done.span("b")
    durations = {span["name"]: span["duration_us"] for span in done.recorder.spans}
    assert durations == {
        "case": 24000,
        "main": 24000,
        "Log in call": 4000,
        "inner": 4000,
        "Pair": 20000,
        "a": 10000,
        "b": 10000,
        "exit": 0,
    }
    # The spans follow each other as if no picture was taken.
    assert done.span("Pair")["start_offset_us"] == 4000
    assert done.span("b")["start_offset_us"] == 14000


def test_what_the_run_prepares_at_its_start_is_in_no_measure() -> None:
    main = chain(step("a", 10), step("b", 5), groups=[group(["a", "b"], name="Pair")])
    done = record(document(main), prepare_ms=1500)
    durations = {span["name"]: span["duration_us"] for span in done.recorder.spans}
    assert durations == {
        "case": 15000,
        "main": 15000,
        "Pair": 15000,
        "a": 10000,
        "b": 5000,
        "exit": 0,
    }
    assert [span["start_offset_us"] for span in done.recorder.spans[:4]] == [0, 0, 0, 0]
    # The line of the preparation is at the start of the run, and the run says how long its
    # clock stood still.
    assert [(line["offset_us"], line["message"]) for line in done.recorder.logs] == [(0, "Ready.")]
    assert done.span("case")["attributes"] == {"unmeasured_ms": 1500}
    # Every node began after it on the clock of the machine, and its line of the flow says so.
    assert {line["unmeasured_us"] for line in done.recorder.flow} == {1_500_000}
    assert done.events[:2] == [("span.started", 1), ("log", "Ready.")]


def test_what_the_run_waits_for_after_each_node_is_in_no_measure() -> None:
    main = chain(step("a", 10), step("b", 5), groups=[group(["a", "b"], name="Pair")])
    done = record(document(main), settle_ms=250)
    durations = {span["name"]: span["duration_us"] for span in done.recorder.spans}
    assert durations["a"] == 10000
    assert durations["b"] == 5000
    assert durations["Pair"] == 15000
    assert durations["case"] == 15000
    # The second node began 250 ms later on the clock of the machine, and its line says so.
    waited = {line["ref"]["node"]: line["unmeasured_us"] for line in done.recorder.flow}
    assert (waited["a"], waited["b"]) == (0, 250_000)


def test_the_time_a_node_calls_unmeasured_is_in_no_measure() -> None:
    waiting = node("a", "test.step", config={"ms": 10, "fail": "", "unmeasured_ms": 300}, title="a")
    main = chain(waiting, step("b", 5), groups=[group(["a", "b"], name="Pair")])
    done = record(document(main))
    durations = {span["name"]: span["duration_us"] for span in done.recorder.spans}
    assert durations == {
        "case": 15000,
        "main": 15000,
        "Pair": 15000,
        "a": 10000,
        "b": 5000,
        "exit": 0,
    }


def call(node_id: str = "call", **fields: Any) -> dict[str, Any]:
    return node(node_id, "flow.call_function", config={"function": "f"}, **fields)


def test_a_call_is_a_span_that_holds_the_spans_of_the_function() -> None:
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"], name="Log in")
    done = record(document(chain(call(), step("after", 1)), functions={"f": f}))
    assert done.tree()[2:5] == [
        ("function_call", "Log in call", "ok", "main"),
        ("node", "inner", "ok", "Log in call"),
        ("node", "after", "ok", "main"),
    ]
    assert done.span("Log in call")["ref"] == {"graph": "main", "node": "call"}
    assert done.span("inner")["ref"] == {"graph": "f", "node": "inner"}
    assert done.span("Log in call")["duration_us"] == 4000


def test_the_measure_settings_of_a_function_are_those_of_its_calls() -> None:
    settings = {"enabled": True, "name": "Login time", "warning_ms": 3}
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"], measure=settings)
    done = record(document(chain(call()), functions={"f": f}))
    assert done.statuses()["Login time"] == "warning"
    # A call can say something else.
    quiet = call(measure={"enabled": True, "warning_ms": 50})
    assert record(document(chain(quiet), functions={"f": f})).statuses()["Login time"] == "ok"


def test_a_call_without_a_measure_leaves_the_spans_of_the_function_under_the_graph() -> None:
    f = function([ENTRY, step("inner")], ["entry.then -> inner"])
    done = record(document(chain(call(measure={"enabled": False})), functions={"f": f}))
    assert done.tree()[2] == ("node", "inner", "ok", "main")


def test_a_call_that_hides_its_nodes_is_one_span() -> None:
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"])
    hiding = call(measure={"enabled": True, "children": False})
    done = record(document(chain(hiding), functions={"f": f}))
    assert done.tree()[2:] == [
        ("function_call", "A function call", "ok", "main"),
        ("graph", "exit", "ok", "case"),
    ]
    assert done.span("A function call")["duration_us"] == 4000


def test_a_call_that_hides_its_nodes_hides_the_groups_of_the_function_too() -> None:
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"], groups=[group(["inner"])])
    shown = record(document(chain(call()), functions={"f": f}))
    assert shown.tree()[3] == ("group", "Login", "ok", "A function call")
    hiding = call(measure={"enabled": True, "children": False})
    done = record(document(chain(hiding), functions={"f": f}))
    assert done.tree()[2:] == [
        ("function_call", "A function call", "ok", "main"),
        ("graph", "exit", "ok", "case"),
    ]


def test_a_failure_in_a_function_fails_the_call() -> None:
    f = function(
        [ENTRY, step("inner", fail="broken"), step("rest")],
        ["entry.then -> inner", "inner.then -> rest"],
    )
    done = record(document(chain(call(), step("after")), functions={"f": f}))
    assert done.tree()[2:6] == [
        ("function_call", "A function call", "failed", "main"),
        ("node", "inner", "failed", "A function call"),
        ("node", "rest", "not_executed", "A function call"),
        ("node", "after", "not_executed", "main"),
    ]
    assert done.span("A function call")["error_code"] == "broken"


def test_a_failure_in_a_function_that_the_call_handles_does_not_fail_the_run() -> None:
    f = function([ENTRY, step("inner", fail="broken")], ["entry.then -> inner"])
    main = chain(call(), edges=["call.on_failure -> after"])
    main["nodes"].append(step("after"))
    done = record(document(main, functions={"f": f}))
    assert done.statuses() == {
        "case": "ok",
        "main": "ok",
        "A function call": "failed",
        "inner": "failed",
        "after": "ok",
        "exit": "ok",
    }
    assert done.span("A function call")["attributes"] == {"handled": True}
    assert "attributes" not in done.span("inner")


def test_a_call_that_was_not_executed_holds_the_nodes_of_its_function() -> None:
    f = function(
        [ENTRY, step("inner"), step("grouped")],
        ["entry.then -> inner", "inner.then -> grouped"],
        groups=[group(["grouped"], name="Inside")],
    )
    done = record(document(chain(step("a", fail="broken"), call()), functions={"f": f}))
    assert done.tree()[3:7] == [
        ("function_call", "A function call", "not_executed", "main"),
        ("node", "inner", "not_executed", "A function call"),
        ("group", "Inside", "not_executed", "A function call"),
        ("node", "grouped", "not_executed", "Inside"),
    ]


def test_each_failed_call_reports_what_it_did_not_execute() -> None:
    f = function(
        [ENTRY, step("inner", fail="broken"), step("rest")],
        ["entry.then -> inner", "inner.then -> rest"],
        groups=[group(["rest"], name="Inside")],
    )
    main = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 2}), call(), step("handled")],
        ["start.then -> loop", "loop.body -> call", "call.on_failure -> handled"],
    )
    done = record(document(main, functions={"f": f}))
    names = {span["span_id"]: span for span in done.recorder.spans}
    skipped = [
        (span["kind"], span["iteration"], names[span["parent_span_id"]]["span_id"])
        for span in done.recorder.spans
        if span["status"] == "not_executed"
    ]
    calls = [span["span_id"] for span in done.recorder.spans if span["kind"] == "function_call"]
    groups = [span["span_id"] for span in done.recorder.spans if span["kind"] == "group"]
    assert len(calls) == len(groups) == 2
    assert skipped == [
        ("group", [0], calls[0]),
        ("node", [0], groups[0]),
        ("group", [1], calls[1]),
        ("node", [1], groups[1]),
    ]


def test_a_stop_before_the_first_node_of_a_function_reports_its_nodes() -> None:
    f = function([ENTRY, step("inner")], ["entry.then -> inner"], inputs={"value": "integer"})
    # The request arrives while the call node reads its inputs: the function does not start.
    main = chain(call(), edges=["ask.value => call.value"])
    main["nodes"].append(node("ask", "test.stop_now"))
    done = record(document(main, functions={"f": f}))
    assert done.tree()[2:4] == [
        ("function_call", "A function call", "failed", "main"),
        ("node", "inner", "not_executed", "A function call"),
    ]
    assert done.span("A function call")["error_code"] == "stop_requested"
    assert done.result.error_code == "stop_requested"


# Measures as data --------------------------------------------------------------------------


def test_a_measured_node_gives_its_measure_as_a_value() -> None:
    limits = {"enabled": True, "warning_ms": 2}
    main = chain(
        step("a", 5, measure=limits), node("r", "test.record"), edges=["a.measure => r.value"]
    )
    done = record(document(main))
    measure = copy.copy(done.seen[0])
    assert isinstance(measure, dict)
    assert measure.pop("started_at") == done.recorder.started_at
    assert measure == {"name": "a", "status": "warning", "duration_ms": 5.0, "warning_ms": 2}


def get_measure(node_id: str, **config: str) -> list[dict[str, Any]]:
    """A node that reads a measure, and one that writes it into the list of the run."""
    return [
        node(node_id, "perf.get_measure", config=config),
        node(f"{node_id}_seen", "test.record"),
    ]


def test_get_measure_reads_the_measure_of_a_node_a_group_a_function_and_a_graph() -> None:
    f = function([ENTRY, step("inner", 4)], ["entry.then -> inner"])
    main = chain(step("a", 5), call(), groups=[group(["a"])])
    readers = [
        *get_measure("of_node", graph="main", node="a"),
        *get_measure("of_group", graph="main", group="g1"),
        *get_measure("of_inner", graph="f", node="inner"),
        *get_measure("of_function", graph="f"),
        *get_measure("of_main", graph="main"),
    ]
    edges = [f"{item['id'][:-5]}.measure => {item['id']}.value" for item in readers[1::2]]
    exit_ = chain(*readers[1::2], edges=edges)
    exit_["nodes"] += readers[::2]
    done = record(document(main, exit_=exit_, functions={"f": f}))
    assert done.result.ok
    assert [(seen["name"], seen["duration_ms"]) for seen in done.seen] == [  # type: ignore[index]
        ("a", 5.0),
        ("Login", 5.0),
        ("inner", 4.0),
        ("A function call", 4.0),
        ("main", 9.0),
    ]


def test_get_measure_fails_when_the_measure_is_not_there() -> None:
    reader, seen = get_measure("m", graph="main", node="later")
    main = chain(seen, step("later"), edges=["m.measure => m_seen.value"])
    main["nodes"].append(reader)
    done = record(document(main))
    assert done.result.error_code == "measure_not_available"


def test_a_custom_measure_goes_from_its_begin_node_to_its_end_node() -> None:
    settings = {"enabled": True, "name": "Checkout", "warning_ms": 10}
    main = chain(
        node("begin", "perf.scope_begin", measure=settings),
        step("a", 5),
        step("b", 7),
        node("end", "perf.scope_end", config={"scope": "begin"}),
        step("c", 100),
        node("r", "test.record"),
        edges=["end.measure => r.value"],
    )
    done = record(document(main))
    assert done.tree()[2:6] == [
        ("node", "Checkout", "warning", "main"),
        ("node", "a", "ok", "main"),
        ("node", "b", "ok", "main"),
        ("node", "c", "ok", "main"),
    ]
    assert done.span("Checkout")["duration_us"] == 12000
    assert done.span("Checkout")["ref"] == {"graph": "main", "node": "begin"}
    seen = done.seen[0]
    assert isinstance(seen, dict)
    assert (seen["name"], seen["status"], seen["duration_ms"]) == ("Checkout", "warning", 12.0)
    assert done.recorder.exit == "warning"


def test_a_custom_measure_without_its_end_node_ends_with_the_graph() -> None:
    begin = node("begin", "perf.scope_begin", measure={"enabled": True, "name": "Open"})
    done = record(document(chain(begin, step("a", 5))))
    assert (done.span("Open")["status"], done.span("Open")["duration_us"]) == ("ok", 5000)
    broken = record(document(chain(begin, step("a", 5, fail="broken"))))
    assert broken.span("Open")["status"] == "failed"


def test_a_custom_measure_that_begins_again_ends_the_one_before() -> None:
    begin = node("begin", "perf.scope_begin", measure={"enabled": True, "name": "Turn"})
    main = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 2}), begin, step("a", 3)],
        ["start.then -> loop", "loop.body -> begin", "begin.then -> a"],
    )
    done = record(document(main))
    turns = [span for span in done.recorder.spans if span["name"] == "Turn"]
    assert [(turn["iteration"], turn["duration_us"]) for turn in turns] == [
        ([0], 3000),
        ([1], 3000),
    ]


def test_an_end_node_without_an_open_measure_fails() -> None:
    main = chain(node("end", "perf.scope_end", config={"scope": "begin"}))
    assert record(document(main)).result.error_code == "measure_not_begun"


def assert_measure(**inputs: Any) -> dict[str, Any]:
    main = chain(
        step("a", 6),
        node("check", "perf.assert", inputs=inputs),
        node("r", "test.record"),
        edges=["a.measure => check.measure", "check.status => r.value"],
    )
    return document(main)


def test_assert_gives_the_status_of_a_measure_against_its_limits() -> None:
    done = record(assert_measure(warning_ms=5, critical_ms=10))
    assert done.seen == ["warning"]
    # The status counts for the graph, as the status of a measure does.
    assert done.statuses() == {"case": "warning", "main": "warning", "a": "ok", "exit": "ok"}
    assert record(assert_measure(warning_ms=6)).seen == ["ok"]


def test_assert_fails_over_the_critical_limit_unless_it_is_told_not_to() -> None:
    done = record(assert_measure(critical_ms=5))
    assert done.result.error_code == "measure_critical"
    assert done.result.error_message == "The measure 'a' took 6 ms: the critical limit is 5 ms."
    quiet = record(assert_measure(critical_ms=5, fail_on_critical=False))
    assert quiet.seen == ["critical"]
    assert (quiet.result.ok, quiet.recorder.exit) == (True, "critical")


def test_assert_without_limits_uses_the_limits_of_the_measure() -> None:
    testcase = assert_measure(fail_on_critical=False)
    testcase["graphs"]["main"]["nodes"][1]["measure"] = {"enabled": True, "critical_ms": 5}
    assert record(testcase).seen == ["critical"]


def test_assert_leaves_the_status_of_a_measure_that_failed() -> None:
    main = chain(
        step("a", 6, fail="broken"),
        edges=[
            "a.on_failure -> check",
            "check.then -> r",
            "a.measure => check.measure",
            "check.status => r.value",
        ],
    )
    main["nodes"] += [
        node("check", "perf.assert", inputs={"critical_ms": 1}),
        node("r", "test.record"),
    ]
    done = record(document(main))
    assert done.seen == ["failed"]
    assert (done.result.ok, done.recorder.exit) == (True, "ok")


def test_the_measure_nodes_need_a_recorder() -> None:
    begin = node("begin", "perf.scope_begin")
    outcome = run(document(graph([START, begin], ["start.then -> begin"])))
    assert outcome.result.error_code == "not_available"


# Values and log lines ----------------------------------------------------------------------


def test_the_values_of_the_variables_are_recorded_from_the_start_of_the_run() -> None:
    variables: list[dict[str, Any]] = [
        {"name": "total", "type": "float", "default": 0},
        {"name": "note", "type": "string"},
    ]
    main = chain(
        step("a", 5),
        node("set", "data.set_variable", config={"variable": "total"}, inputs={"value": 2.5}),
    )
    done = record(document(main, variables=variables))
    assert done.recorder.values == [
        {
            "offset_us": 0,
            "span_id": 1,
            "kind": "variable",
            "name": "total",
            "type": "float",
            "value": 0.0,
        },
        {
            "offset_us": 5000,
            "span_id": 2,
            "kind": "variable",
            "name": "total",
            "type": "float",
            "value": 2.5,
        },
    ]
    assert ("value.changed", "total") in done.events


def output(node_id: str, name: str, value: object) -> dict[str, Any]:
    return node(node_id, "util.set_output", inputs={"name": name, "value": value})


def test_set_output_stores_a_named_value_with_its_type() -> None:
    main = chain(
        output("number", "orders", 3),
        output("text", "customer", "Rossi"),
        output("list", "codes", {"value": ["a", "b"]}),
        output("map", "prices", {"value": {"a": 1.5, "b": 2}}),
        output("mixed", "mixed", {"value": [1, "a"]}),
        output("hidden", "password", {"param": "password"}),
    )
    parameters = [{"name": "password", "type": "secret"}]
    done = record(document(main, parameters=parameters), secrets={"password": "hunter2"})
    assert done.result.ok
    assert [(line["name"], line["type"], line["value"]) for line in done.recorder.values] == [
        ("orders", "integer", 3),
        ("customer", "string", "Rossi"),
        ("codes", "list<string>", ["a", "b"]),
        ("prices", "map<string,any>", {"a": 1.5, "b": 2}),
        ("mixed", "list<any>", [1, "a"]),
        ("password", "secret", "***"),
    ]
    assert {line["kind"] for line in done.recorder.values} == {"output"}
    assert done.recorder.outputs["orders"] == 3
    assert isinstance(done.recorder.outputs["password"], Secret)
    assert "hunter2" not in str(done.recorder.values)


def test_a_value_that_is_too_long_is_cut() -> None:
    done = record(document(chain(output("long", "page", "x" * (MAX_VALUE_CHARACTERS + 10)))))
    (line,) = done.recorder.values
    assert line["truncated"] is True
    assert len(line["value"]) == MAX_VALUE_CHARACTERS


def test_a_secret_given_back_as_a_text_is_masked_in_every_line_and_event() -> None:
    hidden = "Hunter2-Secret"
    reveal = node("reveal", "util.reveal_secret", inputs={"secret": {"param": "password"}})
    # Without the mask the JSON text of the value would be cut after 7 characters of the
    # secret: the mask comes first, so nothing of the secret stays.
    padding = "x" * (MAX_VALUE_CHARACTERS - 8)
    template = padding + "${text}" + "y" * 20
    long_text = node("long_text", "string.format", inputs={"template": template})
    said = node("said", "string.format", inputs={"template": "The page shows ${text} now."})
    f = function(
        [ENTRY, said, node("fail", "flow.fail", inputs={"code": "wrong"})],
        ["entry.then -> fail", "reveal.text => said.text", "said.text => fail.message"],
    )
    f["nodes"].append(reveal)
    main = chain(
        node("log", "util.log", inputs={"level": "info"}),
        node("long", "util.set_output", inputs={"name": "long"}),
        call(),
        edges=[
            "reveal.text => said.text",
            "said.text => log.message",
            "reveal.text => long_text.text",
            "long_text.text => long.value",
        ],
    )
    main["nodes"].extend([reveal, said, long_text])
    parameters = [{"name": "password", "type": "secret"}]
    done = record(
        document(main, parameters=parameters, functions={"f": f}),
        secrets={"password": hidden},
    )
    assert done.recorder.logs[0]["message"] == "The page shows *** now."
    (stored,) = done.recorder.values
    assert stored["truncated"] is True
    assert stored["value"].endswith("x***yyyy")
    call_span = done.span("A function call")
    assert call_span["error_message"] == "The page shows *** now."
    assert call_span["error_code"] == "wrong"
    assert ("log", "The page shows *** now.") in done.events
    assert hidden[:3].lower() not in repr([done.recorder.spans, done.recorder.values]).lower()
    assert hidden[:3].lower() not in repr(done.recorder.logs).lower()
    assert hidden.lower() not in repr(done.recorder.outputs).lower()
    # The run itself still knows what the page gave: only what leaves it is masked.
    assert done.result.error_message == f"The page shows {hidden} now."


def test_what_json_cannot_hold_is_left_out_of_a_stored_value() -> None:
    # A script of a page can give such numbers, and a picture is bytes.
    value = {"ratio": float("nan"), "sizes": [1.5, float("inf")], "picture": b"PNG"}
    assert _plain(value) == {"ratio": None, "sizes": [1.5, None], "picture": None}


def test_an_output_needs_a_name() -> None:
    assert record(document(chain(output("o", "", 1)))).result.error_code == "name_empty"


def test_a_log_line_of_a_node_is_a_line_of_the_user_with_the_span_around_it() -> None:
    line = node("log", "util.log", inputs={"message": "Half way.", "level": "warning"})
    done = record(document(chain(step("a", 5), line, groups=[group(["log"])])))
    assert done.recorder.logs == [
        {
            "offset_us": 5000,
            "source": "user",
            "level": "warning",
            "message": "Half way.",
            "span_id": done.span("Login")["span_id"],
        }
    ]
    assert ("log", "Half way.") in done.events


# The stable set ----------------------------------------------------------------------------


def test_in_the_stable_set_a_group_comes_before_the_groups_and_the_nodes_inside_it() -> None:
    marked = {"enabled": True, "always_reported": True}
    main = chain(
        step("a", measure=marked),
        step("b"),
        groups=nested(["b"], ["a"], page_measure=marked, form_measure=marked),
    )
    stable = stable_measures(compile_testcase(document(main)), _DESCRIPTORS)
    assert [item.name for item in stable] == ["Page", "Form", "a"]


def test_the_stable_set_is_what_the_test_case_marks_always_reported_in_its_order() -> None:
    marked = {"enabled": True, "always_reported": True}
    f = function(
        [ENTRY, step("inner", measure=marked)],
        ["entry.then -> inner"],
        name="Pay",
        measure=marked,
    )
    main = chain(
        step("a", measure=marked),
        step("off", measure={**marked, "enabled": False}),
        step("plain"),
        node("call", "flow.call_function", config={"function": "f"}),
        groups=[group(["off", "plain"], always_reported=True, critical_ms=9)],
        measure={**marked, "name": "Everything"},
    )
    testcase = document(main, functions={"f": f})
    testcase["settings"]["measures"] |= {"warning_ms": 2}
    stable = stable_measures(compile_testcase(testcase), _DESCRIPTORS)
    assert [(item.ref, item.name, item.warning_ms, item.critical_ms) for item in stable] == [
        ({"graph": "main"}, "Everything", None, None),
        # A node without limits has those of the test case; a call and a group have only theirs.
        ({"graph": "main", "node": "a"}, "a", 2, None),
        ({"graph": "main", "group": "g1"}, "Login", None, 9),
        ({"graph": "main", "node": "call"}, "Pay call", None, None),
        ({"graph": "f", "node": "inner"}, "inner", 2, None),
    ]
