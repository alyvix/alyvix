# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The node descriptors of `alyvix/spec/nodes`: valid, complete for version 1, and used by the
fixtures."""

import re
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from specs import FIXTURES, NODES, load_json, node_descriptors, validator_for

# The node types the first release must have, by category file.
V1_CATALOG: dict[str, set[str]] = {
    "web": {
        "web." + name
        for name in (
            "goto expect_url click dblclick hover fill type press check uncheck select wait_for "
            "assert_visible assert_text assert_value assert_checked assert_snapshot reload back "
            "forward get_text get_value get_attribute count screenshot upload_file download "
            "evaluate new_page switch_page close_page close_browser set_viewport emulate dialog "
            "drag_and_drop scroll focus request totp "
            # The rest of what the browser library can do.
            "assert_state assert_count assert_property assert_js_property assert_values "
            "assert_page get_state get_html get_page get_box get_texts tap clear blur "
            "select_text dispatch_event set_checked drop key insert_text mouse wait_for_load "
            "wait_for_function wait_for_request wait_for_message wait_for_event get_cookies "
            "add_cookie clear_cookies save_storage_state load_storage_state get_storage "
            "set_storage clear_storage set_geolocation set_permissions set_offline set_headers "
            "emulate_media route unroute route_from_har route_web_socket add_script add_style "
            "set_content pdf clock handle_overlay"
        ).split()
    },
    "vision": {
        "vision." + name
        for name in (
            "object find_image find_rectangles read_text click_at move_to drag type_keys"
        ).split()
    },
    "flow": {
        "flow." + name
        for name in (
            "start function_entry return call_function if switch sequence for_each for_range "
            "while break_loop try fail delay comment reroute reroute_exec"
        ).split()
    },
    "data": set(
        (
            "data.get_variable data.set_variable data.get_parameter data.literal data.make_list "
            "data.make_map list.get list.append list.length map.get map.keys string.format "
            "string.concat string.replace string.split string.regex_match string.regex_extract "
            "string.length math.add math.sub math.mul math.div math.mod math.round math.min "
            "math.max compare.eq compare.ne compare.lt compare.le compare.gt compare.ge logic.and "
            "logic.or logic.not convert.to_string convert.to_integer convert.to_float "
            "convert.to_boolean json.parse json.get time.now time.format random.integer "
            "random.string"
        ).split()
    ),
    "perf": {
        "perf." + name for name in "scope_begin scope_end get_measure assert watch_request".split()
    },
    "code": {"code.python", "code.script"},
    "util": {"util.log", "util.set_output", "util.reveal_secret"},
}

DESCRIPTORS = node_descriptors()
TYPE_VARIABLE = re.compile(r"\b[A-Z]\b")


def test_catalog_of_version_1_is_complete() -> None:
    for category, expected in V1_CATALOG.items():
        document = load_json(NODES / f"{category}.json")
        assert document["category"] == category
        assert {node["id"] for node in document["nodes"]} == expected
    assert {path.stem for path in NODES.glob("*.json")} == set(V1_CATALOG)


@pytest.mark.parametrize("category", sorted(V1_CATALOG))
def test_descriptor_file_follows_the_schema(category: str) -> None:
    document = load_json(NODES / f"{category}.json")
    validator = validator_for("node-descriptor.schema.json")
    errors = [
        f"{'/'.join(map(str, error.path))}: {error.message}"
        for error in validator.iter_errors(document)
    ]
    assert errors == []


@pytest.mark.parametrize("node_type", sorted(DESCRIPTORS))
def test_descriptor_is_consistent(node_type: str) -> None:
    descriptor = DESCRIPTORS[node_type]
    for side in ("data_inputs", "data_outputs"):
        ids = [pin["id"] for pin in descriptor[side]]
        assert len(ids) == len(set(ids)), f"{side} has two pins with the same id"

    for pin in descriptor["data_inputs"]:
        if "values" in pin and "default" in pin:
            assert pin["default"] in pin["values"], pin["id"]

    used = {
        variable
        for side in ("data_inputs", "data_outputs")
        for pin in descriptor[side]
        for variable in TYPE_VARIABLE.findall(pin["type"])
    }
    assert set(descriptor.get("type_variables", {})) <= used

    if "config_schema" in descriptor:
        Draft202012Validator.check_schema(descriptor["config_schema"])

    # A rule or a binding that names a config property or an input must name one that exists.
    config_properties = descriptor.get("config_schema", {}).get("properties", {})
    for rule in descriptor.get("dynamic_pins", []):
        if "config" in rule:
            assert rule["config"] in config_properties, rule
        if "input" in rule:
            assert rule["input"] in {pin["id"] for pin in descriptor["data_inputs"]}, rule
    for variable, binding in descriptor.get("type_bindings", {}).items():
        assert variable in used
        assert binding["config"] in config_properties, binding

    exec_pins = descriptor.get("exec")
    if descriptor.get("timeout") or descriptor.get("measurable"):
        assert exec_pins is not None, "a pure node cannot wait or be measured"


def fixture_nodes() -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    for folder in sorted((FIXTURES / "testcases").iterdir()):
        testcase = load_json(folder / "testcase.json")
        graphs = {**testcase["graphs"], **testcase["functions"]}
        for graph_id, graph in graphs.items():
            found.extend(
                (f"{folder.name}/{graph_id}/{node['id']}", node) for node in graph["nodes"]
            )
    return found


FIXTURE_NODES = fixture_nodes()


@pytest.mark.parametrize("node", [n[1] for n in FIXTURE_NODES], ids=[n[0] for n in FIXTURE_NODES])
def test_fixture_node_matches_its_descriptor(node: dict[str, Any]) -> None:
    descriptor = DESCRIPTORS[node["type"]]
    if "dynamic_pins" not in descriptor:
        known = {pin["id"] for pin in descriptor["data_inputs"]}
        assert set(node.get("inputs", {})) <= known
    if "measure" in node:
        assert descriptor.get("measurable") is True
    if "timeout_ms" in node:
        assert descriptor.get("timeout") is True
    if "screenshot_id" in node:
        assert descriptor.get("screenshot") is True
    if "config" in node:
        assert "config_schema" in descriptor
        Draft202012Validator(descriptor["config_schema"]).validate(node["config"])
    else:
        assert not descriptor.get("config_schema", {}).get("required")
