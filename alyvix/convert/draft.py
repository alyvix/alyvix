# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A test case while a converter writes it: the nodes and edges of its main graph, and the
execution outputs that wait for the next node."""

import copy
from dataclasses import dataclass, field
from typing import Any, Final

type Json = dict[str, Any]
# A pin of a node: the id of the node and the id of the pin.
type Pin = tuple[str, str]

_START: Final = "n1"
_EXIT_START: Final = "e1"


def _settings() -> Json:
    return {
        "browser": {
            "engine": "chromium",
            # The size that the browser library gives a page when a script names none:
            # the test case runs at the size the script ran at.
            "viewport": {"width": 1280, "height": 720},
            "device_scale_factor": 1,
            "locale": "en-US",
        },
        "screenshots": {"on_success": False, "on_failure": True, "definition": True},
        "artifacts": {
            "video": "on_failure",
            "network_log": "on_failure",
            "diagnostic_trace": "off",
        },
        "measures": {
            "default_detail": "basic",
            "timing_source": "browser",
            "declared_from_code": True,
        },
    }


@dataclass(frozen=True)
class Value:
    """What an input of a node reads: a source written in the node (`value`, `var`, `param`
    or `expr`), or the output pin of another node."""

    type: str
    source: Json | None = None
    pin: Pin | None = None

    @property
    def literal(self) -> bool:
        return self.source is not None and "value" in self.source


def literal(value: object, kind: str) -> Value:
    return Value(kind, {"value": value})


@dataclass
class Draft:
    """The test case that is written. `ends` are the execution outputs that the next step
    continues from: more than one after the two sides of a branch, none after the flow
    ended."""

    settings: Json = field(default_factory=_settings)
    parameters: list[Json] = field(default_factory=list)
    variables: list[Json] = field(default_factory=list)
    nodes: list[Json] = field(default_factory=lambda: [{"id": _START, "type": "flow.start"}])
    edges: list[Json] = field(default_factory=list)
    groups: list[Json] = field(default_factory=list)
    # The code files by their path in the archive (`code/n7.py`).
    code: dict[str, str] = field(default_factory=dict)
    ends: list[Pin] = field(default_factory=lambda: [(_START, "then")])
    # The Exit graph, for what a script does after its tests whatever happened: `switch`
    # goes on there, and back.
    exit_nodes: list[Json] = field(
        default_factory=lambda: [{"id": _EXIT_START, "type": "flow.start"}]
    )
    exit_edges: list[Json] = field(default_factory=list)
    in_exit: bool = False
    _other_ends: list[Pin] = field(default_factory=lambda: [(_EXIT_START, "then")])
    _made: int = 1

    def switch(self) -> None:
        """Go on in the other graph: from the main one to the Exit one, or back."""
        self.in_exit = not self.in_exit
        self.ends, self._other_ends = self._other_ends, self.ends

    def _edges(self) -> list[Json]:
        return self.exit_edges if self.in_exit else self.edges

    def node(self, node_type: str, config: Json | None = None) -> Json:
        """Add a node that no execution edge reaches yet."""
        self._made += 1
        made: Json = {"id": f"n{self._made}", "type": node_type}
        if config is not None:
            made["config"] = config
        (self.exit_nodes if self.in_exit else self.nodes).append(made)
        return made

    def step(self, node_type: str, config: Json | None = None, *, then: str = "then") -> Json:
        """Add a node that runs after everything before it, and go on from its output
        `then`."""
        made = self.node(node_type, config)
        for end in self.ends:
            self._edges().append({"kind": "exec", "from": list(end), "to": [made["id"], "in"]})
        self.ends = [(made["id"], then)]
        return made

    def feed(self, node: Json, pin: str, value: Value) -> None:
        """Give an input of a node its value."""
        if value.pin is not None:
            self._edges().append({"kind": "data", "from": list(value.pin), "to": [node["id"], pin]})
        else:
            node.setdefault("inputs", {})[pin] = value.source

    def variable_type(self, name: str) -> str | None:
        return next((item["type"] for item in self.variables if item["name"] == name), None)

    def snapshot(self) -> "Draft":
        """A copy to come back to when a statement cannot become nodes after all."""
        return copy.deepcopy(self)

    def document(self) -> Json:
        """`testcase.json` of the test case."""
        main: Json = {"nodes": self.nodes, "edges": self.edges}
        if self.groups:
            main["groups"] = self.groups
        return {
            "format": 1,
            "settings": self.settings,
            "parameters": self.parameters,
            "variables": self.variables,
            "graphs": {
                "main": main,
                "fail": {"nodes": [{"id": "f1", "type": "flow.start"}], "edges": []},
                "exit": {"nodes": self.exit_nodes, "edges": self.exit_edges},
            },
            "functions": {},
        }
