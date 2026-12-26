# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small test cases written in code, and a run of them that records what happened."""

import copy
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from specs import FIXTURES, load_json, node_descriptors, validator_for

from alyvix.flow import (
    Implementation,
    Interpreter,
    NodeContext,
    NodeFailure,
    Observer,
    Position,
    RunResult,
    compile_testcase,
)
from alyvix.nodes import builtin

_MINIMAL = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
_SCHEMA = validator_for("testcase.schema.json")
_EXEC = {"inputs": ["in"], "outputs": ["then", "on_failure"]}
_VERSIONS = {kind: descriptor["version"] for kind, descriptor in node_descriptors().items()}

# Node types that exist only here: they show what the interpreter did.
TEST_DESCRIPTORS: dict[str, dict[str, Any]] = {
    # Writes its value into the list of the run.
    "test.record": {
        "exec": _EXEC,
        "data_inputs": [{"id": "value", "type": "T", "optional": True}],
        "data_outputs": [],
    },
    # Writes its two values as a pair.
    "test.pair": {
        "exec": _EXEC,
        "data_inputs": [{"id": "a", "type": "T"}, {"id": "b", "type": "T"}],
        "data_outputs": [],
    },
    # Raises an error that is not a failure of a node.
    "test.boom": {"exec": _EXEC, "data_inputs": [], "data_outputs": []},
    # Asks the interpreter to stop or to break, as a host does.
    "test.request": {"exec": _EXEC, "data_inputs": [], "data_outputs": []},
    # Has no implementation.
    "test.unimplemented": {"exec": _EXEC, "data_inputs": [], "data_outputs": []},
    # Pure: how many times it was computed.
    "test.counter": {"data_inputs": [], "data_outputs": [{"id": "count", "type": "integer"}]},
    # Pure: the value of its config, as a pin of type any.
    "test.any": {"data_inputs": [], "data_outputs": [{"id": "value", "type": "any"}]},
    "test.add_one": {
        "data_inputs": [{"id": "value", "type": "integer"}],
        "data_outputs": [{"id": "result", "type": "integer"}],
    },
    "test.is_below": {
        "data_inputs": [{"id": "value", "type": "integer"}, {"id": "limit", "type": "integer"}],
        "data_outputs": [{"id": "result", "type": "boolean"}],
    },
}

DESCRIPTORS: dict[str, Mapping[str, Any]] = node_descriptors() | TEST_DESCRIPTORS
START = {"id": "start", "type": "flow.start"}


def node(node_id: str, kind: str, **fields: Any) -> dict[str, Any]:
    """A node. `inputs` may give plain values: each becomes a literal."""
    inputs = fields.pop("inputs", None)
    made: dict[str, Any] = {"id": node_id, "type": kind, **fields}
    # A node is of the newest version of its type; version 1 is not written.
    if _VERSIONS.get(kind, 1) != 1:
        made.setdefault("version", _VERSIONS[kind])
    if inputs is not None:
        made["inputs"] = {
            pin: value if isinstance(value, dict) else {"value": value}
            for pin, value in inputs.items()
        }
    return made


def graph(
    nodes: Iterable[dict[str, Any]], edges: Iterable[str] = (), **fields: Any
) -> dict[str, Any]:
    """A graph. `"a.then -> b"` is an execution edge, `"a.value => b.value"` a data edge."""
    parsed = []
    for edge in edges:
        kind, arrow = ("data", "=>") if "=>" in edge else ("exec", "->")
        source, target = (side.strip().split(".") for side in edge.split(arrow))
        parsed.append({"kind": kind, "from": source, "to": [*target, "in"][:2]})
    return {"nodes": list(nodes), "edges": parsed, **fields}


def function(
    nodes: Iterable[dict[str, Any]],
    edges: Iterable[str] = (),
    *,
    inputs: Mapping[str, str] | None = None,
    outputs: Mapping[str, str] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    pins = [
        [{"id": pin, "type": kind} for pin, kind in (side or {}).items()]
        for side in (inputs, outputs)
    ]
    return {"name": "A function", "inputs": pins[0], "outputs": pins[1], **graph(nodes, edges)} | (
        fields
    )


def document(
    main: dict[str, Any],
    *,
    fail: dict[str, Any] | None = None,
    exit_: dict[str, Any] | None = None,
    functions: dict[str, Any] | None = None,
    variables: Iterable[dict[str, Any]] = (),
    parameters: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """A `testcase.json` with these graphs and the settings of the smallest fixture."""
    made: dict[str, Any] = copy.deepcopy(_MINIMAL)
    made["graphs"] = {
        "main": main,
        "fail": fail if fail is not None else graph([START]),
        "exit": exit_ if exit_ is not None else graph([START]),
    }
    made["functions"] = functions or {}
    made["variables"] = list(variables)
    made["parameters"] = list(parameters)
    return made


@dataclass
class Outcome(Observer):
    """What a run did, in the order it did it."""

    result: RunResult = field(default_factory=RunResult)
    # Values written by test.record and test.pair nodes.
    seen: list[object] = field(default_factory=list)
    # "graph:node" of every node the flow reached.
    reached: list[str] = field(default_factory=list)
    positions: list[Position] = field(default_factory=list)
    # "graph:node" -> the failure reported when the node ended.
    failures: dict[str, NodeFailure] = field(default_factory=dict)
    # "graph:node" of the nodes whose failure was reported as handled.
    handled: list[str] = field(default_factory=list)
    # The nodes reported as not executed, in the order of the reports.
    skipped: list[Position] = field(default_factory=list)
    variables: list[tuple[str, str, object]] = field(default_factory=list)
    logs: list[tuple[str, str]] = field(default_factory=list)
    # How many times each test.counter node was computed.
    counts: dict[str, int] = field(default_factory=dict)
    interpreter: Interpreter | None = None

    def before_node(self, position: Position) -> None:
        self.reached.append(f"{position.graph}:{position.node}")
        self.positions.append(position)

    def after_node(
        self, position: Position, failure: NodeFailure | None, handled: bool
    ) -> Mapping[str, object] | None:
        if failure is not None:
            self.failures[f"{position.graph}:{position.node}"] = failure
            if handled:
                self.handled.append(f"{position.graph}:{position.node}")
        return None

    def not_executed(self, position: Position) -> None:
        self.skipped.append(position)

    def variable_changed(self, position: Position, name: str, kind: str, value: object) -> None:
        self.variables.append((name, kind, value))

    def log(self, position: Position, level: str, message: str) -> None:
        self.logs.append((level, message))

    def missed(self) -> list[str]:
        return [f"{position.graph}:{position.node}" for position in self.skipped]

    def codes(self) -> dict[str, str]:
        return {where: failure.code for where, failure in self.failures.items()}

    def implementations(self) -> dict[str, Implementation]:
        def record(ctx: NodeContext) -> str:
            self.seen.append(ctx.input("value", None))
            return "then"

        def pair(ctx: NodeContext) -> str:
            self.seen.append((ctx.input("a"), ctx.input("b")))
            return "then"

        def boom(ctx: NodeContext) -> str:
            raise RuntimeError("a detail that a user must not see")

        def request(ctx: NodeContext) -> str:
            assert self.interpreter is not None
            if ctx.config["kind"] == "stop":
                self.interpreter.request_stop()
            else:
                self.interpreter.request_break()
            return "then"

        def counter(ctx: NodeContext) -> None:
            self.counts[ctx.node_id] = self.counts.get(ctx.node_id, 0) + 1
            ctx.set_output("count", self.counts[ctx.node_id])

        def any_value(ctx: NodeContext) -> None:
            ctx.set_output("value", ctx.config["value"])

        def add_one(ctx: NodeContext) -> None:
            ctx.set_output("result", ctx.typed("value", int) + 1)

        def is_below(ctx: NodeContext) -> None:
            ctx.set_output("result", ctx.typed("value", int) < ctx.typed("limit", int))

        return builtin() | {
            "test.record": record,
            "test.pair": pair,
            "test.boom": boom,
            "test.request": request,
            "test.counter": counter,
            "test.any": any_value,
            "test.add_one": add_one,
            "test.is_below": is_below,
        }


def prepare(
    testcase: dict[str, Any],
    *,
    arguments: Mapping[str, object] | None = None,
    secrets: Mapping[str, str] | None = None,
) -> Outcome:
    """An interpreter for the test case, not started yet, with the record of its run."""
    # A test case of a test is a real one: it follows the schema of the file.
    _SCHEMA.validate(testcase)
    outcome = Outcome()
    outcome.interpreter = Interpreter(
        compile_testcase(testcase),
        DESCRIPTORS,
        outcome.implementations(),
        arguments=arguments,
        secrets=secrets,
        observer=outcome,
    )
    return outcome


def run(
    testcase: dict[str, Any],
    *,
    arguments: Mapping[str, object] | None = None,
    secrets: Mapping[str, str] | None = None,
) -> Outcome:
    outcome = prepare(testcase, arguments=arguments, secrets=secrets)
    assert outcome.interpreter is not None
    outcome.result = outcome.interpreter.run()
    return outcome
