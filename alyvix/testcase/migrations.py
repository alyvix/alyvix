# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bring a test case of an older format, and nodes of an older version, to the current ones.

Migrations run in memory when a file is loaded. The file itself changes only when the test case
is saved.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING

from alyvix._native import ArchiveError

if TYPE_CHECKING:
    # Only the type stub of the native module has this name.
    from alyvix._native import ArchiveErrorKind

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]

# Brings `testcase.json` and `layout.json` (when there is one) from format n to n + 1, in place.
type FormatMigration = Callable[[JsonObject, JsonObject | None], None]
# Brings one node from version v of its type to v + 1, in place.
type NodeMigration = Callable[[JsonObject], None]

# FORMAT_MIGRATIONS[n - 1] brings format n to n + 1. Format 1 is the only format today.
FORMAT_MIGRATIONS: Sequence[FormatMigration] = ()
# NODE_MIGRATIONS[type][v - 1] brings a node of that type from version v to v + 1, so the
# newest version of a type is one more than the length of its chain: the version of its
# descriptor. No node type has changed yet.
NODE_MIGRATIONS: Mapping[str, Sequence[NodeMigration]] = {}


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
    for node in _nodes(logic):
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
            step(node)
        node["version"] = latest


def _nodes(logic: JsonObject) -> Iterator[JsonObject]:
    """The nodes of every event graph and function. Parts with another shape are skipped: the
    graph validation reports them.
    """
    for graphs in (logic.get("graphs"), logic.get("functions")):
        if not isinstance(graphs, dict):
            continue
        for graph in graphs.values():
            nodes = graph.get("nodes") if isinstance(graph, dict) else None
            if isinstance(nodes, list):
                yield from (node for node in nodes if isinstance(node, dict))
