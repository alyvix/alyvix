# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A test case in the form the interpreter runs: nodes by id and edges by pin.

`compile_testcase` reads `testcase.json` once. It checks only what the interpreter relies on;
the full validation of a graph (pin types, required inputs, config) is a separate step.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from alyvix.flow.errors import ProgramError
from alyvix.flow.values import TypeMismatch, convert
from alyvix.testcase.migrations import JsonObject

EVENT_GRAPHS = ("main", "fail", "exit")
_ENTRY_OF_EVENT = "flow.start"
_ENTRY_OF_FUNCTION = "flow.function_entry"
_CALL = "flow.call_function"
# The id that an editor gives a new node: its number is enough to tell the node apart.
_NUMBERED_ID = re.compile(r"n(\d+)")
# The two node types that only tidy the drawing: an edge goes through them unchanged.
_REROUTE_DATA = "flow.reroute"
_REROUTE_EXEC = "flow.reroute_exec"

type PinReference = tuple[str, str]


@dataclass(frozen=True)
class Pin:
    """A typed input or output of a function."""

    id: str
    type: str


@dataclass(frozen=True)
class Named:
    """A variable or a parameter. `default` is already a value of `type`."""

    name: str
    type: str
    has_default: bool
    default: object


@dataclass(frozen=True)
class Group:
    id: str
    name: str
    budget_ms: float | None
    # The measure settings as the file has them (`measureSettings` of the schema), or None.
    measure: Mapping[str, Any] | None
    # The groups that this one lies in, the outermost first: the last is its parent.
    outer: tuple["Group", ...] = ()


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    inputs: Mapping[str, JsonObject]
    config: JsonObject
    timeout_ms: float | None
    continue_on_failure: bool
    # The label the user gave to the node, and its measure settings, when the file has them.
    title: str | None = None
    measure: Mapping[str, Any] | None = None
    # The run screenshots of the node where they differ from the settings of the test case.
    screenshots: Mapping[str, bool] | None = None
    # The definition screenshot of the node: an id of `assets/screenshots/index.json`.
    screenshot_id: str | None = None


@dataclass(frozen=True)
class Graph:
    """An event graph or a function."""

    id: str
    is_function: bool
    entry: str
    nodes: Mapping[str, Node]
    # (node, execution output) -> the node that runs next.
    exec_edges: Mapping[PinReference, str]
    # (node, data input) -> the output it reads.
    data_edges: Mapping[PinReference, PinReference]
    # Node id -> the group it lies in: the innermost one.
    groups: Mapping[str, Group]
    inputs: tuple[Pin, ...] = ()
    outputs: tuple[Pin, ...] = ()
    variables: Mapping[str, Named] = field(default_factory=dict)
    # The name of a function, and the measure settings of the graph.
    name: str | None = None
    measure: Mapping[str, Any] | None = None

    def groups_around(self, node_id: str) -> tuple[Group, ...]:
        """The groups around a node, the outermost first; empty for a node in no group."""
        group = self.groups.get(node_id)
        return () if group is None else (*group.outer, group)


@dataclass(frozen=True)
class Program:
    parameters: Mapping[str, Named]
    variables: Mapping[str, Named]
    events: Mapping[str, Graph]
    functions: Mapping[str, Graph]
    # `settings.measures` of the test case: the defaults of every measure.
    measures: Mapping[str, Any] = field(default_factory=dict)
    # `settings.screenshots` of the test case: which run screenshots the nodes take.
    screenshots: Mapping[str, bool] = field(default_factory=dict)


def node_name(program: Program, descriptors: Mapping[str, Mapping[str, Any]], node: Node) -> str:
    """The name of a node, as a person reads it: its title. A node without a title gets the
    name of the function it calls, or the title of its type, with the number of its id (`n7`
    gives 7; another id is taken whole), so that two nodes of one type are told apart. The
    editor shows a node by the same rule."""
    if node.title:
        return node.title
    function = program.functions.get(str(node.config.get("function")))
    if node.type == _CALL and function is not None:
        base = function.name
    else:
        base = str(descriptors.get(node.type, {}).get("title", node.type))
    numbered = _NUMBERED_ID.fullmatch(node.id)
    return f"{base} {numbered[1] if numbered else node.id}"


def compile_testcase(logic: JsonObject) -> Program:
    """Build the program of a `testcase.json` document of the current format."""
    try:
        return _program(logic)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as error:
        # The document was not checked before it came here. A group that lies in itself is a
        # recursion without an end.
        raise ProgramError(
            "testcase_invalid", "The test case does not follow the format of its file."
        ) from error


def _program(logic: Mapping[str, Any]) -> Program:
    return Program(
        parameters=_named(logic["parameters"], "parameter"),
        variables=_named(logic["variables"], "variable"),
        events={name: _graph(name, logic["graphs"][name], None) for name in EVENT_GRAPHS},
        functions={name: _graph(name, body, body) for name, body in logic["functions"].items()},
        measures=logic["settings"]["measures"],
        screenshots=logic["settings"]["screenshots"],
    )


def _named(items: list[Mapping[str, Any]], what: str) -> dict[str, Named]:
    found: dict[str, Named] = {}
    for item in items:
        name, kind = item["name"], item["type"]
        if name in found:
            raise ProgramError(f"{what}_twice", f"The {what} '{name}' is defined twice.")
        has_default = "default" in item
        try:
            default = convert(item["default"], kind, literal=True) if has_default else None
        except TypeMismatch as error:
            raise ProgramError(
                f"{what}_default_invalid", f"The default of the {what} '{name}': {error}."
            ) from None
        found[name] = Named(name, kind, has_default, default)
    return found


def _graph(graph_id: str, body: Mapping[str, Any], function: Mapping[str, Any] | None) -> Graph:
    nodes: dict[str, Node] = {}
    for item in body["nodes"]:
        timeout = item.get("timeout_ms")
        node = Node(
            id=item["id"],
            type=item["type"],
            inputs=item.get("inputs", {}),
            config=item.get("config", {}),
            timeout_ms=None if timeout is None else float(timeout),
            continue_on_failure=item.get("on_failure") == "continue",
            title=item.get("title"),
            measure=item.get("measure"),
            screenshots=item.get("screenshots"),
            screenshot_id=item.get("screenshot_id"),
        )
        if node.id in nodes:
            raise ProgramError(
                "node_twice", f"The graph '{graph_id}' has two nodes with the id '{node.id}'."
            )
        nodes[node.id] = node

    entry_type = _ENTRY_OF_EVENT if function is None else _ENTRY_OF_FUNCTION
    entries = [node.id for node in nodes.values() if node.type == entry_type]
    if len(entries) != 1:
        raise ProgramError(
            "entry_not_single",
            f"The graph '{graph_id}' must have exactly one node of type {entry_type}.",
        )

    # Raw edges first, by the pin that can have only one of them.
    exec_raw: dict[PinReference, str] = {}
    data_raw: dict[PinReference, PinReference] = {}
    for edge in body["edges"]:
        source, target = _pin(edge["from"]), _pin(edge["to"])
        for node_id, _ in (source, target):
            if node_id not in nodes:
                raise ProgramError(
                    "edge_without_node",
                    f"An edge of the graph '{graph_id}' names the node '{node_id}', "
                    "which does not exist.",
                )
        if edge["kind"] == "exec":
            if exec_raw.setdefault(source, target[0]) != target[0]:
                raise ProgramError(
                    "exec_output_with_two_edges",
                    f"The execution output '{source[1]}' of the node '{source[0]}' "
                    "has more than one edge.",
                )
        elif data_raw.setdefault(target, source) != source:
            raise ProgramError(
                "data_input_with_two_edges",
                f"The input '{target[1]}' of the node '{target[0]}' has more than one edge.",
            )

    def next_node(target: str | None) -> str | None:
        seen: set[str] = set()
        while target is not None and nodes[target].type == _REROUTE_EXEC:
            if target in seen:
                return None
            seen.add(target)
            target = exec_raw.get((target, "then"))
        return target

    def source_of(source: PinReference | None) -> PinReference | None:
        seen: set[str] = set()
        while source is not None and nodes[source[0]].type == _REROUTE_DATA:
            if source[0] in seen:
                return None
            seen.add(source[0])
            source = data_raw.get((source[0], "value"))
        return source

    exec_edges = {pin: reached for pin, raw in exec_raw.items() if (reached := next_node(raw))}
    data_edges = {pin: found for pin, raw in data_raw.items() if (found := source_of(raw))}

    written = {item["id"]: item for item in body.get("groups", [])}
    made: dict[str, Group] = {}

    def group_of(group_id: str) -> Group:
        if group_id not in made:
            item = written[group_id]
            budget, parent = item.get("budget_ms"), item.get("parent")
            around = None if parent is None else group_of(parent)
            made[group_id] = Group(
                group_id,
                item["name"],
                None if budget is None else float(budget),
                item.get("measure"),
                () if around is None else (*around.outer, around),
            )
        return made[group_id]

    groups = {
        node_id: group_of(item["id"])
        for item in body.get("groups", [])
        for node_id in item["nodes"]
    }

    measure = body.get("measure")
    if function is None:
        return Graph(
            graph_id, False, entries[0], nodes, exec_edges, data_edges, groups, measure=measure
        )
    return Graph(
        graph_id,
        True,
        entries[0],
        nodes,
        exec_edges,
        data_edges,
        groups,
        inputs=tuple(Pin(pin["id"], pin["type"]) for pin in function["inputs"]),
        outputs=tuple(Pin(pin["id"], pin["type"]) for pin in function["outputs"]),
        variables=_named(function.get("variables", []), "variable"),
        name=function["name"],
        measure=measure,
    )


def _pin(reference: list[str]) -> PinReference:
    node_id, pin_id = reference
    return node_id, pin_id
