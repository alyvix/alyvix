# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small test cases of web nodes, run in a browser, with what their run recorded."""

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from flows import DESCRIPTORS, START, document, graph, node
from specs import validator_for

from alyvix.flow import Interpreter, RunResult, check, compile_testcase
from alyvix.nodes import builtin
from alyvix.perf import SpanRecorder
from alyvix.web import WebSession

_SPAN = validator_for("report.schema.json#/$defs/span")


def lit(value: object) -> dict[str, object]:
    """A literal input source, also for a value that is a map."""
    return {"value": value}


def css(selector: str) -> dict[str, object]:
    return lit({"strategy": "css", "value": selector})


def step(node_id: str, kind: str, **inputs: Any) -> dict[str, Any]:
    """A node whose inputs are input sources (see `lit`) or plain values."""
    return node(node_id, kind, inputs=inputs)


@dataclass
class Run:
    recorder: SpanRecorder
    # The values that reached the readers, in the order of the readers.
    seen: list[object]
    result: RunResult

    def span(self, node_id: str) -> dict[str, Any]:
        return next(
            span
            for span in self.recorder.spans
            if span["kind"] == "node" and span["ref"].get("node") == node_id
        )

    def details(self, node_id: str) -> list[dict[str, Any]]:
        """The detail spans inside the span of a node."""
        parent = self.span(node_id)["span_id"]
        return [
            span
            for span in self.recorder.spans
            if span["kind"] == "detail" and span["parent_span_id"] == parent
        ]

    def failure(self, node_id: str) -> tuple[str, str, str]:
        span = self.span(node_id)
        return span["status"], span["error_code"], span["error_message"]

    def ended(self) -> tuple[str | None, str | None]:
        """The failure that ended the run; for a node that is not measured, it has no span."""
        return self.result.error_code, self.result.error_message


def run(
    session: WebSession,
    steps: Iterable[dict[str, Any]],
    data: Iterable[str] = (),
    *,
    parameters: Iterable[dict[str, Any]] = (),
    secrets: Mapping[str, str] | None = None,
    default_detail: str = "basic",
    groups: Iterable[dict[str, Any]] = (),
    links: Iterable[str] = (),
) -> Run:
    """Run the steps one after the other. Each `"node.output => name"` of `data` adds a
    `util.set_output` node after the steps, which shows the value of the output as `name`.
    `default_detail` is the detail level of the test case; `groups` are the groups of the
    graph; `links` are data edges between the steps (`"a.path => b.file"`)."""
    order = [START, *steps]
    edges = list(links)
    names = []
    for number, edge in enumerate(data):
        source, name = (side.strip() for side in edge.split("=>"))
        order.append(step(f"show_{number}", "util.set_output", name=name))
        edges.append(f"{source} => show_{number}.value")
        names.append(name)
    edges.extend(f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(order))
    testcase = document(graph(order, edges, groups=list(groups)), parameters=parameters)
    testcase["settings"]["measures"]["default_detail"] = default_detail
    # A test case of these tests is valid.
    assert check(testcase) == []
    program = compile_testcase(testcase)
    recorder = SpanRecorder(program, DESCRIPTORS, name="case", secrets=(secrets or {}).values())
    result = Interpreter(
        program,
        DESCRIPTORS,
        builtin(),
        secrets=secrets,
        observer=recorder,
        services={SpanRecorder: recorder, WebSession: session},
    ).run()
    for span in recorder.spans:
        _SPAN.validate(span)
    return Run(recorder, [recorder.outputs.get(name) for name in names], result)


def goto(site: str, path: str, node_id: str = "open") -> dict[str, Any]:
    return step(node_id, "web.goto", url=site + path)


def script(node_id: str, expression: str) -> dict[str, Any]:
    return step(node_id, "web.evaluate", expression=expression)
