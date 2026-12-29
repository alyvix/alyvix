# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The validation of a test case: every problem has its code and its place."""

import time
from pathlib import Path
from typing import Any

import pytest
from specs import FIXTURES, load_json, node_descriptors

from alyvix import testcase
from alyvix.cli import main
from alyvix.flow.validation import Issue, check, validate
from alyvix.testcase import capabilities

DESCRIPTORS = node_descriptors()

type Node = dict[str, Any]
type Edge = dict[str, Any]


def node(node_id: str, kind: str, **more: Any) -> Node:
    return {"id": node_id, "type": kind, **more}


def log(node_id: str, message: dict[str, Any]) -> Node:
    return node(node_id, "util.log", inputs={"message": message})


def data(source: str, target: str) -> Edge:
    """A data edge, written `node.pin` at both ends."""
    return {"kind": "data", "from": source.split("."), "to": target.split(".")}


def execution(source: str, target: str) -> Edge:
    return {"kind": "exec", "from": source.split("."), "to": target.split(".")}


def function(*nodes: Node, edges: tuple[Edge, ...] = (), **more: Any) -> dict[str, Any]:
    entry = node("entry", "flow.function_entry")
    return {"inputs": [], "outputs": [], "nodes": [entry, *nodes], "edges": list(edges), **more}


def case(*nodes: Node, edges: tuple[Edge, ...] = (), **more: Any) -> dict[str, Any]:
    """A test case with these nodes after the Start node of `main`."""
    return {
        "format": 1,
        "parameters": [],
        "variables": [],
        "graphs": {
            "main": {"nodes": [node("start", "flow.start"), *nodes], "edges": list(edges)},
            "fail": {"nodes": [node("f1", "flow.start")], "edges": []},
            "exit": {"nodes": [node("e1", "flow.start")], "edges": []},
        },
        "functions": {},
        **more,
    }


def found(testcase: dict[str, Any]) -> list[tuple[str | None, ...]]:
    """The issues of a test case as (code, graph, node, pin)."""
    return [
        (issue.code, issue.graph, issue.node, issue.pin)
        for issue in validate(testcase, DESCRIPTORS)
    ]


def grouped(*groups: list[str]) -> dict[str, Any]:
    testcase = case(log("a", {"value": "hello"}))
    testcase["graphs"]["main"]["groups"] = [
        {"id": f"g{index}", "name": f"Group {index}", "nodes": nodes}
        for index, nodes in enumerate(groups)
    ]
    return testcase


def nested(**parents: str | None) -> dict[str, Any]:
    """A test case with these groups, each with the group it lies in; the first holds the
    node `a`."""
    testcase = case(log("a", {"value": "hello"}))
    testcase["graphs"]["main"]["groups"] = [
        {"id": group, "name": f"Group {group}", "nodes": [] if index else ["a"]}
        | ({} if parent is None else {"parent": parent})
        for index, (group, parent) in enumerate(parents.items())
    ]
    return testcase


def one_id_twice() -> dict[str, Any]:
    testcase = grouped(["a"], [])
    testcase["graphs"]["main"]["groups"][1]["id"] = "g0"
    return testcase


def without_start() -> dict[str, Any]:
    testcase = case()
    testcase["graphs"]["main"]["nodes"] = []
    return testcase


TEXT = {"name": "text", "type": "string"}
COUNT = {"name": "count", "type": "integer"}
PASSWORD = {"name": "password", "type": "secret"}
LENGTH = node("length", "string.length", inputs={"text": {"value": "abc"}})
CALL_A = node("call", "flow.call_function", config={"function": "a"})
CALL_B = node("call", "flow.call_function", config={"function": "b"})

CASES: list[tuple[str, dict[str, Any], list[tuple[str | None, ...]]]] = [
    ("no problem", case(log("a", {"value": "hello"})), []),
    (
        "a function with the name of an event graph",
        case(functions={"main": function()}),
        [("function_id_reserved", "main", None, None)],
    ),
    (
        "two parameters with one name",
        case(parameters=[TEXT, TEXT]),
        [("parameter_twice", None, None, None)],
    ),
    (
        "two variables of a function with one name",
        case(functions={"a": function(variables=[TEXT, TEXT])}),
        [("variable_twice", "a", None, None)],
    ),
    (
        "a variable whose default is not of its type",
        case(variables=[{**COUNT, "default": "three"}]),
        [("variable_default_invalid", None, None, None)],
    ),
    (
        "a parameter whose default is not of its type",
        case(parameters=[{**COUNT, "default": 1.5}]),
        [("parameter_default_invalid", None, None, None)],
    ),
    (
        "two functions that call each other",
        case(functions={"a": function(CALL_B), "b": function(CALL_A)}),
        [("recursion", "a", None, None), ("recursion", "b", None, None)],
    ),
    (
        "a node type this program does not have",
        case(node("a", "nope.nothing")),
        [("node_type_unknown", "main", "a", None)],
    ),
    (
        "two nodes with one id",
        case(log("a", {"value": "one"}), log("a", {"value": "two"})),
        [("node_twice", "main", "a", None)],
    ),
    ("an event graph without Start", without_start(), [("entry_not_single", "main", None, None)]),
    (
        "a function without its entry",
        case(functions={"a": {"inputs": [], "outputs": [], "nodes": [], "edges": []}}),
        [("entry_not_single", "a", None, None)],
    ),
    (
        "a function entry in an event graph",
        case(node("a", "flow.function_entry")),
        [("entry_misplaced", "main", "a", None)],
    ),
    (
        "a Return node in an event graph",
        case(node("a", "flow.return")),
        [("return_in_event_graph", "main", "a", None)],
    ),
    (
        "a group with a node that is not there",
        grouped(["a", "ghost"]),
        [("group_node_unknown", "main", "ghost", None)],
    ),
    ("a node in two groups", grouped(["a"], ["a"]), [("node_in_two_groups", "main", "a", None)]),
    ("two groups with one id", one_id_twice(), [("group_twice", "main", None, None)]),
    ("groups in groups, in any order", nested(form="page", page="site", site=None), []),
    (
        "a group in a group that is not there",
        nested(form="page", page="ghost"),
        [("group_parent_unknown", "main", None, None)],
    ),
    (
        "a group that names itself",
        nested(form="form", page=None),
        [("group_in_itself", "main", None, None)],
    ),
    (
        "two groups that lie in each other, with a third in one of them",
        nested(form="page", page="site", site="page"),
        [("group_in_itself", "main", None, None)] * 2,
    ),
    (
        "a node saved with another version of its type",
        case({**log("a", {"value": "hello"}), "version": 9}),
        [("node_version_unknown", "main", "a", None)],
    ),
    (
        "a config that its schema refuses",
        case(node("a", "data.make_list", config={"count": "many"})),
        [("config_invalid", "main", "a", None)],
    ),
    (
        "a node without the settings its type needs: one problem names them all",
        case(node("a", "data.literal")),
        [("config_invalid", "main", "a", None)],
    ),
    (
        "a Get variable node whose variable does not exist",
        case(node("a", "data.get_variable", config={"variable": "ghost"})),
        [("variable_unknown", "main", "a", None)],
    ),
    (
        "a Get parameter node whose parameter does not exist",
        case(node("a", "data.get_parameter", config={"parameter": "ghost"})),
        [("parameter_unknown", "main", "a", None)],
    ),
    (
        "two pins of a node with one name",
        case(
            node(
                "a",
                "code.python",
                config={
                    "inputs": [],
                    "outputs": [{"id": "x", "type": "string"}, {"id": "x", "type": "string"}],
                },
            )
        ),
        [("pin_id_invalid", "main", "a", None)],
    ),
    (
        "continue after a failure on a node without a way on",
        case(node("a", "flow.fail", on_failure="continue", inputs={"message": {"value": "no"}})),
        [("continue_without_output", "main", "a", None)],
    ),
    (
        "a call of a function that is not there",
        case(node("a", "flow.call_function", config={"function": "ghost"})),
        [("function_unknown", "main", "a", None)],
    ),
    (
        "a value for an input that the node does not have",
        case(node("a", "util.log", inputs={"message": {"value": "m"}, "ghost": {"value": 1}})),
        [("input_unknown", "main", "a", "ghost")],
    ),
    (
        "a required input without a value",
        case(node("a", "util.log")),
        [("input_missing", "main", "a", "message")],
    ),
    (
        "a literal that is not of the type of its input",
        case(log("a", {"value": 7})),
        [("literal_invalid", "main", "a", "message")],
    ),
    (
        "a parameter that is not there",
        case(log("a", {"param": "ghost"})),
        [("parameter_unknown", "main", "a", "message")],
    ),
    (
        "a variable that is not there",
        case(log("a", {"var": "ghost"})),
        [("variable_unknown", "main", "a", "message")],
    ),
    (
        "a template with a name that is not there",
        case(log("a", {"expr": "${text} and ${ghost}"}), variables=[TEXT]),
        [("name_unknown", "main", "a", "message")],
    ),
    (
        "a variable of another type than its input",
        case(log("a", {"var": "count"}), variables=[COUNT]),
        [("input_type_mismatch", "main", "a", "message")],
    ),
    (
        "a secret parameter read as a text",
        case(log("a", {"param": "password"}), parameters=[PASSWORD]),
        [("input_type_mismatch", "main", "a", "message")],
    ),
    (
        "a template with a secret read as a text",
        case(log("a", {"expr": "It is ${password}"}), parameters=[PASSWORD]),
        [("input_type_mismatch", "main", "a", "message")],
    ),
    (
        "an edge to a pin that is not there",
        case(LENGTH, log("a", {"value": "m"}), edges=(data("length.length", "a.ghost"),)),
        [("edge_pin_unknown", "main", "a", "ghost")],
    ),
    (
        "an edge from a node that is not there",
        case(node("a", "util.log"), edges=(data("ghost.text", "a.message"),)),
        [("edge_pin_unknown", "main", "ghost", "text")],
    ),
    (
        "an execution edge to a data pin",
        case(node("a", "util.log"), edges=(execution("start.then", "a.message"),)),
        [("input_missing", "main", "a", "message"), ("edge_kind_mismatch", "main", "a", "message")],
    ),
    (
        "two edges from one execution output",
        case(
            log("a", {"value": "one"}),
            log("b", {"value": "two"}),
            edges=(execution("start.then", "a.in"), execution("start.then", "b.in")),
        ),
        [("pin_full", "main", "start", "then")],
    ),
    (
        "two sources for one data input",
        case(
            LENGTH,
            node("a", "string.length"),
            node("b", "string.format", inputs={"template": {"value": "x"}}),
            node("c", "string.format", inputs={"template": {"value": "x"}}),
            edges=(data("b.text", "a.text"), data("c.text", "a.text")),
        ),
        [("pin_full", "main", "a", "text")],
    ),
    (
        "an edge between two types that do not fit",
        case(LENGTH, node("a", "logic.not"), edges=(data("length.length", "a.value"),)),
        [("edge_type_mismatch", "main", "a", "value")],
    ),
    (
        "an edge that leaves the types a type variable may take",
        case(
            node("up", "string.format", inputs={"template": {"value": "x"}}),
            node("a", "math.add", inputs={"b": {"value": 1}}),
            edges=(data("up.text", "a.a"),),
        ),
        [("edge_type_mismatch", "main", "a", "a")],
    ),
    (
        "a literal that is not of the type the edges decide",
        case(
            LENGTH,
            node("a", "math.add", inputs={"b": {"value": 1.5}}),
            edges=(data("length.length", "a.a"),),
        ),
        [("literal_invalid", "main", "a", "b")],
    ),
    (
        "a literal that is not of a type its type variable may take",
        case(node("a", "math.add", inputs={"a": {"value": "one"}, "b": {"value": 1}})),
        [("literal_invalid", "main", "a", "a")],
    ),
    (
        "an edge that gives a type variable a type it may not take",
        case(
            node("a", "math.add", inputs={"a": {"value": 1}, "b": {"value": 1}}),
            node("b", "util.log"),
            edges=(data("a.result", "b.message"),),
        ),
        [("edge_type_mismatch", "main", "b", "message")],
    ),
    (
        "two pure nodes that read each other",
        case(
            node("a", "logic.not"),
            node("b", "logic.not"),
            edges=(data("a.result", "b.value"), data("b.result", "a.value")),
        ),
        [("data_circle", "main", "a", None), ("data_circle", "main", "b", None)],
    ),
    (
        "a variable of a function hides the one of the test case",
        case(
            log("a", {"var": "text"}),
            variables=[TEXT],
            functions={
                "f": function(
                    log("a", {"var": "text"}), variables=[{"name": "text", "type": "integer"}]
                )
            },
        ),
        [("input_type_mismatch", "f", "a", "message")],
    ),
    (
        "the places of a template need no value",
        case(node("a", "string.format", inputs={"template": {"value": "${one} and ${two}"}})),
        [],
    ),
    (
        "a secret goes into an input that takes secrets",
        case(
            node(
                "a",
                "web.fill",
                inputs={
                    "locator": {"value": {"strategy": "label", "name": "Password"}},
                    "value": {"expr": "${password}"},
                },
            ),
            parameters=[PASSWORD],
        ),
        [],
    ),
    (
        "a locator that does not follow its schema",
        case(
            node(
                "a",
                "web.click",
                inputs={"locator": {"value": {"strategy": "css", "selector": "#old-alias"}}},
            )
        ),
        [("literal_invalid", "main", "a", "locator")],
    ),
]


@pytest.mark.parametrize(
    ("testcase", "expected"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_a_problem_is_reported_with_its_code_and_place(
    testcase: dict[str, Any], expected: list[tuple[str | None, ...]]
) -> None:
    assert found(testcase) == expected


@pytest.mark.parametrize(("name", "needs"), [("minimal", []), ("portal_login", ["browser"])])
def test_the_fixtures_have_no_problem(name: str, needs: list[str]) -> None:
    testcase = load_json(FIXTURES / "testcases" / name / "testcase.json")
    assert validate(testcase, DESCRIPTORS) == []
    assert capabilities(testcase, DESCRIPTORS) == needs


def test_a_secret_is_named_in_the_message_of_a_refused_edge() -> None:
    testcase = case(
        node("secret", "data.get_parameter", config={"parameter": "password"}),
        node("a", "util.log"),
        edges=(data("secret.value", "a.message"),),
        parameters=[PASSWORD],
    )
    assert validate(testcase, DESCRIPTORS) == [
        Issue(
            "edge_type_mismatch",
            "A secret can become text only through the Reveal secret node.",
            "main",
            "a",
            "message",
        )
    ]


def test_the_message_of_a_refused_value_names_both_types() -> None:
    testcase = case(log("a", {"var": "count"}), variables=[COUNT])
    assert [issue.message for issue in validate(testcase, DESCRIPTORS)] == [
        "A value of type integer cannot go into an input of type string."
    ]


def test_the_message_names_the_types_a_limited_type_variable_may_take() -> None:
    testcase = case(
        node("a", "math.add", inputs={"a": {"var": "text"}, "b": {"value": "one"}}),
        variables=[TEXT],
    )
    assert [issue.message for issue in validate(testcase, DESCRIPTORS)] == [
        "A value of type string cannot go into an input of type integer or float or duration.",
        "The value of the input 'b' is not of its type, integer or float or duration.",
    ]


def test_the_message_about_a_group_in_a_group_names_the_group() -> None:
    def messages(**parents: str | None) -> list[str]:
        return [issue.message for issue in validate(nested(**parents), DESCRIPTORS)]

    assert messages(form="ghost") == [
        "The group 'Group form' lies in a group that is not in the graph."
    ]
    assert messages(form="page", page="form") == [
        f"The group 'Group {name}' lies in itself, directly or through another group."
        for name in ("form", "page")
    ]


def minimal() -> dict[str, Any]:
    document: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    return document


def test_the_full_check_reports_a_document_that_breaks_its_schema_once_for_each_place() -> None:
    document = minimal()
    document["variables"] = [{"name": "1st", "type": "integer"}, {"name": "ok"}]
    del document["graphs"]["exit"]
    assert [(issue.code, issue.message) for issue in check(document)] == [
        (
            "schema_invalid",
            "The test case is not written as its format asks: 'variables/0/name' is not "
            "written as it must be (the rule is ^[A-Za-z_][A-Za-z0-9_]*$).",
        ),
        (
            "schema_invalid",
            "The test case is not written as its format asks: 'variables/1' has no value "
            "for: type.",
        ),
        (
            "schema_invalid",
            "The test case is not written as its format asks: 'graphs' has no value for: exit.",
        ),
    ]
    assert [issue.code for issue in check([])] == ["schema_invalid"]


def test_the_full_check_goes_on_to_the_graphs_of_a_document_that_follows_its_schema() -> None:
    document = minimal()
    assert check(document) == []
    document["graphs"]["main"]["nodes"].append({"id": "a", "type": "util.log"})
    assert [(issue.code, issue.node, issue.pin) for issue in check(document)] == [
        ("input_missing", "a", "message")
    ]


def test_the_password_of_the_http_credentials_is_a_secret_parameter() -> None:
    document = minimal()
    document["settings"]["browser"]["http_credentials"] = {
        "username": "ada",
        "password_parameter": "password",
    }
    assert [(issue.code, issue.message) for issue in check(document)] == [
        (
            "setting_parameter_invalid",
            "The password of the HTTP credentials must be a secret parameter: 'password' is not "
            "one.",
        )
    ]
    document["parameters"] = [{"name": "password", "type": "string"}]
    assert [issue.code for issue in check(document)] == ["setting_parameter_invalid"]
    document["parameters"] = [PASSWORD]
    assert check(document) == []


def test_the_validate_command_says_that_a_test_case_can_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["validate", str(FIXTURES / "archives" / "minimal.alyvix")]) == 0
    assert capsys.readouterr().out == "The test case is valid.\n"
    assert main(["validate", str(FIXTURES / "archives" / "portal_login.alyvix")]) == 0
    assert capsys.readouterr().out == "The test case is valid. It needs: browser.\n"


@pytest.mark.parametrize(
    ("broken", "message"),
    [
        (
            node("a", "vision.object", config={"components": []}),
            'This vision node has nothing to look for yet: open its picture ("Draw on the '
            'picture" in its properties) and draw at least the main component.',
        ),
        (
            node("a", "vision.object"),
            'This vision node has nothing to look for yet: open its picture ("Draw on the '
            'picture" in its properties) and draw at least the main component.',
        ),
        (
            node("a", "data.make_list", config={"count": "many"}),
            "The setting 'count' must be a whole number.",
        ),
        (
            node("a", "data.make_list", config={"count": 2, "more": 1}),
            "The group of settings of the node has a value that is not known there: more.",
        ),
        (
            node("a", "data.literal"),
            "The node has no value for its settings: type, value. Give them in the properties "
            "of the node.",
        ),
        (
            node("a", "vision.find_image"),
            "The input 'template' has no value, and a value of type image cannot be written "
            "by hand: connect an output, a variable or a parameter of that type to it.",
        ),
        (
            log("a", {"value": "hello"})
            | {"inputs": {"message": {"value": "hello"}, "old": {"value": 1}}},
            "The node has a value for an input 'old', which its type does not have: the value "
            "is never read.",
        ),
    ],
)
def test_a_problem_says_what_is_wrong_and_what_to_do(broken: Node, message: str) -> None:
    assert message in [issue.message for issue in validate(case(broken), DESCRIPTORS)]


def test_the_validate_command_lists_the_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = minimal()
    document["graphs"]["main"]["nodes"].append({"id": "a", "type": "util.log"})
    document["graphs"]["fail"]["nodes"].append({"id": "b", "type": "nope.nothing"})
    path = tmp_path / "broken.alyvix"
    testcase.save(testcase.new(document), path)
    assert main(["validate", str(path)]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "main / a / message: The input 'message' has no value: write one in the node, or "
        "connect an edge, a variable or a parameter to it. [input_missing]",
        "fail / b: This program does not know the node type 'nope.nothing'. [node_type_unknown]",
        "Problems found: 2.",
    ]


def test_the_validate_command_refuses_a_file_it_cannot_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["validate", str(tmp_path / "missing.alyvix")]) == 2
    assert capsys.readouterr().err == "The file does not exist.\n"
    assert main(["validate", str(tmp_path)]) == 2
    assert capsys.readouterr().err == "The file could not be read.\n"
    report = FIXTURES / "archives" / "portal_login_timeout.report.alyvix"
    assert main(["validate", str(report)]) == 2
    assert capsys.readouterr() == (
        "",
        "The file cannot be used: this file is a report, not a test case.\n",
    )


def test_a_code_file_over_the_limit_is_not_parsed() -> None:
    from alyvix.flow.code import MAX_CODE_CHARACTERS, CodeInvalid, parse

    parse("0\n", "code/n1.py")
    with pytest.raises(CodeInvalid, match="larger than 2 MiB"):
        parse("0\n" * (MAX_CODE_CHARACTERS // 2 + 1), "code/n1.py")


def _chain(length: int) -> dict[str, Any]:
    """A test case whose main graph sets a variable `length` times, each time from two pure
    nodes: three nodes and three edges for each step."""
    nodes: list[Node] = [{"id": "start", "type": "flow.start"}]
    edges: list[dict[str, Any]] = []
    previous = "start"
    for number in range(length):
        step = f"n{number}"
        nodes += [
            {"id": f"{step}_get", "type": "data.get_variable", "config": {"variable": "count"}},
            {"id": f"{step}_add", "type": "math.add", "inputs": {"b": {"value": 1}}},
            {"id": step, "type": "data.set_variable", "config": {"variable": "count"}},
        ]
        edges += [
            {"kind": "exec", "from": [previous, "then"], "to": [step, "in"]},
            {"kind": "data", "from": [f"{step}_get", "value"], "to": [f"{step}_add", "a"]},
            {"kind": "data", "from": [f"{step}_add", "result"], "to": [step, "value"]},
        ]
        previous = step
    document: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    document["variables"] = [{"name": "count", "type": "integer", "default": 0}]
    document["graphs"]["main"] = {"nodes": nodes, "edges": edges}
    return document


def test_the_check_of_a_graph_takes_a_time_that_grows_with_its_size_not_with_its_square() -> None:
    descriptors = node_descriptors()

    def seconds(length: int) -> float:
        document = _chain(length)
        best = float("inf")
        for _ in range(3):
            started = time.perf_counter()
            assert validate(document, descriptors) == []
            best = min(best, time.perf_counter() - started)
        return best

    # Four times the nodes: about four times the time. A check that reads the whole graph for
    # each node takes sixteen times, which is minutes for a graph of some thousand nodes.
    assert seconds(1600) < 8 * seconds(400)
