# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interpreter: it follows the execution edges of a test case and gives the nodes their
values.

One run has one flow of execution, in the thread that calls `Interpreter.run`. Only
`request_stop` and `request_break` may be called from another thread.

A debugger watches a run with the `watch` function of the interpreter: it is called before
each node and after it, with a `Scene`, and the run goes on when it returns.

The implementation of a node type is a function that takes a `NodeContext`. It reads its
inputs, sets its outputs and returns the id of the execution output where the flow goes on
(`None`: the flow of this branch ends here). It raises `NodeFailure` when the node fails.
"""

import copy
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final, Literal

from alyvix.flow.errors import (
    BreakLoop,
    Interrupted,
    NodeFailure,
    NodeTimeout,
    ProgramError,
    Return,
    StopPoint,
    UnhandledFailure,
)
from alyvix.flow.postdominators import LOOP_EXIT, postdominators
from alyvix.flow.program import (
    EVENT_GRAPHS,
    Graph,
    Group,
    Named,
    Node,
    PinReference,
    Program,
    node_name,
)
from alyvix.flow.values import TypeMismatch, convert, render
from alyvix.testcase.migrations import JsonObject

_LOG = logging.getLogger(__name__)

# Function calls open inside each other. Recursion is refused by the validation; this keeps a
# test case that was not validated from using up the stack of the process.
MAX_CALL_DEPTH: Final = 32

_REQUIRED: Final = object()
# The outputs where the flow goes on after a failure of a node with `on_failure: continue`.
_NORMAL_OUTPUTS: Final = ("then", "completed")

type Implementation = Callable[["NodeContext"], str | None]
type IterationKey = int | str
type _Request = Literal["stop", "break"]


@dataclass(frozen=True)
class Position:
    """Where the flow is."""

    graph: str
    node: str
    # The `flow.call_function` nodes that lead here, outermost first, as (graph, node).
    call_stack: tuple[PinReference, ...]
    # Loop keys from the outermost loop inwards.
    iteration: tuple[IterationKey, ...]


class Observer:
    """What a run tells its surroundings. Every method does nothing here: a recorder of
    measures, a debugger or a log overrides the ones it needs. A pure node is not announced:
    it is a part of the node that reads it."""

    def run_started(self) -> None:
        """The run begins."""

    def run_finished(self, result: "RunResult") -> None:
        """The run is over."""

    def graph_started(self, graph: str) -> None:
        """An event graph begins: `main`, `fail` or `exit`."""

    def graph_finished(self, graph: str, failure: NodeFailure | None) -> None:
        """An event graph is over. `failure` is what stopped it: a failure that nothing
        handled, or a stop or break request."""

    def before_node(self, position: Position) -> None:
        """The flow reached a node. A debugger may wait here."""

    def after_node(
        self, position: Position, failure: NodeFailure | None, handled: bool
    ) -> Mapping[str, object] | None:
        """The node is over. `failure` is its own failure, or one from inside it (the body of
        a loop, a function that was called), or the stop or break request that ended the node
        before it was done. `handled` says that the failure is not one of
        the graph around the node: an edge on `on_failure` takes it, or a `Try` around the
        node. A failure of a node with `on_failure: continue` is not handled: the flow goes
        on, the failure stays.

        What is returned becomes outputs of the node: this is how a measurable node gets its
        `measure` output."""
        return None

    def not_executed(self, position: Position) -> None:
        """A graph stopped before this node, which would certainly have run: every way from
        the point of the stop to the end of the graph goes through it. Also the nodes of a
        function that such a node would have called."""

    def variable_changed(self, position: Position, name: str, kind: str, value: object) -> None:
        """A variable got a value."""

    def log(self, position: Position, level: str, message: str) -> None:
        """A line of the run log, written by a node."""

    def node_timed(self, position: Position, duration_ms: float) -> None:
        """The node that runs measured itself on a clock of its own (the clock of the
        browser)."""

    def node_attribute(self, position: Position, name: str, value: str | float | bool) -> None:
        """The node that runs says something small about itself: the URL it opens, the text
        it read."""

    def node_unmeasured(self, position: Position, duration_ms: float) -> None:
        """The node that runs just spent this time on something that is not part of what it
        measures (a wait that only collects details): no measure should hold it."""

    def node_detail(
        self,
        position: Position,
        name: str,
        started_at: datetime,
        duration_ms: float,
        warning_ms: float | None,
        critical_ms: float | None,
    ) -> None:
        """The node that runs took a named measure inside itself, on the clock of the
        browser (a watched request), with limits of its own."""


@dataclass(frozen=True)
class RunResult:
    """How a run ended. Without an error code the run is complete and nothing failed
    unhandled."""

    error_code: str | None = None
    error_message: str | None = None

    @property
    def ok(self) -> bool:
        return self.error_code is None


@dataclass(frozen=True)
class _DataInput:
    type: str
    has_default: bool
    default: object


@dataclass(frozen=True)
class _NodeType:
    """What the interpreter needs from a descriptor, with the implementation."""

    pure: bool
    exec_outputs: frozenset[str]
    inputs: Mapping[str, _DataInput]
    run: Implementation


@dataclass
class _Frame:
    """One event graph that runs, or one call of a function."""

    graph: Graph
    call_stack: tuple[PinReference, ...] = ()
    iteration: tuple[IterationKey, ...] = ()
    # The loops of this graph that run a turn now, outermost first.
    loops: list[str] = field(default_factory=list)
    # The last node the flow reached at the level where it is now.
    at: str | None = None
    # How many chains run now whose failure their node takes (`NodeContext.attempt`).
    attempts: int = 0
    arguments: dict[str, object] = field(default_factory=dict)
    variables: dict[str, object] = field(default_factory=dict)
    # Outputs of the nodes with execution pins, from their last execution.
    outputs: dict[str, dict[str, object]] = field(default_factory=dict)
    # End of the time budget of the function call, on the clock of the run.
    deadline: float | None = None
    # The groups the flow is in, the outermost first, each with the end of its budget.
    groups: list[tuple[Group, float | None]] = field(default_factory=list)


@dataclass(frozen=True)
class Variable:
    """A variable where the flow stands. `function` is the id of the function for a variable
    of a function. `value` is None also for a variable that has no value yet."""

    name: str
    function: str | None
    type: str
    value: object


class Scene:
    """What the watcher of a run sees where the flow stands: just before a node runs, or
    just after it ended. It is of use only during the call that gave it, on the thread of
    the run: the run waits for as long as the watcher does not return."""

    def __init__(
        self, run: "Interpreter", frame: _Frame, position: Position, before: bool, failed: bool
    ) -> None:
        self._run = run
        self._frame = frame
        self.position = position
        # True before the node runs; False after it ended, and then `failed` says how.
        self.before = before
        self.failed = failed

    @property
    def groups(self) -> tuple[str, ...]:
        """The ids of the groups around the node, the outermost first."""
        around = self._frame.graph.groups_around(self.position.node)
        return tuple(group.id for group in around)

    def variables(self) -> list[Variable]:
        """The variables of the test case, then those of the function that runs."""
        graph = self._frame.graph
        scopes: list[tuple[str | None, Mapping[str, Named], dict[str, object]]] = [
            (None, self._run._program.variables, self._run._variables)
        ]
        if graph.is_function:
            scopes.append((graph.id, graph.variables, self._frame.variables))
        return [
            Variable(name, function, definition.type, values.get(name))
            for function, definitions, values in scopes
            for name, definition in definitions.items()
        ]

    def set_variable(self, name: str, function: str | None, value: object) -> None:
        """Give a value to a variable of the test case, or of the function that runs when
        `function` is its id. Raises `NodeFailure` for a variable that is not there and for
        a value of the wrong type."""
        graph = self._frame.graph
        if function is None:
            definitions, values = self._run._program.variables, self._run._variables
        elif graph.is_function and function == graph.id:
            definitions, values = graph.variables, self._frame.variables
        else:
            raise NodeFailure("unknown_variable", "The run is not in this function now.")
        if name not in definitions:
            raise NodeFailure("unknown_variable", f"There is no variable named '{name}'.")
        kind = definitions[name].type
        if "secret" in kind:
            # The run hides the secrets it got at its start, and would not hide this one.
            raise NodeFailure("type_mismatch", f"The variable '{name}' holds a secret.")
        try:
            stored = convert(value, kind, literal=True)
        except TypeMismatch as error:
            raise NodeFailure("type_mismatch", f"The variable '{name}': {error}.") from None
        values[name] = stored
        self._run._observer.variable_changed(self.position, name, kind, stored)

    def pin(self, graph: str, node_id: str, pin: str, *, output: bool) -> object:
        """The value that a data pin of a node has now. Only the graph where the flow stands
        can be read. Raises `NodeFailure` when the pin has no value."""
        frame = self._frame
        node = frame.graph.nodes.get(node_id) if graph == frame.graph.id else None
        if node is None:
            raise NodeFailure(
                "unknown_node", "Only a node of the graph where the run stands can be read."
            )
        # The reading is an execution of its own: what the pure nodes give is computed now.
        reader = NodeContext(
            self._run, frame, node, self._run._type_of(node.type), self.position, {}, {}, None
        )
        return self._run._read(frame, (node_id, pin), reader) if output else reader.input(pin)


class Interpreter:
    """Runs a test case once: `main`, then `fail` after an unhandled failure, then `exit`."""

    def __init__(
        self,
        program: Program,
        descriptors: Mapping[str, Mapping[str, Any]],
        implementations: Mapping[str, Implementation],
        *,
        arguments: Mapping[str, object] | None = None,
        secrets: Mapping[str, str] | None = None,
        files: Mapping[str, str] | None = None,
        observer: Observer | None = None,
        services: Mapping[type, object] | None = None,
        watch: Callable[[Scene], None] | None = None,
        unfit: Mapping[tuple[str, str], str] | None = None,
    ) -> None:
        """`arguments` and `secrets` are the values of the parameters as JSON gives them.
        `files` are the paths of the files of the file parameters: the test case reads each
        one as a string.
        `services` are the objects that nodes work with (a recorder of measures, a browser
        session), by their class: `NodeContext.service` gives them to a node.
        `watch` is called before each node and after it; the run waits until it returns, and
        that time is in no budget and in no timeout.
        `unfit` are the nodes that have a problem, as (graph, node), each with the sentence
        of its problem: such a node fails with it when the flow reaches the node.
        Raises `ProgramError` when the arguments do not fit the parameters of the test case."""
        self._program = program
        self._descriptors = descriptors
        self._implementations = implementations
        self._observer = observer if observer is not None else Observer()
        self._services = dict(services or {})
        self._watch = watch
        self._unfit = unfit or {}
        # The time the run spent off its clock, in seconds: it waited for the watcher.
        self._watched_s = 0.0
        self._parameters = _parameter_values(program, arguments or {}, secrets or {}, files or {})
        self._variables = _defaults(program.variables)
        self._types: dict[str, _NodeType | None] = {}
        self._certain: dict[tuple[bool, str], dict[str, tuple[str, ...]]] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._phase = EVENT_GRAPHS[0]
        self._requests: dict[str, _Request] = {}

    def request_stop(self) -> None:
        """End the event graph that is running and go to `exit`. Safe from any thread."""
        self._request("stop")

    def request_break(self) -> None:
        """End the event graph that is running as a failure: `main` goes to `fail`, then
        `exit`. Safe from any thread."""
        self._request("break")

    def run(self) -> RunResult:
        self._observer.run_started()
        first = self._event("main")
        if first is not None and first.code != "stop_requested":
            self._event("fail")
        last = self._event("exit")
        failure = first if first is not None else last
        result = RunResult() if failure is None else RunResult(failure.code, failure.message)
        self._observer.run_finished(result)
        return result

    # Stop and break ------------------------------------------------------------------------

    def _request(self, kind: _Request) -> None:
        # A request belongs to the event graph that runs when it arrives. If that graph ends
        # before it sees the request, the request is void: `exit` is never skipped by a stop
        # that was meant for `main`.
        with self._lock:
            self._requests.setdefault(self._phase, kind)
            self._wake.set()

    def _asked(self) -> _Request | None:
        """The request to end the event graph that runs now."""
        with self._lock:
            return self._requests.get(self._phase)

    def _check_interrupt(self, frame: _Frame) -> None:
        kind = self._asked()
        if kind is not None:
            raise Interrupted(kind, _stop_point(frame))

    def _clock(self) -> float:
        """The clock of the budgets and of the timeouts: it stands still while the watcher
        holds the run."""
        return time.monotonic() - self._watched_s

    def off_the_clock(self, work: Callable[[], None]) -> None:
        """Do `work` while the clock of the budgets and of the timeouts stands still. Only
        for the thread of the run."""
        began = time.monotonic()
        try:
            work()
        finally:
            self._watched_s += time.monotonic() - began

    def _show(self, frame: _Frame, position: Position, before: bool, failed: bool = False) -> None:
        watch = self._watch
        if watch is not None:
            self.off_the_clock(lambda: watch(Scene(self, frame, position, before, failed)))

    def _wait(self, milliseconds: float, frame: _Frame) -> None:
        if self._wake.wait(max(milliseconds, 0.0) / 1000):
            self._check_interrupt(frame)

    # Flow of execution ---------------------------------------------------------------------

    def _event(self, name: str) -> NodeFailure | None:
        with self._lock:
            self._phase = name
            self._wake.clear()
        frame = _Frame(self._program.events[name])
        failure: NodeFailure | None = None
        self._observer.graph_started(name)
        try:
            self._run_chain(frame, frame.graph.entry)
        except UnhandledFailure as unhandled:
            self._abandon(frame, unhandled.where)
            failure = unhandled.failure
        except Interrupted as interrupted:
            self._abandon(frame, interrupted.where)
            failure = _interruption(interrupted.kind)
        self._observer.graph_finished(name, failure)
        return failure

    def _run_chain(self, frame: _Frame, node_id: str | None) -> None:
        """Run a node and the nodes after it, until an execution output has no edge."""
        graph = frame.graph
        while node_id is not None:
            position = Position(graph.id, node_id, frame.call_stack, frame.iteration)
            # The watcher may hold the run here; a request to end it may come meanwhile.
            self._show(frame, position, before=True)
            self._check_interrupt(frame)
            node = graph.nodes[node_id]
            frame.at = node_id
            self._enter_groups(frame, node_id)
            self._observer.before_node(position)
            failure: NodeFailure | None = None
            output: str | None = None
            try:
                output = self._execute(frame, node, position)
            except NodeFailure as raised:
                failure = raised
                if failure.origin is None:
                    failure.origin = (graph.id, node_id)
            except UnhandledFailure as passing:
                # A failure inside this node (the body of a loop, a branch of a sequence)
                # that nothing handled: it goes through, whatever this node says about its
                # own failures.
                self._observer.after_node(position, passing.failure, frame.attempts > 0)
                raise
            except (BreakLoop, Return):
                self._observer.after_node(position, None, False)
                self._show(frame, position, before=False)
                raise
            except Interrupted as interrupted:
                self._observer.after_node(position, _interruption(interrupted.kind), False)
                raise
            asked = None if failure is None else self._asked()
            if asked is not None:
                # The node failed after the run was asked to end: the request is what ends
                # the graph, whatever the node says about its own failures.
                self._observer.after_node(position, _interruption(asked), False)
                raise Interrupted(asked, _stop_point(frame))
            handled = False
            if failure is not None:
                output = self._output_after(frame, node)
                handled = output == "on_failure" or (output is None and frame.attempts > 0)
            given = self._observer.after_node(position, failure, handled)
            if given:
                frame.outputs.setdefault(node_id, {}).update(given)
            self._show(frame, position, before=False, failed=failure is not None)
            if failure is not None and output is None:
                raise UnhandledFailure(failure, _stop_point(frame))
            # Back at the level of this node, after the nodes it may have run inside.
            frame.at = node_id
            node_id = None if output is None else graph.exec_edges.get((node_id, output))

    def _enter_groups(self, frame: _Frame, node_id: str) -> None:
        around = frame.graph.groups_around(node_id)
        # The groups that are around the node before this one too: the flow is still in them.
        frame.groups = [
            entered
            for entered, group in zip(frame.groups, around, strict=False)
            if entered[0] is group
        ]
        now = self._clock()
        for group in around[len(frame.groups) :]:
            # The budget of a group counts from the node that enters it, each time.
            deadline = None if group.budget_ms is None else now + group.budget_ms / 1000
            frame.groups.append((group, deadline))

    def _check_fit(self, graph_id: str, node: Node) -> None:
        """Fail for a node that has a problem, before anything of it is used."""
        problem = self._unfit.get((graph_id, node.id))
        if problem is None:
            return
        # Not every node has a span of its own in the report: the sentence names the node.
        name = node_name(self._program, self._descriptors, node)
        unfit = NodeFailure(
            "node_invalid", f"The node '{name}' has a problem and cannot run. {problem}"
        )
        unfit.origin = (graph_id, node.id)
        raise unfit

    def _execute(self, frame: _Frame, node: Node, position: Position) -> str | None:
        self._check_fit(frame.graph.id, node)
        node_type = self._type_of(node.type)
        now = self._clock()
        budget = frame.deadline
        for _, deadline in frame.groups:
            budget = _earliest(budget, deadline)
        if budget is not None and now >= budget:
            raise NodeTimeout(
                "budget_exceeded",
                "The time budget of the group or of the function call ended before this step.",
            )
        own = None if node.timeout_ms is None else now + node.timeout_ms / 1000
        outputs: dict[str, object] = {}
        frame.outputs[node.id] = outputs
        deadline = _earliest(budget, own)
        return self._call(
            NodeContext(self, frame, node, node_type, position, outputs, {}, deadline)
        )

    def _call(self, context: "NodeContext") -> str | None:
        origin = (context.graph_id, context.node_id)
        try:
            return context.node_type.run(context)
        except NodeFailure as failure:
            if failure.origin is None:
                failure.origin = origin
            raise
        except Exception:
            # The last safety net around the code of a node: the details go to the technical
            # log, the user gets a message without them.
            _LOG.exception("the node %s of the graph %s raised an error", origin[1], origin[0])
            internal = NodeFailure(
                "internal_error", "The step failed because of an internal error."
            )
            internal.origin = origin
            raise internal from None

    def _output_after(self, frame: _Frame, node: Node) -> str | None:
        """The execution output where the flow goes on after a failure of this node; None
        when the node does not handle its failure."""
        if (node.id, "on_failure") in frame.graph.exec_edges:
            return "on_failure"
        node_type = self._types.get(node.type)
        if node.continue_on_failure and node_type is not None:
            for output in _NORMAL_OUTPUTS:
                if output in node_type.exec_outputs:
                    return output
        return None

    # Not executed --------------------------------------------------------------------------

    def _abandon(self, frame: _Frame, where: StopPoint) -> None:
        """A graph stopped: tell the observer the nodes that would certainly have run."""
        graph = frame.graph
        if where.node is None:
            following = (graph.entry, *self._after(graph, graph.entry))
        else:
            following = self._after(graph, where.node)
        iteration, loops = where.iteration, list(where.loops)
        for item in following:
            if loops and item == loops[-1]:
                # The loop that was running a turn: it is not "not executed".
                continue
            if loops and item == LOOP_EXIT + loops[-1]:
                # From here on the nodes are outside that loop: they do not have its key.
                loops.pop()
                iteration = iteration[:-1]
            elif not item.startswith(LOOP_EXIT):
                self._not_executed(graph, item, frame.call_stack, iteration)

    def _not_executed(
        self,
        graph: Graph,
        node_id: str,
        call_stack: tuple[PinReference, ...],
        iteration: tuple[IterationKey, ...],
    ) -> None:
        self._observer.not_executed(Position(graph.id, node_id, call_stack, iteration))
        node = graph.nodes[node_id]
        function = self._program.functions.get(str(node.config.get("function")))
        if (
            node.type == "flow.call_function"
            and function is not None
            and len(call_stack) < MAX_CALL_DEPTH
        ):
            # The function would have been called: its certain nodes too.
            inside = (*call_stack, (graph.id, node_id))
            for item in (function.entry, *self._after(function, function.entry)):
                if not item.startswith(LOOP_EXIT):
                    self._not_executed(function, item, inside, iteration)

    def _after(self, graph: Graph, node_id: str) -> tuple[str, ...]:
        """What certainly follows a node of a graph. Computed once for each graph of a run."""
        key = (graph.is_function, graph.id)
        if key not in self._certain:
            self._certain[key] = postdominators(graph, self._descriptors)
        return self._certain[key].get(node_id, ())

    # Node types ----------------------------------------------------------------------------

    def _type_of(self, type_id: str) -> _NodeType:
        if type_id not in self._types:
            self._types[type_id] = self._node_type(type_id)
        found = self._types[type_id]
        if found is None:
            raise NodeFailure(
                "node_not_supported", f"This program cannot run a node of type '{type_id}'."
            )
        return found

    def _node_type(self, type_id: str) -> _NodeType | None:
        descriptor = self._descriptors.get(type_id)
        run = self._implementations.get(type_id)
        if descriptor is None or run is None:
            return None
        execution = descriptor.get("exec")
        return _NodeType(
            pure=execution is None,
            exec_outputs=frozenset(execution["outputs"]) if execution is not None else frozenset(),
            inputs={
                pin["id"]: _DataInput(pin["type"], "default" in pin, pin.get("default"))
                for pin in descriptor["data_inputs"]
            },
            run=run,
        )

    # Data ----------------------------------------------------------------------------------

    def _read(self, frame: _Frame, source: PinReference, reader: "NodeContext") -> object:
        """The value of an output pin, for the node that `reader` runs."""
        node_id, pin = source
        node = frame.graph.nodes[node_id]
        self._check_fit(frame.graph.id, node)
        node_type = self._type_of(node.type)
        outputs: dict[str, object] | None
        if node_type.pure:
            if node_id not in reader.cache:
                outputs = self._evaluate(frame, node, node_type, reader)
            else:
                outputs = reader.cache[node_id]
                if outputs is None:
                    name = node_name(self._program, self._descriptors, node)
                    raise NodeFailure(
                        "data_cycle", f"The node '{name}' needs its own result to compute it."
                    )
        else:
            outputs = frame.outputs.get(node_id)
        if outputs is None or pin not in outputs:
            name = node_name(self._program, self._descriptors, node)
            raise NodeFailure(
                "output_not_set", f"The output '{pin}' of the node '{name}' has no value yet."
            )
        return outputs[pin]

    def _evaluate(
        self, frame: _Frame, node: Node, node_type: _NodeType, reader: "NodeContext"
    ) -> dict[str, object]:
        """Run a pure node. Its result is kept for the current execution of the reader."""
        cache = reader.cache
        cache[node.id] = None
        outputs: dict[str, object] = {}
        context = NodeContext(
            self, frame, node, node_type, reader.position, outputs, cache, reader.deadline
        )
        try:
            self._call(context)
        except BaseException:
            del cache[node.id]
            raise
        cache[node.id] = outputs
        return outputs

    def _scope(self, frame: _Frame, name: str) -> tuple[dict[str, object], Named] | None:
        """The values and the definition of a variable: of the function first, then of the
        test case."""
        if name in frame.graph.variables:
            return frame.variables, frame.graph.variables[name]
        if name in self._program.variables:
            return self._variables, self._program.variables[name]
        return None


class NodeContext:
    """What the implementation of a node type sees of the run, for one execution of a node."""

    def __init__(
        self,
        run: Interpreter,
        frame: _Frame,
        node: Node,
        node_type: _NodeType,
        position: Position,
        outputs: dict[str, object],
        cache: dict[str, dict[str, object] | None],
        deadline: float | None,
    ) -> None:
        self._run = run
        self._frame = frame
        self._node = node
        self._outputs = outputs
        self.node_type = node_type
        self.position = position
        # Results of the pure nodes read during this execution; None while one is computed.
        self.cache = cache
        # When the time of this execution ends, on the clock of the run.
        self.deadline = deadline

    @property
    def node_id(self) -> str:
        return self._node.id

    @property
    def graph_id(self) -> str:
        return self._frame.graph.id

    @property
    def config(self) -> JsonObject:
        return self._node.config

    @property
    def screenshot_id(self) -> str | None:
        """The id of the definition screenshot of the node, when it has one."""
        return self._node.screenshot_id

    def service[T](self, kind: type[T]) -> T:
        """The object of this class that the run was started with."""
        found = self._run._services.get(kind)
        if not isinstance(found, kind):
            raise NodeFailure("not_available", "This step cannot be used in this kind of run.")
        return found

    def setting[T](self, name: str, kind: type[T]) -> T:
        """A value of the config of the node, which must be of this Python type."""
        value = self._node.config.get(name)
        if not isinstance(value, kind):
            raise NodeFailure(
                "config_invalid", f"The setting '{name}' of the node is missing or not valid."
            )
        return value

    # Data ----------------------------------------------------------------------------------

    def input(self, pin: str, default: object = _REQUIRED, *, as_type: str | None = None) -> object:
        """The value of a data input: from its edge, else from the source the node names
        (literal, parameter, variable, template), else the default of the descriptor.

        When nothing gives a value, `default` is returned, or the node fails if there is
        none. The value is checked against the type of the pin in the descriptor; `as_type`
        gives the type of a pin that the descriptor does not list.
        """
        declared = self.node_type.inputs.get(pin)
        wanted = as_type if as_type is not None else declared.type if declared else None
        literal = False
        source = self._frame.graph.data_edges.get((self._node.id, pin))
        if source is not None:
            value = self._run._read(self._frame, source, self)
        elif pin in self._node.inputs:
            value, literal = self._from_source(self._node.inputs[pin])
        elif declared is not None and declared.has_default:
            value, literal = declared.default, True
        elif default is not _REQUIRED:
            return default
        else:
            raise NodeFailure("input_missing", f"The input '{pin}' has no value.")
        if wanted is None:
            return value
        try:
            return convert(value, wanted, literal=literal)
        except TypeMismatch as error:
            raise NodeFailure("type_mismatch", f"The input '{pin}': {error}.") from None

    def typed[T](self, pin: str, kind: type[T]) -> T:
        """The value of a data input, which must be of this Python type."""
        value = self.input(pin)
        if not isinstance(value, kind):
            raise NodeFailure("type_mismatch", f"The input '{pin}' has a value of the wrong type.")
        return value

    def set_output(self, pin: str, value: object) -> None:
        self._outputs[pin] = value

    def refresh(self) -> None:
        """Forget the results of the pure nodes, so that the next read of an input computes
        them again. A loop calls it before each test of its condition."""
        self.cache.clear()

    def _from_source(self, source: JsonObject) -> tuple[object, bool]:
        if "value" in source:
            return source["value"], True
        if isinstance(name := source.get("param"), str):
            return self.parameter(name), False
        if isinstance(name := source.get("var"), str):
            return self.variable(name), False
        if isinstance(template := source.get("expr"), str):
            try:
                return render(template, self._named), False
            except TypeMismatch as error:
                raise NodeFailure("type_mismatch", f"A place of the template: {error}.") from None
        raise NodeFailure("input_invalid", "An input of the node names no source of its value.")

    def _named(self, name: str) -> object:
        """A name of a template: a variable first, then a parameter."""
        if self._run._scope(self._frame, name) is not None:
            return self.variable(name)
        if name in self._run._parameters:
            return self._run._parameters[name]
        raise NodeFailure("unknown_name", f"There is no variable and no parameter named '{name}'.")

    # Variables and parameters --------------------------------------------------------------

    def variable(self, name: str) -> object:
        values, _ = self._variable_scope(name)
        if name not in values:
            raise NodeFailure("variable_not_set", f"The variable '{name}' has no value yet.")
        return values[name]

    def set_variable(self, name: str, value: object) -> object:
        """Give a value to a variable. Returns the value in the form of the variable type."""
        values, definition = self._variable_scope(name)
        try:
            stored = convert(value, definition.type)
        except TypeMismatch as error:
            raise NodeFailure("type_mismatch", f"The variable '{name}': {error}.") from None
        values[name] = stored
        self._run._observer.variable_changed(self.position, name, definition.type, stored)
        return stored

    @property
    def parameters(self) -> Mapping[str, object]:
        """The values of the parameters of the test case, read only. A secret is a
        `Secret`."""
        return MappingProxyType(self._run._parameters)

    def parameter(self, name: str) -> object:
        """The value of a parameter of the test case. A secret is a `Secret`."""
        if name not in self._run._parameters:
            raise NodeFailure("unknown_parameter", f"There is no parameter named '{name}'.")
        return self._run._parameters[name]

    def _variable_scope(self, name: str) -> tuple[dict[str, object], Named]:
        scope = self._run._scope(self._frame, name)
        if scope is None:
            raise NodeFailure("unknown_variable", f"There is no variable named '{name}'.")
        return scope

    # Flow ----------------------------------------------------------------------------------

    def is_connected(self, output: str) -> bool:
        """True when an execution output of the node has an edge."""
        return (self._node.id, output) in self._frame.graph.exec_edges

    def run_output(self, output: str, *, iteration: IterationKey | None = None) -> None:
        """Run the nodes after an execution output of this node, to the end of their flow,
        then come back.

        `iteration` is the key of one turn of a loop: it is part of the identity of every
        measure taken inside, and `flow.break_loop` is allowed there. A failure that nothing
        handles inside goes through this call as `UnhandledFailure`.
        """
        frame = self._frame
        target = frame.graph.exec_edges.get((self._node.id, output))
        if target is None:
            return
        if iteration is None:
            self._run._run_chain(frame, target)
            return
        before = frame.iteration
        frame.iteration = (*before, iteration)
        frame.loops.append(self._node.id)
        try:
            self._run._run_chain(frame, target)
        finally:
            frame.iteration = before
            frame.loops.pop()

    def attempt(self, output: str) -> NodeFailure | None:
        """As `run_output`, but a failure that nothing handles inside is given back and does
        not go up: the node takes it. `flow.try` runs its body this way."""
        self._frame.attempts += 1
        try:
            self.run_output(output)
        except UnhandledFailure as unhandled:
            return unhandled.failure
        finally:
            self._frame.attempts -= 1
        return None

    @property
    def in_loop(self) -> bool:
        return bool(self._frame.loops)

    @property
    def current_function(self) -> Graph | None:
        """The function this node is in; None in an event graph."""
        return self._frame.graph if self._frame.graph.is_function else None

    @property
    def arguments(self) -> Mapping[str, object]:
        """The values the current function was called with, by input id."""
        return self._frame.arguments

    def function(self, function_id: str) -> Graph:
        found = self._run._program.functions.get(function_id)
        if found is None:
            raise NodeFailure("unknown_function", f"There is no function '{function_id}'.")
        return found

    def call(self, function_id: str, arguments: Mapping[str, object]) -> dict[str, object]:
        """Run a function and give the values of its outputs. The time that is left to this
        node is the time budget of the whole call. A failure that the function does not
        handle becomes the failure of this node."""
        function = self.function(function_id)
        frame = self._frame
        if len(frame.call_stack) >= MAX_CALL_DEPTH:
            raise NodeFailure(
                "call_depth_exceeded", "Too many function calls are open inside each other."
            )
        callee = _Frame(
            function,
            call_stack=(*frame.call_stack, (frame.graph.id, self._node.id)),
            iteration=frame.iteration,
            arguments=dict(arguments),
            variables=_defaults(function.variables),
            deadline=self.deadline,
        )
        try:
            self._run._run_chain(callee, function.entry)
        except Return as returned:
            return returned.outputs
        except UnhandledFailure as unhandled:
            self._run._abandon(callee, unhandled.where)
            raise unhandled.failure from None
        except Interrupted as interrupted:
            self._run._abandon(callee, interrupted.where)
            interrupted.where = _stop_point(frame)
            raise
        return {}

    # Time ----------------------------------------------------------------------------------

    def remaining_ms(self) -> float | None:
        """The time this node may still wait: the least of its own timeout and of the budgets
        of the groups and of the function calls around it. None: no limit."""
        if self.deadline is None:
            return None
        return max(0.0, (self.deadline - self._run._clock()) * 1000)

    def sleep(self, milliseconds: float) -> None:
        """Wait. A stop or break request ends the wait at once; when the time of the node
        ends first, the node fails with a timeout."""
        remaining = self.remaining_ms()
        if remaining is not None and remaining < milliseconds:
            # A wait may end a moment before the clock says so. The time has to be really
            # over, or the next node would still find some time left in a shared budget.
            while remaining is not None and remaining > 0:
                self._run._wait(max(remaining, 1.0), self._frame)
                remaining = self.remaining_ms()
            raise NodeTimeout("timeout", "The step did not finish in its time.")
        self._run._wait(milliseconds, self._frame)

    def log(self, level: str, message: str) -> None:
        self._run._observer.log(self.position, level, message)

    def timed(self, duration_ms: float) -> None:
        """Say how long this node took on a clock of its own. A recorder of measures may
        use it in place of the time it took itself."""
        self._run._observer.node_timed(self.position, duration_ms)

    def attribute(self, name: str, value: str | float | bool) -> None:
        """Say something small about this node, for the report of the run."""
        self._run._observer.node_attribute(self.position, name, value)

    def unmeasured(self, duration_ms: float) -> None:
        """Say that the time that just went by, `duration_ms`, is not part of what this
        node measures. The time left to the node does not change."""
        self._run._observer.node_unmeasured(self.position, duration_ms)

    def detail(
        self,
        name: str,
        started_at: datetime,
        duration_ms: float,
        *,
        warning_ms: float | None = None,
        critical_ms: float | None = None,
    ) -> None:
        """Say that a named measure was taken inside this node, for the report of the run."""
        self._run._observer.node_detail(
            self.position, name, started_at, duration_ms, warning_ms, critical_ms
        )

    @property
    def detail_level(self) -> str:
        """How much this node collects about itself: the detail level of its measure, else
        the default of the test case. `none` when its measure is switched off."""
        measure = self._node.measure or {}
        if measure.get("enabled") is False:
            return "none"
        return str(
            measure.get("detail", self._run._program.measures.get("default_detail", "basic"))
        )


def _interruption(kind: str) -> NodeFailure:
    """A stop or break request, as the failure of what it ended."""
    return NodeFailure(f"{kind}_requested", "The run was ended on request.")


def _stop_point(frame: _Frame) -> StopPoint:
    return StopPoint(frame.at, frame.iteration, tuple(frame.loops))


def _earliest(first: float | None, second: float | None) -> float | None:
    if first is None or second is None:
        return first if second is None else second
    return min(first, second)


def _defaults(variables: Mapping[str, Named]) -> dict[str, object]:
    # A copy for each scope: a list that a node changes must not change the default.
    return {
        item.name: copy.deepcopy(item.default) for item in variables.values() if item.has_default
    }


def _parameter_values(
    program: Program,
    arguments: Mapping[str, object],
    secrets: Mapping[str, str],
    files: Mapping[str, str],
) -> dict[str, object]:
    unknown = sorted((arguments.keys() | secrets.keys() | files.keys()) - program.parameters.keys())
    if unknown:
        raise ProgramError(
            "unknown_argument", f"The test case has no parameter named {', '.join(unknown)}."
        )
    # A secret and a file come apart from the other values: each kind has its own way in.
    ways: dict[str, Mapping[str, object]] = {"secret": secrets, "file": files}
    values: dict[str, object] = {}
    for parameter in program.parameters.values():
        name, kind = parameter.name, parameter.type
        given = ways.get(kind, arguments)
        if kind in ways and name in arguments:
            raise ProgramError(
                "argument_invalid", f"The parameter '{name}' is a {kind} and must be given as one."
            )
        for other, way in ways.items():
            if other != kind and name in way:
                raise ProgramError("argument_invalid", f"The parameter '{name}' is not a {other}.")
        if name in given:
            try:
                # A node reads a file as the path of its copy.
                wanted = "string" if kind == "file" else kind
                values[name] = convert(given[name], wanted, literal=True)
            except TypeMismatch as error:
                raise ProgramError(
                    "argument_invalid", f"The parameter '{name}': {error}."
                ) from None
        elif parameter.has_default:
            values[name] = parameter.default
        else:
            raise ProgramError("argument_missing", f"The parameter '{name}' has no value.")
    return values
