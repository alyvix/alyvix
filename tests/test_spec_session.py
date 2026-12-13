# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The session protocol: every command and event has a schema; the example messages follow it."""

import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from specs import FIXTURES, SCHEMAS, load_json, node_descriptors, validator_for

PROTOCOL = "session-protocol.schema.json"
COMMANDS = (
    "initialize load convert save validate run debug pause resume step_over step_into step_out "
    "stop break set_breakpoints get_variables set_variable evaluate_pin record.start record.stop "
    "inspect.start inspect.stop inspect.pick inspect.test_locator inspect.outline "
    "screenshot.read report.picture report.artifact report.network capture.screenshot "
    "capture.report vision.test vision.suggest shutdown"
).split()
EVENTS = (
    "run.started span.started span.finished node.started node.finished value.changed log "
    "paused resumed screenshot.captured "
    "record.action record.finished inspect.candidates debug.attach run.finished"
).split()
ENVELOPES = {"request": "request", "response": "response", "event": "notification"}

MESSAGES: list[dict[str, Any]] = [
    json.loads(line)
    for line in (FIXTURES / "session" / "messages.jsonl").read_text(encoding="utf-8").splitlines()
]


def definition(name: str) -> Draft202012Validator:
    return validator_for(f"{PROTOCOL}#/$defs/{name}")


def test_every_command_and_event_has_its_schemas() -> None:
    definitions = set(load_json(SCHEMAS / PROTOCOL)["$defs"])
    expected = (
        {f"params:{command}" for command in COMMANDS}
        | {f"result:{command}" for command in COMMANDS}
        | {f"event:{event}" for event in EVENTS}
    )
    named = {name for name in definitions if name.split(":")[0] in ("params", "result", "event")}
    assert named == expected


@pytest.mark.parametrize(
    "entry", MESSAGES, ids=[f"{n}:{m['kind']}:{m['method']}" for n, m in enumerate(MESSAGES, 1)]
)
def test_example_message_follows_the_protocol(entry: dict[str, Any]) -> None:
    message = entry["message"]
    definition(ENVELOPES[entry["kind"]]).validate(message)

    if entry["kind"] == "request":
        assert message["method"] == entry["method"]
        definition(f"params:{entry['method']}").validate(message["params"])
    elif entry["kind"] == "event":
        assert message["method"] == entry["method"]
        definition(f"event:{entry['method']}").validate(message["params"])
    elif "result" in message:
        definition(f"result:{entry['method']}").validate(message["result"])


def test_examples_cover_every_command_and_event() -> None:
    requests = {entry["method"] for entry in MESSAGES if entry["kind"] == "request"}
    events = {entry["method"] for entry in MESSAGES if entry["kind"] == "event"}
    # Commands without parameters are shown once, by resume and stop; save is checked below.
    not_shown = {"save", "pause", "step_over", "step_into", "step_out", "break", "inspect.stop"}
    assert requests == set(COMMANDS) - not_shown
    assert events == set(EVENTS)


def test_load_result_carries_a_whole_test_case() -> None:
    folder = FIXTURES / "testcases" / "portal_login"
    result = {
        "kind": "testcase",
        "manifest": load_json(folder / "manifest.json"),
        "testcase": load_json(folder / "testcase.json"),
        "layout": load_json(folder / "layout.json"),
        "screenshots": load_json(folder / "assets" / "screenshots" / "index.json"),
        "code": {},
        "problems": [],
    }
    definition("result:load").validate(result)
    definition("params:save").validate(
        {
            "path": "portal_login.alyvix",
            "testcase": result["testcase"],
            "layout": result["layout"],
            "code": {"code/n7.py": "from alyvix import node\n"},
        }
    )


def test_recorded_node_matches_its_descriptor() -> None:
    recorded = next(m for m in MESSAGES if m["method"] == "record.action")["message"]["params"][
        "node"
    ]
    descriptor = node_descriptors()[recorded["type"]]
    assert set(recorded["inputs"]) <= {pin["id"] for pin in descriptor["data_inputs"]}


def test_vision_test_config_matches_the_vision_object_descriptor() -> None:
    config = next(m for m in MESSAGES if m["method"] == "vision.test")["message"]["params"][
        "config"
    ]
    Draft202012Validator(node_descriptors()["vision.object"]["config_schema"]).validate(config)


def test_a_secret_is_only_in_run_options() -> None:
    for entry in MESSAGES:
        text = json.dumps(entry["message"])
        if "not-a-real-password" in text:
            assert entry["method"] in ("run", "debug") and entry["kind"] == "request"
