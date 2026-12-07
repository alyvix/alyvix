# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What would certainly have run: the post-dominators of the nodes of a graph.

A node Y post-dominates a node X when every way from X to the end of the graph goes through
Y. When a graph stops at X, the nodes that post-dominate X are the ones that would certainly
have run, so they are reported as "not executed"; a node in a branch, in the body of a loop or
behind an `on_failure` output is not one of them.

The ways through a graph are those of the interpreter:

- a node goes on to the targets of its execution outputs; an output without an edge ends the
  chain of the node;
- when a chain that started at an output of a `Sequence`, a loop or a `Try` ends, the flow
  goes back to that node: to the next output of the sequence, to the loop for its next turn,
  to `finally` of the try;
- a loop is left through its own exit (after the last turn, or by `Break loop`), then goes on
  from `completed`;
- a failure that a node handles (an edge on `on_failure`) is a way; a failure inside the body
  of a `Try` goes to `on_error`; a failure that nothing handles is not a way, because nothing
  would be certain then. `Fail` always fails, and `Return` ends the graph.

A node can be reached in more than one of these places (an edge may go from the body of a loop
to a node after it). The analysis does not tell the places apart: it takes all of them as
possible, which can only make fewer nodes certain.

shortcut: only the flow nodes of the catalog are known as nodes that run chains of their own;
a node type of a node pack that does the same is taken as a branch, so the nodes after its
outputs are not certain. When node packs exist, the descriptor must say it.
"""

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from alyvix.flow.program import Graph, Node

# The end of the graph, and the prefix of the exit of a loop: both are in the lists next to
# node ids, and neither can be a node id.
END = ""
LOOP_EXIT = "exit:"

_LOOPS = frozenset({"flow.for_each", "flow.for_range", "flow.while"})
_SEQUENCE, _TRY = "flow.sequence", "flow.try"
_RETURN, _BREAK, _FAIL = "flow.return", "flow.break_loop", "flow.fail"
# A rule of dynamic pins gives at most this many pins (spec/README.md).
_MAX_PINS = 256
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PLACE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# A chain of nodes that runs to its end and then goes back to the node that started it: the
# node and its execution output. The chain of the entry node has no such node.
type _Region = tuple[str, str]
_ROOT: _Region = ("", "")


def exec_outputs(descriptor: Mapping[str, Any], config: Mapping[str, Any]) -> list[str]:
    """The execution outputs of a node: those its descriptor lists, then those its rules of
    dynamic pins give for this config (spec/README.md, "Node descriptors")."""
    found: list[str] = list((descriptor.get("exec") or {}).get("outputs", []))
    for rule in descriptor.get("dynamic_pins", []):
        if rule["as"] != "exec_outputs" or "id" not in rule:
            continue
        value = config.get(rule.get("config", ""))
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        items: list[Any]
        first = 0
        if (
            rule["from"] == "config_count"
            and isinstance(value, int)
            and not isinstance(value, bool)
        ):
            items = [None] * min(max(value, 0), _MAX_PINS)
        elif rule["from"] == "config_items" and isinstance(value, list):
            first = rule.get("skip", 0)
            items = value[first : first + _MAX_PINS]
        else:
            continue
        for index, item in enumerate(items, first):
            pin = _fill(rule["id"], index, item)
            if _IDENTIFIER.fullmatch(pin) and pin not in found:
                found.append(pin)
    return found


def _fill(text: str, index: int, item: object) -> str:
    def place(match: re.Match[str]) -> str:
        name = match[1]
        if name == "index":
            return str(index)
        value = item if name == "item" else item.get(name) if isinstance(item, dict) else None
        return value if isinstance(value, str) else ""

    return _PLACE.sub(place, text)


def postdominators(
    graph: Graph, descriptors: Mapping[str, Mapping[str, Any]]
) -> dict[str, tuple[str, ...]]:
    """For each node of the graph that the flow can reach: what every way from it to the end
    of the graph goes through, in the order of the flow, without the node itself.

    An item is a node id, or `LOOP_EXIT` and the id of a loop: the place where that loop is
    left. A node that cannot reach the end of the graph (a circle of edges without a way out)
    has an empty list.
    """
    successors = _successors(graph, descriptors)

    # Only what can reach the end takes part.
    reaches = {END}
    changed = True
    while changed:
        changed = False
        for item, following in successors.items():
            if item not in reaches and following & reaches:
                reaches.add(item)
                changed = True

    # The standard iterative algorithm: start from "everything" and take away.
    everything = frozenset(reaches)
    sets = dict.fromkeys(reaches, everything)
    sets[END] = frozenset({END})
    changed = True
    while changed:
        changed = False
        for item in reaches - {END}:
            common = frozenset.intersection(*(sets[s] for s in successors[item] if s in reaches))
            if (found := common | {item}) != sets[item]:
                sets[item] = found
                changed = True

    def after(node_id: str) -> tuple[str, ...]:
        others = sets.get(node_id, frozenset()) - {node_id, END}
        # The nearer one is post-dominated by all the later ones: it has the larger set.
        return tuple(sorted(others, key=lambda item: -len(sets[item])))

    return {node_id: after(node_id) for node_id in graph.nodes if node_id in successors}


def _successors(graph: Graph, descriptors: Mapping[str, Mapping[str, Any]]) -> dict[str, set[str]]:
    """The ways of the flow: for each reachable node and each loop exit, what can come next."""
    nodes = graph.nodes
    outgoing: dict[str, dict[str, str]] = {node_id: {} for node_id in nodes}
    for (node_id, output), target in graph.exec_edges.items():
        outgoing[node_id][output] = target

    def chains(node: Node) -> list[str]:
        """The connected outputs of a node that start a chain of their own, in their order."""
        out = outgoing[node.id]
        if node.type == _SEQUENCE:
            descriptor = descriptors.get(node.type, {})
            return [pin for pin in exec_outputs(descriptor, node.config) if pin in out]
        if node.type in _LOOPS:
            return [pin for pin in ("body",) if pin in out]
        if node.type == _TRY:
            return [pin for pin in ("body", "on_error") if pin in out]
        return []

    def same_chain(node: Node) -> Iterable[str]:
        """The nodes where the chain of a node goes on."""
        out = outgoing[node.id]
        if node.type in _LOOPS:
            return [out[pin] for pin in ("completed", "on_failure") if pin in out]
        if node.type == _TRY:
            return [out[pin] for pin in ("finally",) if pin in out]
        if node.type in (_SEQUENCE, _RETURN, _BREAK, _FAIL):
            return []
        return out.values()

    # The nodes of each chain, from the chain of the entry node inwards.
    members: dict[_Region, set[str]] = {}

    def collect(region: _Region, start: str) -> None:
        found: set[str] = set()
        pending = [start]
        while pending:
            node_id = pending.pop()
            if node_id not in found:
                found.add(node_id)
                pending.extend(same_chain(nodes[node_id]))
        members[region] = found

    collect(_ROOT, graph.entry)
    pending = [_ROOT]
    while pending:
        for node_id in members[pending.pop()]:
            for output in chains(nodes[node_id]):
                if (node_id, output) not in members:
                    collect((node_id, output), outgoing[node_id][output])
                    pending.append((node_id, output))
    regions: dict[str, list[_Region]] = {}
    for region, inside in members.items():
        for node_id in inside:
            regions.setdefault(node_id, []).append(region)

    # The three questions below go from a chain outwards. `seen` stops a graph where a chain
    # holds the node that starts it.
    def around(
        node_id: str,
        seen: frozenset[_Region],
        ask: Callable[[_Region, frozenset[_Region]], set[str]],
    ) -> set[str]:
        found: set[str] = set()
        for region in regions[node_id]:
            if region not in seen:
                found |= ask(region, seen | {region})
        return found

    def after_chain(region: _Region, seen: frozenset[_Region]) -> set[str]:
        """Where the flow goes when the chain of a region ends."""
        if region == _ROOT:
            return {END}
        node_id, output = region
        node = nodes[node_id]
        if node.type in _LOOPS:
            return {node_id}
        if node.type == _SEQUENCE:
            later = chains(node)
            later = later[later.index(output) + 1 :]
            if later:
                return {outgoing[node_id][later[0]]}
            return around(node_id, seen, after_chain)
        return after_try(node_id, seen)

    def after_try(node_id: str, seen: frozenset[_Region]) -> set[str]:
        target = outgoing[node_id].get("finally")
        return {target} if target is not None else around(node_id, seen, after_chain)

    def after_failure(region: _Region, seen: frozenset[_Region]) -> set[str]:
        """Where a failure that nothing handles inside a region goes: to the try around it,
        else it ends the graph."""
        if region == _ROOT:
            return {END}
        node_id, output = region
        if nodes[node_id].type == _TRY and output == "body":
            target = outgoing[node_id].get("on_error")
            return {target} if target is not None else after_try(node_id, frozenset())
        return around(node_id, seen, after_failure)

    def loops_around(region: _Region, seen: frozenset[_Region]) -> set[str]:
        """The exits of the loops that a `Break loop` inside a region leaves."""
        if region == _ROOT:
            return set()
        node_id, _ = region
        if nodes[node_id].type in _LOOPS:
            return {LOOP_EXIT + node_id}
        return around(node_id, seen, loops_around)

    nothing: frozenset[_Region] = frozenset()
    successors: dict[str, set[str]] = {END: set()}
    for node_id in regions:
        node = nodes[node_id]
        out = outgoing[node_id]
        failure = around(node_id, nothing, after_failure)
        found: set[str]
        if node.type == _SEQUENCE:
            first = chains(node)
            found = {out[first[0]]} if first else around(node_id, nothing, after_chain)
        elif node.type in _LOOPS:
            found = {LOOP_EXIT + node_id} | {
                out[pin] for pin in ("body", "on_failure") if pin in out
            }
            successors[LOOP_EXIT + node_id] = (
                {out["completed"]} if "completed" in out else around(node_id, nothing, after_chain)
            )
        elif node.type == _TRY:
            found = {out["body"]} if "body" in out else after_try(node_id, nothing)
        elif node.type == _RETURN:
            found = {END}
        elif node.type == _BREAK:
            found = around(node_id, nothing, loops_around) or failure
        elif node.type == _FAIL:
            found = set(failure)
        else:
            found = set(out.values())
            descriptor = descriptors.get(node.type)
            normal = [
                pin
                for pin in (exec_outputs(descriptor, node.config) if descriptor else [])
                if pin != "on_failure"
            ]
            # An output without an edge, or a node type that is not known: the chain may end.
            if not normal or any(pin not in out for pin in normal):
                found |= around(node_id, nothing, after_chain)
        if "on_failure" not in out:
            # A failure of the node goes to the try around it, when there is one.
            found |= failure - {END}
        successors[node_id] = found
    return successors
