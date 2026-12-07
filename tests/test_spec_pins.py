# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The fixture `alyvix/spec/fixtures/pins`: a test case with every kind of pin that depends on
the test case, and the pins each of its nodes must have.

The expected pins were written by hand from the rules of `alyvix/spec/README.md`. Every program that
lists the pins of a node (the model of the editor, the graph validation of the runtime) is
tested against this file, so here only the two documents themselves are checked.
"""

import re
from typing import Any

from jsonschema import Draft202012Validator
from specs import FIXTURES, load_json, node_descriptors, schema_documents, validator_for

PINS = FIXTURES / "pins"
TESTCASE = load_json(PINS / "testcase.json")
EXPECTED = load_json(PINS / "expected.json")
DESCRIPTORS = node_descriptors()
SIDES = {"exec_input": 2, "exec_output": 2, "data_input": 3, "data_output": 3}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def graphs_of(document: dict[str, Any]) -> dict[tuple[str, str], Any]:
    return {
        (kind, name): graph
        for kind in ("graphs", "functions")
        for name, graph in document[kind].items()
    }


def test_the_test_case_follows_the_schemas() -> None:
    errors = [
        error.message for error in validator_for("testcase.schema.json").iter_errors(TESTCASE)
    ]
    assert errors == []
    for graph in graphs_of(TESTCASE).values():
        for node in graph["nodes"]:
            schema = DESCRIPTORS[node["type"]].get("config_schema")
            if schema is not None:
                Draft202012Validator(schema).validate(node.get("config", {}))


def test_every_kind_of_rule_and_binding_is_in_the_test_case() -> None:
    used = {node["type"] for graph in graphs_of(TESTCASE).values() for node in graph["nodes"]}
    for kind, key in (("dynamic_pins", "from"), ("type_bindings", "from")):
        in_catalog, in_fixture = set(), set()
        for node_type, descriptor in DESCRIPTORS.items():
            entries = descriptor.get(kind, [])
            values = {
                entry[key] for entry in (entries.values() if isinstance(entries, dict) else entries)
            }
            in_catalog |= values
            if node_type in used:
                in_fixture |= values
        assert in_fixture == in_catalog, kind


def test_the_expected_pins_name_every_node_once() -> None:
    pin_type = re.compile(
        schema_documents()["node-descriptor.schema.json"]["$defs"]["pinType"]["pattern"]
    )
    testcase, expected = graphs_of(TESTCASE), graphs_of(EXPECTED)
    assert set(expected) == set(testcase)
    for key, graph in testcase.items():
        assert list(expected[key]) == [node["id"] for node in graph["nodes"]], key
        for node_id, pins in expected[key].items():
            names = [(pin[0], pin[1]) for pin in pins]
            assert len(names) == len(set(names)), node_id
            order = [list(SIDES).index(pin[0]) for pin in pins]
            assert order == sorted(order), f"{node_id}: the sides are not in order"
            for pin in pins:
                assert len(pin) == SIDES[pin[0]], pin
                assert IDENTIFIER.fullmatch(pin[1]), pin
                if len(pin) == 3:
                    assert pin_type.fullmatch(pin[2]), pin
