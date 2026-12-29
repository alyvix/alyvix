# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The span recorder: it turns what the interpreter tells an observer into the spans, values
and log lines of a run, in the form of `alyvix/spec/schemas/report.schema.json`.

The tree of spans:

- one `run` span, with one `graph` span for each event graph that ran;
- a `group` span for a group whose measure is enabled, each time the flow enters the group;
  it holds the spans of its nodes and of the groups inside it;
- a `node` span for a node whose type is measurable, unless its measure is switched off; for
  `flow.call_function` the span has the kind `function_call` and holds the spans of the
  function;
- a `detail` span inside a node span for a named measure that the node took inside itself
  (a watched request);
- inside the span of a code node, a `detail` span for each call of `alyvix.web` and each
  measure of the code (`alyvix.perf.measure`); a measure that the code declares and did not
  reach before it failed is a detail span without times;
- a node that the interpreter reports as not executed gets a span without times.

The status of a span that holds others is `failed` when something inside failed and the
failure was not handled, else what its own limits say, else the worst status inside.

The texts of a secret of the run never leave the recorder: every line it keeps and every event
it sends has `***` in their place, also where a page gave the value back as a plain text.
"""

import json
import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from alyvix.flow import NodeFailure, Observer, Position, Program, RunResult, Secret, masker
from alyvix.flow.code import Declared
from alyvix.flow.program import Graph, Group, Node, PinReference, node_name

# From best to worst. A span that holds a timed out span is failed, not timed out.
_STATUSES: Final = ("ok", "warning", "critical", "failed", "timed_out")
_FAILED: Final = _STATUSES.index("failed")
_STATES: Final = {"ok": 0, "warning": 1, "critical": 2, "failed": 3}
_LOG_LEVELS: Final = frozenset({"debug", "info", "warning", "error"})
_CALL: Final = "flow.call_function"
_SCOPE_BEGIN: Final = "perf.scope_begin"
# The JSON text of a stored value is cut at this length.
MAX_VALUE_CHARACTERS: Final = 65536
# The members of a line of the report whose form the schema fixes: names of the program,
# identifiers of the test case, error codes. They hold no text of the run, so they are not
# masked (a secret inside them would break their form). Every other member is masked, also
# one that a later version adds; in `ref` only the name of a detail is a text.
_NOT_TEXT: Final = frozenset(
    {"kind", "ref", "status", "timing_source", "error_code", "type", "source", "level"}
)

type Record = dict[str, Any]
type Emit = Callable[[str, Record], None]
# Takes a run screenshot of the page and gives its frame number; None when there is no picture.
type Camera = Callable[[], int | None]
type _Stack = tuple[PinReference, ...]


@dataclass
class _Open:
    """A span that is not finished yet."""

    record: Record
    settings: Mapping[str, Any]
    parent: "_Open | None"
    # Limits of its own; None: the limit does not exist.
    warning_ms: float | None = None
    critical_ms: float | None = None
    # The worst status of what counts inside, as an index of _STATUSES.
    worst: int = 0
    children: int = 0
    children_us: int = 0
    children_browser: bool = True
    # When the last thing inside ended, in microseconds from the start of the run.
    last_end: int | None = None
    # The measure that the node took on the clock of the browser.
    browser_us: int | None = None


@dataclass
class _Details:
    """The spans that the code of a running node makes inside its span."""

    # The span they hang under when no other detail is open.
    parent: _Open
    # The open details, the innermost last.
    open: list[_Open] = field(default_factory=list)
    # How many details of a name began under a span, by (span number, name).
    counts: dict[tuple[int, str], int] = field(default_factory=dict)
    # The number of the last span of each name: begun, or reported as not executed.
    reached: dict[str, int] = field(default_factory=dict)


@dataclass
class _Frame:
    """An event graph that runs, or one call of a function."""

    # The span the nodes of the graph hang under.
    parent: _Open
    # True when a scope above measures itself and not what is inside (`children: false`).
    hidden: bool
    # The groups the flow is in, the outermost first, each with its span when it has one.
    groups: list[tuple[Group, _Open | None]] = field(default_factory=list)
    # Custom measures begun by `perf.scope_begin` and not ended yet, by the id of that node.
    scopes: dict[str, _Open] = field(default_factory=dict)


class SpanRecorder(Observer):
    """Give it to the interpreter as its observer, and as a service for the nodes that work
    with measures. After the run, `spans`, `flow`, `values` and `logs` hold the lines of the
    report files, and `exit` the result of the run."""

    def __init__(
        self,
        program: Program,
        descriptors: Mapping[str, Mapping[str, Any]],
        *,
        name: str,
        emit: Emit | None = None,
        secrets: Iterable[str] = (),
        camera: Camera | None = None,
        prepare: Callable[[], None] | None = None,
        settle: Callable[[], None] | None = None,
        # Not `time.monotonic`: before Python 3.13 it moves in steps of 16 ms on Windows.
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        """`name` is the name of the test case, which the run span takes. `emit` gets every
        event when it happens: `span.started`, `span.finished`, `value.changed`, `log`, and
        `node.started` and `node.finished` for every node, also one without a span.
        `secrets` are the texts of the secret parameters of the run. `camera` takes the run
        screenshots; without it no node has one. `prepare` is called when the run starts,
        before its first graph: what it does (it starts the browser of the run) is in no
        measure. `settle` is called after every node, and its time is in no measure either:
        the run lets the video of a page that just opened take its first picture there."""
        self._mask = masker(secrets)
        self._camera = camera
        self._prepare = prepare
        self._settle = settle
        self._program = program
        self._descriptors = descriptors
        self._name = name
        self._emit = emit
        self._clock = clock
        self._zero = clock()
        # The seconds taken out of the measures: for them the clock of the spans stood still.
        self._unmeasured = 0.0
        # Where the clock of the spans stands still now; None when it runs.
        self._frozen: float | None = None
        self.started_at = datetime.now(UTC)
        self.spans: list[Record] = []
        # Every node the flow reached, in the order they began: what a replay follows.
        self.flow: list[Record] = []
        self._steps: dict[tuple[_Stack, str], Record] = {}
        self.values: list[Record] = []
        self.logs: list[Record] = []
        self.outputs: dict[str, object] = {}
        self.exit = "ok"
        self._next_id = 1
        self._run: _Open | None = None
        self._frames: dict[_Stack, _Frame] = {}
        self._nodes: dict[tuple[_Stack, str], _Open] = {}
        # The details of a node that runs code; None when the node hides what is inside it.
        self._details: dict[tuple[_Stack, str], _Details | None] = {}
        self._measures: dict[tuple[str, str, str], Record] = {}
        # For the reports of one stop: the span and the `hidden` flag for what is inside a
        # call that was not executed, and the spans of the groups that were not entered.
        self._skipped_calls: dict[_Stack, tuple[int, bool]] = {}
        self._skipped_groups: dict[tuple[_Stack, str], int] = {}

    def mask(self, text: str) -> str:
        """The text with `***` in place of each secret of the run."""
        return self._mask(text)

    @property
    def state(self) -> int:
        """The Nagios state of the run: 0 ok, 1 warning, 2 critical, 3 failed."""
        return _STATES[self.exit]

    # What the interpreter tells --------------------------------------------------------------

    def run_started(self) -> None:
        self._zero = self._clock()
        self.started_at = datetime.now(UTC)
        self._run = self._start("run", {}, self._name, (), None, {})
        for variable in self._program.variables.values():
            if variable.has_default:
                self._record_value(1, "variable", variable.name, variable.type, variable.default)
        if self._prepare is not None:
            self.off_the_clock(self._prepare)

    def run_finished(self, result: RunResult) -> None:
        if self._run is not None:
            if not result.ok:
                self._run.worst = max(self._run.worst, _FAILED)
            if self._unmeasured > 0:
                # The offsets of the spans are on the clock of the measures: the run took
                # this much longer on the clock of the machine.
                attributes = self._run.record.setdefault("attributes", {})
                attributes["unmeasured_ms"] = round(self._unmeasured * 1000, 3)
            self.exit = self._finish(self._run)["status"]
        # The order of the report file: by number, a span before the spans inside it.
        self.spans.sort(key=lambda record: record["span_id"])

    def graph_started(self, graph: str) -> None:
        settings = self._program.events[graph].measure or {}
        span = self._start(
            "graph", {"graph": graph}, settings.get("name", graph), (), self._run, settings
        )
        self._frames[()] = _Frame(span, settings.get("children") is False)

    def graph_finished(self, graph: str, failure: NodeFailure | None) -> None:
        frame = self._frames.pop(())
        self._end_frame(frame, failure is not None)
        if failure is not None:
            frame.parent.worst = max(frame.parent.worst, _FAILED)
        self._measures[graph, "graph", ""] = _measure(self._finish(frame.parent), self.started_at)

    def before_node(self, position: Position) -> None:
        self._send("node.started", _place_of(position))
        step = self._steps[position.call_stack, position.node] = {
            **_place_of(position),
            "start_offset_us": self._now(),
            # With the offset: when the node began on the clock of the machine, which is the
            # clock of a video of the run.
            "unmeasured_us": round(self._unmeasured * 1_000_000),
        }
        if position.call_stack:
            step["call_stack"] = [
                {"graph": graph, "node": node} for graph, node in position.call_stack
            ]
        self.flow.append(step)
        self._forget_skipped()
        graph = self._graph(position)
        node = graph.nodes[position.node]
        frame = self._frame(position)
        self._enter_groups(frame, graph, position)
        parent, hidden = self._place(frame, graph, node.id)
        settings = _settings(self._program, self._descriptors, node)
        if hidden or settings is None:
            return
        span = self._start(
            "function_call" if node.type == _CALL else "node",
            {"graph": graph.id, "node": node.id},
            _node_name(self._program, self._descriptors, node, settings),
            position.iteration,
            parent,
            settings,
            limits_of_testcase=node.type not in (_CALL, _SCOPE_BEGIN),
        )
        if node.timeout_ms is not None:
            span.record["timeout_ms"] = node.timeout_ms
        self._nodes[position.call_stack, node.id] = span
        step["span_id"] = span.record["span_id"]

    def after_node(
        self, position: Position, failure: NodeFailure | None, handled: bool
    ) -> Mapping[str, object] | None:
        # Before the span of the node ends: the status of the span, which knows the limits,
        # is the last word on the node.
        ended = "ok" if failure is None else "timed_out" if failure.timed_out else "failed"
        self._send("node.finished", {**_place_of(position), "status": ended})
        step = self._steps.pop((position.call_stack, position.node), None)
        if step is not None:
            step["wall_us"] = max(0, self._now() - step["start_offset_us"])
            step["status"] = ended
        return self._node_ended(position, failure, handled)

    def _node_ended(
        self, position: Position, failure: NodeFailure | None, handled: bool
    ) -> Mapping[str, object] | None:
        """End the span of a node; what the node gets as outputs."""
        self._forget_skipped()
        graph = self._graph(position)
        node = graph.nodes[position.node]
        frame = self._frame(position)
        if node.type == _CALL:
            callee = self._frames.pop((*position.call_stack, (graph.id, node.id)), None)
            if callee is not None:
                self._end_frame(callee, failure is not None)
        details = self._details.pop((position.call_stack, node.id), None)
        while details is not None and details.open:
            # The code left a measure open: it did not end well.
            left = details.open.pop()
            left.worst = _FAILED
            self._finish(left, contained=True)
        span = self._nodes.pop((position.call_stack, node.id), None)
        for _, group_span in _entered(frame, graph, node.id):
            if group_span is not None:
                group_span.last_end = self._now()
        if span is None:
            if failure is not None and not handled:
                # The node has no span, but its failure is one of the scope around it.
                parent, _ = self._place(frame, graph, node.id)
                parent.worst = max(parent.worst, _FAILED)
            return None
        if node.type == _SCOPE_BEGIN and failure is None:
            # The measure stays open until its `perf.scope_end` node, or the end of the graph.
            self._end_scope(frame, node.id)
            frame.scopes[node.id] = span
            return None
        measure = _measure(self._finish(span, failure, handled, node=node), self.started_at)
        self._measures[graph.id, "node", node.id] = measure
        if node.type == _CALL:
            self._measures[str(node.config.get("function")), "graph", ""] = measure
        return {"measure": measure}

    def not_executed(self, position: Position) -> None:
        graph = self._graph(position)
        node = graph.nodes[position.node]
        stack = position.call_stack
        # The groups around the node that the flow was not in: they were not executed either.
        missed = graph.groups_around(node.id)
        skipped = self._skipped_calls.get(stack)
        if skipped is None:
            frame = self._frame(position)
            parent, hidden = self._place(frame, graph, node.id)
            parent_id: int = parent.record["span_id"]
            missed = missed[len(_entered(frame, graph, node.id)) :]
        else:
            # A node of a function whose call was not executed.
            parent_id, hidden = skipped
        for group in missed:
            if hidden:
                break
            if group.measure is None or not _enabled(group.measure):
                continue
            key = (stack, group.id)
            if key not in self._skipped_groups:
                record = self._skip(
                    "group",
                    {"graph": graph.id, "group": group.id},
                    group.measure.get("name", group.name),
                    position.iteration,
                    parent_id,
                )
                self._skipped_groups[key] = record["span_id"]
            parent_id = self._skipped_groups[key]
            hidden = group.measure.get("children") is False
        settings = _settings(self._program, self._descriptors, node)
        if settings is not None and not hidden:
            record = self._skip(
                "function_call" if node.type == _CALL else "node",
                {"graph": graph.id, "node": node.id},
                _node_name(self._program, self._descriptors, node, settings),
                position.iteration,
                parent_id,
            )
            if node.type == _CALL:
                parent_id = record["span_id"]
                hidden = settings.get("children") is False
        if node.type == _CALL:
            self._skipped_calls[(*stack, (graph.id, node.id))] = (parent_id, hidden)

    def variable_changed(self, position: Position, name: str, kind: str, value: object) -> None:
        self._value(position, "variable", name, kind, value)

    def log(self, position: Position, level: str, message: str) -> None:
        record = {
            "offset_us": self._now(),
            "source": "user",
            "level": level if level in _LOG_LEVELS else "info",
            "message": message,
            "span_id": self._span_id(position),
        }
        self._keep(self.logs, "log", record)

    def node_timed(self, position: Position, duration_ms: float) -> None:
        span = self._nodes.get((position.call_stack, position.node))
        if span is not None:
            span.browser_us = max(0, round(duration_ms * 1000))

    def node_attribute(self, position: Position, name: str, value: str | float | bool) -> None:
        span = self._nodes.get((position.call_stack, position.node))
        if span is not None:
            span.record.setdefault("attributes", {})[name] = value

    def node_unmeasured(self, position: Position, duration_ms: float) -> None:
        if math.isfinite(duration_ms) and duration_ms > 0:
            self._unmeasured += duration_ms / 1000

    def node_detail(
        self,
        position: Position,
        name: str,
        started_at: datetime,
        duration_ms: float,
        warning_ms: float | None,
        critical_ms: float | None,
    ) -> None:
        """A `detail` span inside the span of the node, with only the limits it was given.
        Its status counts for the node as the status of any span inside."""
        node = self._nodes.get((position.call_stack, position.node))
        if node is None or not math.isfinite(duration_ms):
            return
        # The start comes from a clock that did not stand still for the unmeasured time.
        offset = ((started_at - self.started_at).total_seconds() - self._unmeasured) * 1_000_000
        duration = max(0, round(duration_ms * 1000))
        record: Record = {
            "span_id": self._next_id,
            "parent_span_id": node.record["span_id"],
            "kind": "detail",
            "ref": {**node.record["ref"], "detail": name},
            "name": name,
            "iteration": list(node.record["iteration"]),
            "start_offset_us": max(0, round(offset)),
        }
        self._next_id += 1
        self._send("span.started", record)
        status = "ok"
        if critical_ms is not None and duration_ms > critical_ms:
            status = "critical"
        elif warning_ms is not None and duration_ms > warning_ms:
            status = "warning"
        record.update(
            wall_us=duration, duration_us=duration, timing_source="browser", status=status
        )
        for limit, value in (("warning_ms", warning_ms), ("critical_ms", critical_ms)):
            if value is not None:
                record[limit] = value
        self._publish(record)
        node.worst = max(node.worst, _STATUSES.index(status))

    def runtime_log(self, level: str, message: str) -> None:
        """A line of the run log that the program writes, not a node of the user."""
        record = {
            "offset_us": self._now(),
            "source": "runtime",
            "level": level if level in _LOG_LEVELS else "info",
            "message": message,
        }
        self._keep(self.logs, "log", record)

    # What the nodes ask ----------------------------------------------------------------------

    def set_output(self, position: Position, name: str, value: object) -> None:
        """Store a named value of the run (`util.set_output`)."""
        self.outputs[name] = self._masked(value)
        self._value(position, "output", name, _type_of(value), value)

    def measure_of(self, graph: str, *, node: str = "", group: str = "") -> Record | None:
        """The last measure of a node or of a group of a graph, or of the graph itself: an
        event graph, or the last call of a function."""
        kind = "node" if node else "group" if group else "graph"
        return self._measures.get((graph, kind, node or group))

    def end_scope(self, position: Position, scope: str) -> Record | None:
        """End the custom measure that the `perf.scope_begin` node `scope` began in the same
        graph, and give it. None when no such measure is open."""
        frame = self._frames.get(position.call_stack)
        return None if frame is None else self._end_scope(frame, scope)

    def note_status(self, position: Position, status: str) -> None:
        """Count a status as one of what ran in the scope around a node (`perf.assert`)."""
        frame = self._frame(position)
        parent, _ = self._place(frame, self._graph(position), position.node)
        parent.worst = max(parent.worst, _STATUSES.index(status))

    # What the code of a node tells -----------------------------------------------------------

    def begin_detail(
        self,
        position: Position,
        name: str,
        *,
        warning_ms: float | None = None,
        critical_ms: float | None = None,
        key: int | str | None = None,
        node_limits: bool = False,
    ) -> bool:
        """Begin a span of kind `detail` inside the node that runs code: a measure of the
        code, or a call of `alyvix.web`. It hangs under the detail that is open, else under
        the span of the node. `node_limits`: without limits of its own it takes those of
        `settings.measures`, as a node does.

        A detail that begins again under the same span gets an iteration key by itself: 1,
        2, ...; `key` gives it one. False when the node hides what is inside it."""
        details = self._details_of(position)
        if details is None:
            return False
        parent = details.open[-1] if details.open else details.parent
        counted = (parent.record["span_id"], name)
        count = details.counts.get(counted, 0)
        details.counts[counted] = count + 1
        iteration = position.iteration
        if key is not None or count > 0:
            iteration = (*iteration, count if key is None else key)
        limits = {"warning_ms": warning_ms, "critical_ms": critical_ms}
        span = self._start(
            "detail",
            {"graph": position.graph, "node": position.node, "detail": name},
            name,
            iteration,
            parent,
            {limit: value for limit, value in limits.items() if value is not None},
            limits_of_testcase=node_limits,
        )
        details.open.append(span)
        details.reached[name] = span.record["span_id"]
        return True

    def end_detail(
        self,
        position: Position,
        *,
        failure: NodeFailure | None = None,
        failed: bool = False,
        browser_ms: float | None = None,
        attributes: Mapping[str, float | str] | None = None,
    ) -> None:
        """End the innermost detail of the node. `failure` is the failure of a call;
        `failed`: the code left the detail with an error. Neither counts for the spans
        around it: the code may handle it, and when it does not, the node fails.
        `attributes` are the details of the detail level of a call."""
        details = self._details.get((position.call_stack, position.node))
        if details is None or not details.open:
            return
        span = details.open.pop()
        if browser_ms is not None:
            span.browser_us = max(0, round(browser_ms * 1000))
        if attributes:
            span.record.setdefault("attributes", {}).update(attributes)
        if failed:
            span.worst = _FAILED
        self._finish(span, failure, contained=True)

    def mark(self, position: Position, name: str) -> None:
        """A point in time of the code: a detail that ends when it begins."""
        if not self.begin_detail(position, name):
            return
        details = self._details.get((position.call_stack, position.node))
        if details is not None:
            details.open[-1].record["attributes"] = {"mark": True}
        self.end_detail(position)

    def not_reached(self, position: Position, declared: Sequence[Declared]) -> None:
        """The code of a node stopped: the declared measures that did not begin are not
        executed."""
        details = self._details_of(position)
        if details is None:
            return
        around: int = details.parent.record["span_id"]
        for item in declared:
            if item.name in details.reached:
                continue
            parent = details.reached.get(item.parent or "", around)
            record = self._skip(
                "detail",
                {"graph": position.graph, "node": position.node, "detail": item.name},
                item.name,
                position.iteration,
                parent,
            )
            details.reached[item.name] = record["span_id"]

    def _details_of(self, position: Position) -> _Details | None:
        key = (position.call_stack, position.node)
        if key not in self._details:
            span = self._nodes.get(key)
            if span is not None:
                parent, hidden = span, span.settings.get("children") is False
            else:
                frame = self._frame(position)
                parent, hidden = self._place(frame, self._graph(position), position.node)
            self._details[key] = None if hidden else _Details(parent)
        return self._details[key]

    # Spans -----------------------------------------------------------------------------------

    def _now(self) -> int:
        clock = self._clock() if self._frozen is None else self._frozen
        return max(0, round((clock - self._zero - self._unmeasured) * 1_000_000))

    def shown(self, value: object) -> Record:
        """A value of the run as a host sees it: its type, and the value as JSON stores it,
        with the secrets hidden."""
        return {"type": _type_of(value), "value": self._masked(_plain(value))}

    def off_the_clock[T](self, work: Callable[[], T]) -> T:
        """Do `work` while the clock of the spans stands still: its time is in no measure. A
        host that holds the run between two nodes does it here."""
        begin = self._frozen = self._clock()
        try:
            return work()
        finally:
            self._frozen = None
            self._unmeasured += self._clock() - begin

    def _start(
        self,
        kind: str,
        ref: Record,
        name: str,
        iteration: tuple[int | str, ...],
        parent: _Open | None,
        settings: Mapping[str, Any],
        *,
        limits_of_testcase: bool = False,
    ) -> _Open:
        defaults = self._program.measures if limits_of_testcase else {}
        record: Record = {
            "span_id": self._next_id,
            "parent_span_id": None if parent is None else parent.record["span_id"],
            "kind": kind,
            "ref": ref,
            "name": name,
            "iteration": list(iteration),
            "start_offset_us": self._now(),
        }
        self._next_id += 1
        span = _Open(
            record,
            settings,
            parent,
            settings.get("warning_ms", defaults.get("warning_ms")),
            settings.get("critical_ms", defaults.get("critical_ms")),
        )
        self._send("span.started", record)
        if parent is not None:
            parent.children += 1
        return span

    def _finish(
        self,
        span: _Open,
        failure: NodeFailure | None = None,
        handled: bool = False,
        *,
        contained: bool = False,
        node: Node | None = None,
    ) -> Record:
        """End a span. A `contained` span that failed does not make the span around it
        fail. `node` is the node of a node span: it may take a run screenshot."""
        record = span.record
        end = self._now()
        if record["kind"] == "group" and span.last_end is not None:
            # A group ends with its last node, also one of a group inside it, not with the
            # first node after it.
            end = span.last_end
        record["wall_us"] = max(0, end - record["start_offset_us"])
        summed = span.settings.get("rollup") == "sum_of_children" and span.children > 0
        record["duration_us"] = span.children_us if summed else record["wall_us"]
        record["timing_source"] = "browser" if summed and span.children_browser else "wall"
        if span.browser_us is not None and self._program.measures["timing_source"] == "browser":
            record["duration_us"], record["timing_source"] = span.browser_us, "browser"
        milliseconds = record["duration_us"] / 1000
        if failure is not None:
            status = "timed_out" if failure.timed_out else "failed"
        elif span.worst >= _FAILED:
            status = "failed"
        elif span.critical_ms is not None and milliseconds > span.critical_ms:
            status = "critical"
        elif span.warning_ms is not None and milliseconds > span.warning_ms:
            status = "warning"
        elif span.warning_ms is not None or span.critical_ms is not None:
            status = "ok"
        else:
            status = _STATUSES[span.worst]
        record["status"] = status
        for limit in ("warning_ms", "critical_ms"):
            if getattr(span, limit) is not None:
                record[limit] = getattr(span, limit)
        if failure is not None:
            record["error_code"] = failure.code
            record["error_message"] = failure.message
            if handled:
                record.setdefault("attributes", {})["handled"] = True
        if node is not None:
            self._screenshot(node, record)
            if self._settle is not None:
                self.off_the_clock(self._settle)
        self._publish(record)
        parent = span.parent
        if parent is not None:
            parent.children_us += record["duration_us"]
            parent.children_browser &= record["timing_source"] == "browser"
            # A group inside is over when the next node begins: something else around it may
            # have ended later.
            parent.last_end = max(
                parent.last_end or 0, record["start_offset_us"] + record["wall_us"]
            )
            rank = _STATUSES.index(status)
            if not (failure is not None and handled) and not (contained and rank >= _FAILED):
                parent.worst = max(parent.worst, rank)
        return record

    def _screenshot(self, node: Node, record: Record) -> None:
        """The run screenshot of a node that can have one, as the settings ask. The clock of
        the spans stands still while it is taken, so its time is in no measure."""
        if self._camera is None or not self._descriptors.get(node.type, {}).get("screenshot"):
            return
        moment = "on_failure" if record["status"] in ("failed", "timed_out") else "on_success"
        # The settings of the node come before those of the test case.
        if {**self._program.screenshots, **(node.screenshots or {})}.get(moment) is True:
            frame = self.off_the_clock(self._camera)
            if frame is not None:
                record["screenshots"] = {moment: frame}

    def _skip(
        self, kind: str, ref: Record, name: str, iteration: tuple[int | str, ...], parent: int
    ) -> Record:
        record: Record = {
            "span_id": self._next_id,
            "parent_span_id": parent,
            "kind": kind,
            "ref": ref,
            "name": name,
            "iteration": list(iteration),
            "status": "not_executed",
        }
        self._next_id += 1
        self._publish(record)
        return record

    def _forget_skipped(self) -> None:
        self._skipped_calls.clear()
        self._skipped_groups.clear()

    def _publish(self, record: Record) -> None:
        self._keep(self.spans, "span.finished", record)

    def _keep(self, lines: list[Record], event: str, record: Record) -> None:
        """Add a line of the report, with the secrets masked in its texts, and send it."""
        record.update(self._hidden(record))
        lines.append(record)
        self._send(event, record)

    def _send(self, event: str, record: Record) -> None:
        if self._emit is not None:
            # A copy: the record of a span that has started still changes.
            self._emit(event, self._hidden(record))

    def _hidden(self, record: Record) -> Record:
        """A copy of a line of the report with `***` in place of each secret in its texts."""
        hidden = {
            key: value if key in _NOT_TEXT else self._masked(value) for key, value in record.items()
        }
        ref = record.get("ref", {})
        if "detail" in ref:
            hidden["ref"] = {**ref, "detail": self.mask(ref["detail"])}
        return hidden

    def _masked(self, value: object) -> object:
        if isinstance(value, str):
            return self.mask(value)
        if isinstance(value, list):
            return [self._masked(item) for item in value]
        if isinstance(value, dict):
            return {self.mask(str(key)): self._masked(item) for key, item in value.items()}
        return value

    # Places ----------------------------------------------------------------------------------

    def _graph(self, position: Position) -> Graph:
        if position.call_stack:
            return self._program.functions[position.graph]
        return self._program.events[position.graph]

    def _frame(self, position: Position) -> _Frame:
        stack = position.call_stack
        frame = self._frames.get(stack)
        if frame is None:
            # The first node of a function: its nodes hang under the span of the call node,
            # or where that span would be.
            caller_stack, (caller_graph, call) = stack[:-1], stack[-1]
            caller = self._frames[caller_stack]
            graph = (
                self._program.functions[caller_graph]
                if caller_stack
                else self._program.events[caller_graph]
            )
            parent, hidden = self._place(caller, graph, call)
            span = self._nodes.get((caller_stack, call))
            if span is not None:
                parent, hidden = span, hidden or span.settings.get("children") is False
            frame = self._frames[stack] = _Frame(parent, hidden)
        return frame

    def _place(self, frame: _Frame, graph: Graph, node_id: str) -> tuple[_Open, bool]:
        """The span a node of a running graph hangs under, and whether the node is hidden."""
        span = _innermost(_entered(frame, graph, node_id))
        if span is None:
            return frame.parent, frame.hidden
        return span, frame.hidden or span.settings.get("children") is False

    def _enter_groups(self, frame: _Frame, graph: Graph, position: Position) -> None:
        """The flow goes to a node: end the groups that it leaves, begin those that it
        enters."""
        kept = 0
        for _, span in _entered(frame, graph, position.node):
            if span is not None:
                iteration = span.record["iteration"]
                if list(position.iteration[: len(iteration)]) != iteration:
                    # A new turn of a loop around the group: the group begins again, and the
                    # groups inside it.
                    break
            kept += 1
        self._end_groups(frame, kept)
        for group in graph.groups_around(position.node)[kept:]:
            span, holder = None, _innermost(frame.groups)
            hidden = frame.hidden or (
                holder is not None and holder.settings.get("children") is False
            )
            if group.measure is not None and _enabled(group.measure) and not hidden:
                span = self._start(
                    "group",
                    {"graph": graph.id, "group": group.id},
                    group.measure.get("name", group.name),
                    position.iteration,
                    holder or frame.parent,
                    group.measure,
                )
            frame.groups.append((group, span))

    def _end_groups(self, frame: _Frame, kept: int = 0) -> None:
        """End the groups the flow is in, the innermost first, but not the first `kept`."""
        while len(frame.groups) > kept:
            group, span = frame.groups.pop()
            if span is not None:
                record = self._finish(span)
                self._measures[record["ref"]["graph"], "group", group.id] = _measure(
                    record, self.started_at
                )

    def _end_frame(self, frame: _Frame, failed: bool) -> None:
        """A graph is over: end the custom measures that are still open, and its groups."""
        for scope in list(frame.scopes):
            if failed:
                frame.scopes[scope].worst = _FAILED
            self._end_scope(frame, scope)
        self._end_groups(frame)

    def _end_scope(self, frame: _Frame, scope: str) -> Record | None:
        span = frame.scopes.pop(scope, None)
        if span is None:
            return None
        record = self._finish(span)
        measure = _measure(record, self.started_at)
        self._measures[record["ref"]["graph"], "node", scope] = measure
        return measure

    # Values ----------------------------------------------------------------------------------

    def _span_id(self, position: Position) -> int:
        span = self._nodes.get((position.call_stack, position.node))
        if span is None:
            frame = self._frames.get(position.call_stack)
            if frame is None:
                return 1
            span, _ = self._place(frame, self._graph(position), position.node)
        found: int = span.record["span_id"]
        return found

    def _value(self, position: Position, kind: str, name: str, type_: str, value: object) -> None:
        self._record_value(self._span_id(position), kind, name, type_, value)

    def _record_value(self, span_id: int, kind: str, name: str, type_: str, value: object) -> None:
        record: Record = {
            "offset_us": self._now(),
            "span_id": span_id,
            "kind": kind,
            "name": name,
            "type": type_,
            # Masked before it is cut: a cut in the middle of a secret would leave its start.
            "value": self._masked(_plain(value)),
        }
        text = json.dumps(record["value"], ensure_ascii=False)
        if len(text) > MAX_VALUE_CHARACTERS:
            record["value"] = text[:MAX_VALUE_CHARACTERS]
            record["truncated"] = True
        self._keep(self.values, "value.changed", record)


def _place_of(position: Position) -> Record:
    """A node of a run as the node events name it, in the words of a span."""
    return {
        "ref": {"graph": position.graph, "node": position.node},
        "iteration": list(position.iteration),
    }


def _entered(frame: _Frame, graph: Graph, node_id: str) -> list[tuple[Group, _Open | None]]:
    """The groups around a node that the flow is in, the outermost first."""
    around = graph.groups_around(node_id)
    return [
        entered for entered, group in zip(frame.groups, around, strict=False) if entered[0] is group
    ]


def _innermost(groups: Sequence[tuple[Group, _Open | None]]) -> _Open | None:
    """The span of the innermost of these groups that has one."""
    return next((span for _, span in reversed(groups) if span is not None), None)


def _enabled(settings: Mapping[str, Any] | None) -> bool:
    return settings is not None and settings.get("enabled") is True


def _settings(
    program: Program, descriptors: Mapping[str, Mapping[str, Any]], node: Node
) -> Mapping[str, Any] | None:
    """The measure settings of a node that has a span; None when it has none."""
    if not descriptors.get(node.type, {}).get("measurable"):
        return None
    settings: Mapping[str, Any] = node.measure or {}
    if node.type == _CALL:
        function = program.functions.get(str(node.config.get("function")))
        if function is not None:
            # The settings of the call node come before those of the function.
            settings = {**(function.measure or {}), **settings}
    return None if settings.get("enabled") is False else settings


def _node_name(
    program: Program,
    descriptors: Mapping[str, Mapping[str, Any]],
    node: Node,
    settings: Mapping[str, Any],
) -> str:
    """The name of a node in a run: the name of its measure, or else the name of the node."""
    if "name" in settings:
        return str(settings["name"])
    return node_name(program, descriptors, node)


@dataclass(frozen=True)
class Stable:
    """A measure of the stable set: the test case marks it `always_reported`."""

    # The `ref` of its spans.
    ref: Mapping[str, str]
    name: str
    warning_ms: float | None
    critical_ms: float | None


def stable_measures(program: Program, descriptors: Mapping[str, Mapping[str, Any]]) -> list[Stable]:
    """The measures that the test case marks `always_reported` and that can have a span, in
    the order of the test case: the event graphs, then the functions; in each graph the graph
    itself, then its nodes, each group just before its first node, and so before the groups
    inside it. The settings of a function are those of its calls, so a function marks each
    node that calls it."""
    found: list[Stable] = []
    for graph in (*program.events.values(), *program.functions.values()):
        if not graph.is_function and _reported(graph.measure):
            settings: Mapping[str, Any] = graph.measure or {}
            found.append(_stable({"graph": graph.id}, settings.get("name", graph.id), settings))
        seen: set[str] = set()
        for node in graph.nodes.values():
            for group in graph.groups_around(node.id):
                if group.id in seen:
                    continue
                seen.add(group.id)
                if _enabled(group.measure) and _reported(group.measure):
                    settings = group.measure or {}
                    ref = {"graph": graph.id, "group": group.id}
                    found.append(_stable(ref, settings.get("name", group.name), settings))
            node_settings = _settings(program, descriptors, node)
            if node_settings is not None and _reported(node_settings):
                # As a span takes them: a node without limits has those of the test case.
                defaults = program.measures if node.type not in (_CALL, _SCOPE_BEGIN) else {}
                found.append(
                    _stable(
                        {"graph": graph.id, "node": node.id},
                        _node_name(program, descriptors, node, node_settings),
                        {**defaults, **node_settings},
                    )
                )
    return found


def _reported(settings: Mapping[str, Any] | None) -> bool:
    return settings is not None and settings.get("always_reported") is True


def _stable(ref: Mapping[str, str], name: object, settings: Mapping[str, Any]) -> Stable:
    return Stable(ref, str(name), settings.get("warning_ms"), settings.get("critical_ms"))


def _measure(record: Record, started_at: datetime) -> Record:
    """A finished span as a value of the type `measure`."""
    measure: Record = {
        "name": record["name"],
        "status": record["status"],
        "duration_ms": record["duration_us"] / 1000,
        "started_at": started_at + timedelta(microseconds=record["start_offset_us"]),
    }
    for limit in ("warning_ms", "critical_ms"):
        if limit in record:
            measure[limit] = record[limit]
    return measure


def _plain(value: object) -> object:
    """A value as JSON stores it: a secret is `***`, a date is a text, and what JSON cannot
    hold (an image, a number that is not finite) is left out."""
    if isinstance(value, Secret):
        return "***"
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return None


def _type_of(value: object) -> str:
    """The type of the type system that a value has."""
    scalars: tuple[tuple[type, str], ...] = (
        (bool, "boolean"),
        (int, "integer"),
        (float, "float"),
        (str, "string"),
        (Secret, "secret"),
        (datetime, "datetime"),
    )
    for kind, name in scalars:
        if isinstance(value, kind):
            return name
    if isinstance(value, list | dict):
        items = list(value.values()) if isinstance(value, dict) else value
        inner = {_type_of(item) for item in items}
        scalar = inner.pop() if len(inner) == 1 else "any"
        if "<" in scalar:
            scalar = "any"
        return f"list<{scalar}>" if isinstance(value, list) else f"map<string,{scalar}>"
    return "any"
