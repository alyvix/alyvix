# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bring a test case of an older format, and nodes of an older version, to the current ones.

Migrations run in memory when a file is loaded. The file itself changes only when the test case
is saved.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from alyvix._native import ArchiveError

if TYPE_CHECKING:
    # Only the type stub of the native module has this name.
    from alyvix._native import ArchiveErrorKind

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]

# Brings `testcase.json` and `layout.json` (when there is one) from format n to n + 1, in place.
type FormatMigration = Callable[[JsonObject, JsonObject | None], None]


@dataclass(frozen=True)
class Gave:
    """What became of an output pin that is gone: the one value it always gave. An input that
    it fed takes this value as its own, so the test case does what it did."""

    value: JsonValue


# Brings one node from version v of its type to v + 1, in place. It may say what became of
# its output pins, by their old name: the name a pin has now (the edges that start at it
# follow), or what a pin that is gone always gave.
type NodeMigration = Callable[[JsonObject], Mapping[str, str | Gave] | None]


def _vision_object_2(node: JsonObject) -> Mapping[str, str | Gave]:
    """Version 2 of `vision.object` names the place of a component its area, whatever the
    type of the component is, and only a text sub has outputs for what was read: the text
    (`<id>_scraped`) and, in the mode extract, the value taken from it (`<id>_extracted`).
    Version 1 had one output `<id>_text` for every sub, empty for a sub that is no text and
    the extracted value in the mode extract."""
    renamed: dict[str, str | Gave] = {
        "main_rect": "main_area",
        "sub_rects": "sub_areas",
        "sub_texts": "sub_scraped",
    }
    config = node.get("config")
    components = config.get("components") if isinstance(config, dict) else None
    for sub in components[1:] if isinstance(components, list) else []:
        name = sub.get("id") if isinstance(sub, dict) else None
        if not isinstance(sub, dict) or not isinstance(name, str):
            continue
        renamed[f"{name}_rect"] = f"{name}_area"
        text = sub.get("text")
        if sub.get("type") != "text":
            renamed[f"{name}_text"] = Gave("")
        elif isinstance(text, dict) and text.get("mode") == "extract":
            renamed[f"{name}_text"] = f"{name}_extracted"
        else:
            renamed[f"{name}_text"] = f"{name}_scraped"
    return renamed


# FORMAT_MIGRATIONS[n - 1] brings format n to n + 1. Format 1 is the only format today.
FORMAT_MIGRATIONS: Sequence[FormatMigration] = ()
# NODE_MIGRATIONS[type][v - 1] brings a node of that type from version v to v + 1, so the
# newest version of a type is one more than the length of its chain: the version of its
# descriptor.
NODE_MIGRATIONS: Mapping[str, Sequence[NodeMigration]] = {"vision.object": (_vision_object_2,)}


def archive_error(kind: "ArchiveErrorKind", message: str) -> ArchiveError:
    """An `ArchiveError` raised by Python code, with its kind."""
    raised = ArchiveError(message)
    raised.kind = kind
    return raised


def migrate(
    logic: JsonObject,
    layout: JsonObject | None,
    found: int,
    *,
    format_migrations: Sequence[FormatMigration] = FORMAT_MIGRATIONS,
    node_migrations: Mapping[str, Sequence[NodeMigration]] = NODE_MIGRATIONS,
) -> None:
    """Bring the documents of a test case of format `found` to the newest format, then every
    node that has a migration chain to the newest version of its type. Both change in place.
    """
    # shortcut: the format of manifest.json is not raised here. The native reader takes only
    # manifests of format 1, so nothing older can arrive; when format 2 comes, alyvix-format
    # must read the older manifest and write the new number when it seals.
    newest = len(format_migrations) + 1
    if found > newest:
        raise archive_error(
            "newer_format",
            f"the test case has format {found} and this program reads up to format {newest}: "
            "a newer version of Alyvix is needed",
        )
    for version in range(found, newest):
        format_migrations[version - 1](logic, layout)
        for document in (logic, layout):
            if document is not None:
                document["format"] = version + 1
    for graph, node in _nodes(logic):
        node_type = node.get("type")
        chain = node_migrations.get(node_type) if isinstance(node_type, str) else None
        if not chain:
            # The version of a node without a migration is checked against its descriptor by
            # the graph validation.
            continue
        saved = node.get("version", 1)
        latest = len(chain) + 1
        if type(saved) is not int or saved < 1:
            raise archive_error(
                "invalid_entry", f'the node "{node.get("id")}" has no valid version'
            )
        if saved > latest:
            raise archive_error(
                "newer_format",
                f'the node "{node.get("id")}" has version {saved} of {node_type} and this '
                f"program knows up to version {latest}: a newer version of Alyvix is needed",
            )
        for step in chain[saved - 1 :]:
            renamed = step(node)
            if renamed:
                _follow(graph, node.get("id"), renamed)
        node["version"] = latest


def _nodes(logic: JsonObject) -> Iterator[tuple[JsonObject, JsonObject]]:
    """The nodes of every event graph and function, each with its graph. Parts with another
    shape are skipped: the graph validation reports them.
    """
    for graphs in (logic.get("graphs"), logic.get("functions")):
        if not isinstance(graphs, dict):
            continue
        for graph in graphs.values():
            nodes = graph.get("nodes") if isinstance(graph, dict) else None
            if isinstance(graph, dict) and isinstance(nodes, list):
                yield from ((graph, node) for node in nodes if isinstance(node, dict))


def _follow(graph: JsonObject, node_id: JsonValue, renamed: Mapping[str, str | Gave]) -> None:
    """Bring the edges that start at output pins of a node to the names the pins have now. An
    edge from a pin that is gone goes with it, and the input at its end keeps the value that
    the pin always gave."""
    edges = graph.get("edges")
    if not isinstance(edges, list):
        return
    kept: list[JsonValue] = []
    for edge in edges:
        start = edge.get("from") if isinstance(edge, dict) else None
        if isinstance(start, list) and len(start) == 2 and start[0] == node_id:
            became = renamed.get(start[1]) if isinstance(start[1], str) else None
            if isinstance(became, Gave):
                _give(graph, edge.get("to") if isinstance(edge, dict) else None, became.value)
                continue
            if became is not None:
                start[1] = became
        kept.append(edge)
    edges[:] = kept


def _give(graph: JsonObject, end: JsonValue, value: JsonValue) -> None:
    """Write a value as the own value of the input at the end of an edge. An end of another
    shape is left alone: the graph validation reports it."""
    if not isinstance(end, list) or len(end) != 2 or not isinstance(end[1], str):
        return
    nodes = graph.get("nodes")
    for node in nodes if isinstance(nodes, list) else []:
        if isinstance(node, dict) and node.get("id") == end[0]:
            inputs = node.setdefault("inputs", {})
            if isinstance(inputs, dict):
                inputs[end[1]] = {"value": value}
