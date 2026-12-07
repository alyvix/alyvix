# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small test cases with code nodes, run as `alyvix run` runs them, with what they sent."""

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from flows import START, document, graph
from specs import validator_for

from alyvix import testcase
from alyvix.session import Outcome, Run, RunOptions, new_run_id

_SPAN = validator_for("report.schema.json#/$defs/span")


@dataclass
class CodeRun:
    outcome: Outcome
    events: list[tuple[str, dict[str, Any]]]

    @property
    def spans(self) -> list[dict[str, Any]]:
        """The finished spans, in the order of their numbers."""
        found = [record for event, record in self.events if event == "span.finished"]
        return sorted(found, key=lambda span: span["span_id"])

    def span(self, name: str) -> dict[str, Any]:
        return next(span for span in self.spans if span["name"] == name)

    def details(self) -> list[tuple[str, str, str]]:
        """Each detail span as (name, status, name of its parent)."""
        names = {span["span_id"]: span["name"] for span in self.spans}
        return [
            (span["name"], span["status"], names[span["parent_span_id"]])
            for span in self.spans
            if span["kind"] == "detail"
        ]

    def outputs(self) -> dict[str, object]:
        return {
            record["name"]: record["value"]
            for event, record in self.events
            if event == "value.changed" and record["kind"] == "output"
        }

    def logs(self) -> list[str]:
        return [
            record["message"]
            for event, record in self.events
            if event == "log" and record["source"] == "user"
        ]


def code_case(
    steps: Iterable[dict[str, Any]],
    code: Mapping[str, str],
    data: Iterable[str] = (),
    **fields: Any,
) -> testcase.Testcase:
    """A test case whose main graph runs the steps one after the other, with its code files.
    `data` holds data edges such as `"order.total => show.value"`; `fields` go to the
    document (`parameters`, `variables`)."""
    order = [START, *steps]
    edges = [f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(order)]
    made = testcase.new(document(graph(order, [*edges, *data]), **fields))
    for path, text in code.items():
        made.archive.insert(path, text.encode())
    return made


def run_code(case: testcase.Testcase, **options: Any) -> CodeRun:
    """Run a test case as `alyvix run` does, with every event it sent."""
    events: list[tuple[str, dict[str, Any]]] = []
    run = Run(
        case,
        RunOptions(testcase_name="case", **options),
        new_run_id(),
        lambda event, record: events.append((event, record)),
    )
    made = CodeRun(run.execute(), events)
    for span in made.spans:
        _SPAN.validate(span)
    return made


def python(node_id: str, values: Mapping[str, Any] | None = None, **config: Any) -> dict[str, Any]:
    """A `code.python` node with literal `values` for its inputs; `config` gives its
    `inputs` and `outputs` pins."""
    made: dict[str, Any] = {
        "id": node_id,
        "type": "code.python",
        "config": {"inputs": [], "outputs": [], **config},
    }
    if values:
        made["inputs"] = {pin: {"value": value} for pin, value in values.items()}
    return made
