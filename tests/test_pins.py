# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The pins of a node, against the fixture `alyvix/spec/fixtures/pins`."""

from typing import Any

import pytest
from specs import FIXTURES, load_json, node_descriptors

from alyvix.flow.pins import MAX_PINS_OF_RULE, NodePin, format_type, parse_type, pins_of

TESTCASE = load_json(FIXTURES / "pins" / "testcase.json")
EXPECTED = load_json(FIXTURES / "pins" / "expected.json")
DESCRIPTORS = node_descriptors()


def listed(node: dict[str, Any], function: dict[str, Any] | None) -> list[list[str]]:
    pins = pins_of(node, DESCRIPTORS[node["type"]], testcase=TESTCASE, function=function)
    return [
        [pin.side, pin.id] if pin.type is None else [pin.side, pin.id, pin.type] for pin in pins
    ]


def test_the_pins_of_every_node_of_the_fixture_are_the_expected_ones() -> None:
    found: dict[str, dict[str, Any]] = {"graphs": {}, "functions": {}}
    for kind in ("graphs", "functions"):
        for name, body in TESTCASE[kind].items():
            function = body if kind == "functions" else None
            found[kind][name] = {node["id"]: listed(node, function) for node in body["nodes"]}
    assert found == {kind: EXPECTED[kind] for kind in ("graphs", "functions")}


def test_without_the_test_case_only_the_rules_of_the_config_give_pins() -> None:
    switch = {"id": "s", "type": "flow.switch", "config": {"cases": ["a", "b"]}}
    with_config = pins_of(switch, DESCRIPTORS["flow.switch"])
    assert [pin.id for pin in with_config if pin.side == "exec_output"][-2:] == ["case_0", "case_1"]
    call = {"id": "c", "type": "flow.call_function", "config": {"function": "login"}}
    alone = pins_of(call, DESCRIPTORS["flow.call_function"])
    whole = pins_of(call, DESCRIPTORS["flow.call_function"], testcase=TESTCASE)
    assert len(alone) < len(whole)


def test_a_rule_gives_at_most_its_limit_of_pins() -> None:
    node = {"id": "n", "type": "data.make_list", "config": {"count": 10**9}}
    pins = pins_of(node, DESCRIPTORS["data.make_list"])
    assert sum(pin.side == "data_input" for pin in pins) == MAX_PINS_OF_RULE


def test_a_pin_with_a_bad_id_or_a_repeated_id_is_left_out() -> None:
    descriptor = {
        "exec": {"inputs": ["in"], "outputs": ["then"]},
        "data_inputs": [],
        "data_outputs": [],
        "dynamic_pins": [
            {"as": "exec_outputs", "from": "config_items", "config": "names", "id": "on_{item}"}
        ],
    }
    node = {"id": "n", "type": "x", "config": {"names": ["a", "a", "not valid", 7, "b"]}}
    assert pins_of(node, descriptor) == [
        NodePin("exec_input", "in"),
        NodePin("exec_output", "then"),
        NodePin("exec_output", "on_a"),
        NodePin("exec_output", "on_"),
        NodePin("exec_output", "on_b"),
    ]


def test_a_rule_gives_pins_only_for_the_items_that_hold_its_values() -> None:
    descriptor = {
        "data_inputs": [],
        "data_outputs": [],
        "dynamic_pins": [
            {
                "as": "data_outputs",
                "from": "config_items",
                "config": "parts",
                "where": {"type": "text", "shown": True, "text": {"mode": "extract"}},
                "id": "{id}_{index}",
                "type": "string",
            }
        ],
    }
    wanted = {"type": "text", "shown": True, "text": {"mode": "extract", "language": "eng"}}
    parts = [
        {"id": "a", **wanted},
        {"id": "b", **wanted, "type": "image"},
        {"id": "c", **wanted, "text": {"mode": "read"}},
        {"id": "d", "type": "text", "shown": True},
        # True is not 1, and a text is not an object.
        {"id": "e", **wanted, "shown": 1},
        {"id": "f", **wanted, "text": "extract"},
        "text",
        {"id": "g", **wanted},
    ]
    node = {"id": "n", "type": "x", "config": {"parts": parts}}
    # The index is the place in the whole list, also when items before give no pin.
    assert pins_of(node, descriptor) == [
        NodePin("data_output", "a_0", "string"),
        NodePin("data_output", "g_7", "string"),
    ]


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("integer", (None, "integer")),
        ("list<T>", ("list", "T")),
        ("map<string,float>", ("map", "float")),
        ("list<list<T>>", (None, "list<list<T>>")),
    ],
)
def test_a_type_is_a_container_and_an_element(text: str, parsed: tuple[str | None, str]) -> None:
    assert parse_type(text) == parsed
    assert format_type(*parsed) == text
