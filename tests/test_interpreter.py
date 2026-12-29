# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The interpreter of `alyvix.flow` and the flow nodes, on small test cases written here."""

import itertools
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from flows import DESCRIPTORS, START, Outcome, document, function, graph, node, prepare, run
from specs import FIXTURES, load_json

from alyvix.flow import (
    Interpreter,
    NodeContext,
    NodeFailure,
    Position,
    ProgramError,
    Secret,
    compile_testcase,
)

RECORD_EXIT = graph(
    [START, node("x", "test.record", inputs={"value": "exit"})], ["start.then -> x"]
)
RECORD_FAIL = graph(
    [START, node("f", "test.record", inputs={"value": "fail"})], ["start.then -> f"]
)


def record(node_id: str, value: object = None, **fields: Any) -> dict[str, Any]:
    return node(node_id, "test.record", inputs={"value": node_id if value is None else value}) | (
        fields
    )


def fail(node_id: str, **fields: Any) -> dict[str, Any]:
    return node(node_id, "flow.fail", inputs={"message": "It broke.", "code": "broken"}, **fields)


# Order of execution ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["minimal"])
def test_a_fixture_without_actions_runs(name: str) -> None:
    outcome = run(load_json(FIXTURES / "testcases" / name / "testcase.json"))
    assert outcome.result.ok
    assert outcome.reached == ["main:n1", "exit:e1"]


def test_nodes_run_in_the_order_of_the_execution_edges_and_exit_runs_last() -> None:
    main = graph([START, record("a"), record("b")], ["start.then -> a", "a.then -> b"])
    outcome = run(document(main, fail=RECORD_FAIL, exit_=RECORD_EXIT))
    assert outcome.result.ok
    assert outcome.seen == ["a", "b", "exit"]


def test_an_execution_edge_can_go_back_to_a_node_that_already_ran() -> None:
    main = graph(
        [
            START,
            node("get", "data.get_variable", config={"variable": "i"}),
            node("next", "test.add_one"),
            node("set", "data.set_variable", config={"variable": "i"}),
            node("below", "test.is_below", inputs={"limit": 3}),
            node("again", "flow.if"),
        ],
        [
            "start.then -> set",
            "get.value => next.value",
            "next.result => set.value",
            "set.then -> again",
            "set.value => below.value",
            "below.result => again.condition",
            "again.true -> set",
        ],
    )
    outcome = run(document(main, variables=[{"name": "i", "type": "integer", "default": 0}]))
    assert outcome.result.ok
    assert [value for _, _, value in outcome.variables] == [1, 2, 3]


def test_an_edge_goes_through_reroute_nodes() -> None:
    main = graph(
        [
            START,
            node("r1", "flow.reroute_exec"),
            node("r2", "flow.reroute_exec"),
            node("d1", "flow.reroute"),
            node("d2", "flow.reroute"),
            node("source", "test.any", config={"value": "through"}),
            node("a", "test.record"),
            node("dangling", "flow.reroute"),
            node("b", "test.record", inputs={"value": "own"}),
        ],
        [
            "start.then -> r1",
            "r1.then -> r2",
            "r2.then -> a",
            "source.value => d1.value",
            "d1.value => d2.value",
            "d2.value => a.value",
            "a.then -> b",
            "dangling.value => b.value",
        ],
    )
    outcome = run(document(main))
    assert outcome.seen == ["through", "own"]
    assert outcome.reached == ["main:start", "main:a", "main:b", "exit:start"]


# Data --------------------------------------------------------------------------------------


def test_an_input_reads_a_literal_a_parameter_a_variable_a_template_or_an_edge() -> None:
    main = graph(
        [
            START,
            record("literal", [1, "two"]),
            record("parameter", {"param": "user"}),
            record("variable", {"var": "count"}),
            record("template", {"expr": "${user} has ${count} of ${limit}, ${ no } $${user}"}),
            node("set", "data.set_variable", config={"variable": "count"}, inputs={"value": 5}),
            node("edge", "test.record"),
            node("nothing", "test.record"),
        ],
        [
            "start.then -> literal",
            "literal.then -> parameter",
            "parameter.then -> variable",
            "variable.then -> template",
            "template.then -> set",
            "set.then -> edge",
            "set.value => edge.value",
            "edge.then -> nothing",
        ],
    )
    testcase = document(
        main,
        variables=[{"name": "count", "type": "integer", "default": 2}],
        parameters=[
            {"name": "user", "type": "string", "default": "bot"},
            {"name": "limit", "type": "float", "default": 1},
        ],
    )
    outcome = run(testcase, arguments={"user": "ada"})
    assert outcome.seen == [[1, "two"], "ada", 2, "ada has 2 of 1.0, ${ no } $ada", 5, None]


def test_the_default_of_the_descriptor_is_used_when_nothing_gives_a_value() -> None:
    # `start` of flow.for_range has the default 0 and `step` the default 1.
    main = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 2}), node("body", "test.record")],
        ["start.then -> loop", "loop.body -> body", "loop.index => body.value"],
    )
    assert run(document(main)).seen == [0, 1]


def test_a_required_input_without_a_value_is_a_failure() -> None:
    main = graph([START, node("loop", "flow.for_range")], ["start.then -> loop"])
    outcome = run(document(main))
    assert outcome.result.error_code == "input_missing"
    assert "'end'" in str(outcome.result.error_message)


def test_a_pure_node_is_computed_once_for_each_execution_of_its_reader() -> None:
    main = graph(
        [START, node("counter", "test.counter"), node("p1", "test.pair"), node("p2", "test.pair")],
        [
            "start.then -> p1",
            "p1.then -> p2",
            "counter.count => p1.a",
            "counter.count => p1.b",
            "counter.count => p2.a",
            "counter.count => p2.b",
        ],
    )
    assert run(document(main)).seen == [(1, 1), (2, 2)]


def test_pure_nodes_that_need_each_other_are_a_failure() -> None:
    main = graph(
        [START, node("a", "test.add_one"), node("b", "test.add_one"), node("r", "test.record")],
        ["start.then -> r", "a.result => b.value", "b.result => a.value", "a.result => r.value"],
    )
    result = run(document(main)).result
    assert result.error_code == "data_cycle"
    # The sentence names a node as the editor shows it, not by its id alone.
    assert result.error_message is not None and "'test.add_one " in result.error_message


def test_an_output_of_a_node_that_did_not_run_is_a_failure() -> None:
    main = graph(
        [START, node("r", "test.record"), node("later", "data.set_variable")],
        ["start.then -> r", "later.value => r.value"],
    )
    outcome = run(document(main))
    assert outcome.result.error_code == "output_not_set"
    assert outcome.failures["main:r"].origin == ("main", "r")


def test_a_value_is_checked_against_the_type_of_its_pin() -> None:
    main = graph(
        [
            START,
            node("text", "test.any", config={"value": "not a boolean"}),
            node("branch", "flow.if"),
        ],
        ["start.then -> branch", "text.value => branch.condition"],
    )
    outcome = run(document(main))
    assert outcome.result.error_code == "type_mismatch"
    assert outcome.result.error_message == (
        "The input 'condition': a value of type string was given where boolean is needed."
    )


def test_a_whole_number_becomes_a_float_where_a_float_is_needed() -> None:
    main = graph(
        [
            START,
            node("set", "data.set_variable", config={"variable": "total"}, inputs={"value": 3}),
        ],
        ["start.then -> set"],
    )
    outcome = run(document(main, variables=[{"name": "total", "type": "float"}]))
    assert outcome.variables == [("total", "float", 3.0)]
    assert isinstance(outcome.variables[0][2], float)


@pytest.mark.parametrize(
    ("variables", "config", "value", "code"),
    [
        ([], "missing", 1, "unknown_variable"),
        ([{"name": "v", "type": "integer"}], "v", "text", "type_mismatch"),
    ],
)
def test_a_variable_that_cannot_be_set_is_a_failure(
    variables: list[dict[str, Any]], config: str, value: object, code: str
) -> None:
    main = graph(
        [
            START,
            node("set", "data.set_variable", config={"variable": config}, inputs={"value": value}),
        ],
        ["start.then -> set"],
    )
    assert run(document(main, variables=variables)).result.error_code == code


def test_a_variable_without_a_default_has_no_value_until_it_is_set() -> None:
    main = graph([START, record("r", {"var": "v"})], ["start.then -> r"])
    outcome = run(document(main, variables=[{"name": "v", "type": "string"}]))
    assert outcome.result.error_code == "variable_not_set"


def test_a_template_with_an_unknown_name_is_a_failure() -> None:
    main = graph([START, record("r", {"expr": "${nobody}"})], ["start.then -> r"])
    assert run(document(main)).result.error_code == "unknown_name"


# Parameters --------------------------------------------------------------------------------

PARAMETERS = [
    {"name": "url", "type": "string", "default": "https://example.com"},
    {"name": "retries", "type": "integer"},
    {"name": "password", "type": "secret"},
]


def test_a_secret_stays_a_secret_also_inside_a_template() -> None:
    main = graph(
        [
            START,
            node("get", "data.get_parameter", config={"parameter": "password"}),
            node("direct", "test.record"),
            record("template", {"expr": "Basic ${password}"}),
        ],
        ["start.then -> direct", "get.value => direct.value", "direct.then -> template"],
    )
    outcome = run(
        document(main, parameters=PARAMETERS),
        arguments={"retries": 2},
        secrets={"password": "hunter2"},
    )
    assert outcome.seen == [Secret("hunter2"), Secret("Basic hunter2")]
    assert "hunter2" not in repr(outcome.seen) + str(outcome.seen[0])


@pytest.mark.parametrize(
    ("arguments", "secrets", "code"),
    [
        ({}, {"password": "hunter2"}, "argument_missing"),
        ({"retries": 1}, {}, "argument_missing"),
        ({"retries": "two"}, {"password": "hunter2"}, "argument_invalid"),
        ({"retries": True}, {"password": "hunter2"}, "argument_invalid"),
        ({"retries": 1, "password": "hunter2"}, {}, "argument_invalid"),
        ({"retries": 1}, {"password": "hunter2", "url": "hunter2"}, "argument_invalid"),
        ({"retries": 1, "other": 1}, {"password": "hunter2"}, "unknown_argument"),
    ],
)
def test_arguments_that_do_not_fit_the_parameters_are_refused_before_the_run(
    arguments: dict[str, object], secrets: dict[str, str], code: str
) -> None:
    with pytest.raises(ProgramError) as raised:
        prepare(
            document(graph([START]), parameters=PARAMETERS), arguments=arguments, secrets=secrets
        )
    assert raised.value.code == code
    assert "hunter2" not in raised.value.message


# Branches and loops ------------------------------------------------------------------------


def test_if_and_switch_follow_one_output() -> None:
    main = graph(
        [
            START,
            node("branch", "flow.if", inputs={"condition": False}),
            record("yes"),
            node(
                "choice",
                "flow.switch",
                inputs={"value": "green"},
                config={"cases": ["red", "green"]},
            ),
            record("red"),
            record("green"),
            node("other", "flow.switch", inputs={"value": "blue"}, config={"cases": ["red"]}),
            record("default"),
        ],
        [
            "start.then -> branch",
            "branch.true -> yes",
            "branch.false -> choice",
            "choice.case_0 -> red",
            "choice.case_1 -> green",
            "green.then -> other",
            "other.case_0 -> red",
            "other.default -> default",
        ],
    )
    assert run(document(main)).seen == ["green", "default"]


def test_a_sequence_runs_each_output_to_its_end() -> None:
    main = graph(
        [
            START,
            node("seq", "flow.sequence", config={"count": 3}),
            record("a"),
            record("a2"),
            record("c"),
        ],
        ["start.then -> seq", "seq.then_0 -> a", "a.then -> a2", "seq.then_2 -> c"],
    )
    assert run(document(main)).seen == ["a", "a2", "c"]


def test_for_each_gives_item_and_index_and_break_loop_leaves_it() -> None:
    main = graph(
        [
            START,
            node("loop", "flow.for_each", inputs={"items": ["a", "b", "c", "d"]}),
            node("stop_at_c", "flow.switch", config={"cases": ["c"]}),
            node("pair", "test.pair"),
            node("leave", "flow.break_loop"),
            record("done"),
        ],
        [
            "start.then -> loop",
            "loop.body -> stop_at_c",
            "loop.item => stop_at_c.value",
            "stop_at_c.default -> pair",
            "stop_at_c.case_0 -> leave",
            "loop.item => pair.a",
            "loop.index => pair.b",
            "loop.completed -> done",
        ],
    )
    outcome = run(document(main))
    assert outcome.seen == [("a", 0), ("b", 1), "done"]
    keys = [position.iteration for position in outcome.positions if position.node == "pair"]
    assert keys == [(0,), (1,)]
    assert outcome.positions[-2].iteration == ()


@pytest.mark.parametrize(
    ("inputs", "indexes"),
    [({"start": 2, "end": 8, "step": 3}, [2, 5]), ({"start": 3, "end": 0, "step": -1}, [3, 2, 1])],
)
def test_for_range_counts_with_a_step(inputs: dict[str, int], indexes: list[int]) -> None:
    main = graph(
        [START, node("loop", "flow.for_range", inputs=inputs), node("body", "test.record")],
        ["start.then -> loop", "loop.body -> body", "loop.index => body.value"],
    )
    assert run(document(main)).seen == indexes


def test_for_range_with_a_step_of_zero_is_a_failure() -> None:
    main = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 3, "step": 0})],
        ["start.then -> loop"],
    )
    assert run(document(main)).result.error_code == "step_is_zero"


def while_loop(limit: int, **fields: Any) -> dict[str, Any]:
    """`while i < limit: i = i + 1`, then a record of `i`."""
    return graph(
        [
            START,
            node("get", "data.get_variable", config={"variable": "i"}),
            node("below", "test.is_below", inputs={"limit": limit}),
            node("loop", "flow.while", **fields),
            node("next", "test.add_one"),
            node("set", "data.set_variable", config={"variable": "i"}),
            node("done", "test.record"),
            record("gave_up"),
        ],
        [
            "start.then -> loop",
            "get.value => below.value",
            "below.result => loop.condition",
            "loop.body -> set",
            "get.value => next.value",
            "next.result => set.value",
            "loop.completed -> done",
            "get.value => done.value",
            "loop.on_failure -> gave_up",
        ],
    )


I_FROM_ZERO = [{"name": "i", "type": "integer", "default": 0}]


def test_while_computes_its_condition_again_for_each_turn() -> None:
    outcome = run(document(while_loop(3), variables=I_FROM_ZERO))
    assert outcome.result.ok
    assert outcome.seen == [3]


def test_while_fails_when_it_passes_its_highest_number_of_turns() -> None:
    testcase = document(while_loop(100, inputs={"max_iterations": 4}), variables=I_FROM_ZERO)
    outcome = run(testcase)
    assert outcome.result.ok
    assert outcome.seen == ["gave_up"]
    assert outcome.codes() == {"main:loop": "max_iterations"}
    assert outcome.variables[-1] == ("i", "integer", 4)


def test_loops_inside_each_other_give_both_keys() -> None:
    main = graph(
        [
            START,
            node("outer", "flow.for_each", inputs={"items": ["x", "y"]}),
            node("inner", "flow.for_range", inputs={"end": 2}),
            node("leave", "flow.break_loop"),
            record("body"),
        ],
        ["start.then -> outer", "outer.body -> inner", "inner.body -> body", "body.then -> leave"],
    )
    outcome = run(document(main))
    # Break loop leaves only the nearest loop.
    assert outcome.seen == ["body", "body"]
    keys = [position.iteration for position in outcome.positions if position.node == "body"]
    assert keys == [(0, 0), (1, 0)]


def test_break_loop_outside_a_loop_is_a_failure() -> None:
    main = graph([START, node("leave", "flow.break_loop")], ["start.then -> leave"])
    assert run(document(main)).result.error_code == "break_outside_loop"
    # Also after a loop that is over.
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 1}),
            node("leave", "flow.break_loop"),
        ],
        ["start.then -> loop", "loop.completed -> leave"],
    )
    assert run(document(main)).result.error_code == "break_outside_loop"


# Failures ----------------------------------------------------------------------------------


def test_an_unhandled_failure_stops_main_and_runs_fail_then_exit() -> None:
    main = graph(
        [START, record("a"), fail("broken"), record("b")], ["start.then -> a", "a.then -> broken"]
    )
    outcome = run(document(main, fail=RECORD_FAIL, exit_=RECORD_EXIT))
    assert outcome.seen == ["a", "fail", "exit"]
    assert (outcome.result.error_code, outcome.result.error_message) == ("broken", "It broke.")
    assert not outcome.result.ok


def test_a_failure_with_an_edge_on_on_failure_is_handled() -> None:
    main = graph(
        [START, node("boom", "test.boom"), record("handled"), record("then")],
        ["start.then -> boom", "boom.then -> then", "boom.on_failure -> handled"],
    )
    outcome = run(document(main, fail=RECORD_FAIL))
    assert outcome.result.ok
    assert outcome.seen == ["handled"]
    # An error of the code of a node gives a message without its details.
    failure = outcome.failures["main:boom"]
    assert (failure.code, failure.message) == (
        "internal_error",
        "The step failed because of an internal error.",
    )


def test_on_failure_continue_goes_on_from_the_normal_output() -> None:
    main = graph(
        [START, node("boom", "test.boom", on_failure="continue"), record("then")],
        ["start.then -> boom", "boom.then -> then"],
    )
    outcome = run(document(main))
    assert outcome.result.ok
    assert outcome.seen == ["then"]
    assert outcome.codes() == {"main:boom": "internal_error"}


def test_on_failure_continue_does_nothing_on_a_node_without_a_normal_output() -> None:
    main = graph([START, fail("broken", on_failure="continue")], ["start.then -> broken"])
    assert run(document(main)).result.error_code == "broken"


def test_a_failure_of_a_pure_node_is_the_failure_of_its_reader() -> None:
    main = graph(
        [
            START,
            node("text", "test.any", config={"value": "one"}),
            node("next", "test.add_one"),
            node("r", "test.record"),
            record("handled"),
        ],
        [
            "start.then -> r",
            "text.value => next.value",
            "next.result => r.value",
            "r.on_failure -> handled",
        ],
    )
    outcome = run(document(main))
    assert outcome.seen == ["handled"]
    assert outcome.failures["main:r"].origin == ("main", "next")


def test_a_failure_inside_a_loop_goes_through_the_loop() -> None:
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 3}, on_failure="continue"),
            fail("broken"),
            record("completed"),
        ],
        ["start.then -> loop", "loop.body -> broken", "loop.completed -> completed"],
    )
    outcome = run(document(main, fail=RECORD_FAIL))
    assert outcome.seen == ["fail"]
    assert outcome.codes() == {"main:broken": "broken", "main:loop": "broken"}


def try_node(*edges: str) -> dict[str, Any]:
    return graph(
        [
            START,
            node("try", "flow.try"),
            fail("broken"),
            node("on_error", "test.pair"),
            node("again", "flow.fail", inputs={"message": "Again.", "code": "again"}),
            record("finally"),
            record("after"),
        ],
        [
            "start.then -> try",
            "try.body -> broken",
            "try.error_code => on_error.a",
            "try.error_message => on_error.b",
            "try.finally -> finally",
            "finally.then -> after",
            *edges,
        ],
    )


def test_try_runs_on_error_then_finally_and_the_flow_goes_on() -> None:
    outcome = run(document(try_node("try.on_error -> on_error"), fail=RECORD_FAIL))
    assert outcome.result.ok
    assert outcome.seen == [("broken", "It broke."), "finally", "after"]


def test_try_without_on_error_still_handles_the_failure() -> None:
    outcome = run(document(try_node(), fail=RECORD_FAIL))
    assert outcome.result.ok
    assert outcome.seen == ["finally", "after"]
    assert outcome.codes() == {"main:broken": "broken"}


def test_a_failure_in_on_error_goes_up() -> None:
    outcome = run(document(try_node("try.on_error -> again"), fail=RECORD_FAIL))
    assert outcome.result.error_code == "again"
    assert outcome.seen == ["fail"]


def test_break_loop_inside_a_try_leaves_the_loop() -> None:
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 3}),
            node("try", "flow.try"),
            node("leave", "flow.break_loop"),
            record("finally"),
            record("completed"),
        ],
        [
            "start.then -> loop",
            "loop.body -> try",
            "try.body -> leave",
            "try.finally -> finally",
            "loop.completed -> completed",
        ],
    )
    assert run(document(main)).seen == ["completed"]


def test_a_node_type_without_an_implementation_fails_when_the_flow_reaches_it() -> None:
    main = graph(
        [
            START,
            node("branch", "flow.if", inputs={"condition": True}),
            node("click", "test.unimplemented"),
        ],
        ["start.then -> branch", "branch.false -> click"],
    )
    assert run(document(main)).result.ok
    main["nodes"][1]["inputs"]["condition"]["value"] = False
    assert run(document(main)).result.error_code == "node_not_supported"


def test_a_failure_in_fail_or_exit_does_not_hide_the_first_one() -> None:
    main = graph([START, fail("broken")], ["start.then -> broken"])
    also = graph([START, node("boom", "test.boom")], ["start.then -> boom"])
    outcome = run(document(main, fail=also, exit_=also))
    assert outcome.result.error_code == "broken"
    assert outcome.reached[-2:] == ["exit:start", "exit:boom"]
    assert run(document(graph([START]), exit_=also)).result.error_code == "internal_error"


# Functions ---------------------------------------------------------------------------------

DOUBLE = function(
    [
        node("entry", "flow.function_entry"),
        node("n1", "test.add_one"),
        node("n2", "test.add_one"),
        node("keep", "data.set_variable", config={"variable": "calls"}),
        node("old", "data.get_variable", config={"variable": "calls"}),
        node("more", "test.add_one"),
        node("done", "flow.return"),
    ],
    [
        "entry.then -> keep",
        "old.value => more.value",
        "more.result => keep.value",
        "keep.then -> done",
        "entry.value => n1.value",
        "n1.result => n2.value",
        "n2.result => done.result",
        "keep.value => done.calls",
    ],
    inputs={"value": "integer"},
    outputs={"result": "integer", "calls": "integer"},
    variables=[{"name": "calls", "type": "integer", "default": 0}],
)


def test_a_function_gets_its_inputs_and_gives_its_outputs() -> None:
    main = graph(
        [
            START,
            node(
                "first", "flow.call_function", config={"function": "plus_two"}, inputs={"value": 1}
            ),
            node("second", "flow.call_function", config={"function": "plus_two"}),
            node("r", "test.pair"),
            record("global", {"var": "calls"}),
        ],
        [
            "start.then -> first",
            "first.then -> second",
            "first.result => second.value",
            "second.then -> r",
            "second.result => r.a",
            "second.calls => r.b",
            "r.then -> global",
        ],
    )
    testcase = document(
        main,
        functions={"plus_two": DOUBLE},
        variables=[{"name": "calls", "type": "integer", "default": 100}],
    )
    outcome = run(testcase)
    # The variable of the function hides the one of the test case and starts again at each
    # call.
    assert outcome.seen == [(5, 1), 100]
    inside = next(position for position in outcome.positions if position.graph == "plus_two")
    assert inside.call_stack == (("main", "first"),)


def test_a_failure_in_a_function_is_the_failure_of_the_call() -> None:
    broken = function(
        [node("entry", "flow.function_entry"), fail("broken")], ["entry.then -> broken"]
    )
    main = graph(
        [START, node("call", "flow.call_function", config={"function": "f"}), record("handled")],
        ["start.then -> call", "call.on_failure -> handled"],
    )
    outcome = run(document(main, functions={"f": broken}))
    assert outcome.result.ok
    assert outcome.seen == ["handled"]
    assert outcome.codes() == {"f:broken": "broken", "main:call": "broken"}
    assert outcome.failures["main:call"].origin == ("f", "broken")


def test_a_loop_key_of_the_caller_is_kept_inside_the_function() -> None:
    body = function([node("entry", "flow.function_entry"), record("r")], ["entry.then -> r"])
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 2}),
            node("call", "flow.call_function", config={"function": "f"}),
        ],
        ["start.then -> loop", "loop.body -> call"],
    )
    outcome = run(document(main, functions={"f": body}))
    assert [p.iteration for p in outcome.positions if p.node == "r"] == [(0,), (1,)]


def test_break_loop_does_not_leave_a_loop_of_the_caller() -> None:
    body = function(
        [node("entry", "flow.function_entry"), node("leave", "flow.break_loop")],
        ["entry.then -> leave"],
    )
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 2}),
            node("call", "flow.call_function", config={"function": "f"}),
        ],
        ["start.then -> loop", "loop.body -> call"],
    )
    assert run(document(main, functions={"f": body})).result.error_code == "break_outside_loop"


def test_an_output_of_a_function_that_ended_without_return_has_no_value() -> None:
    body = function([node("entry", "flow.function_entry")], outputs={"result": "integer"})
    main = graph(
        [
            START,
            node("call", "flow.call_function", config={"function": "f"}),
            node("r", "test.record"),
        ],
        ["start.then -> call", "call.then -> r", "call.result => r.value"],
    )
    assert run(document(main, functions={"f": body})).result.error_code == "output_not_set"


def test_return_in_an_event_graph_and_an_unknown_function_are_failures() -> None:
    main = graph([START, node("done", "flow.return")], ["start.then -> done"])
    assert run(document(main)).result.error_code == "return_outside_function"
    main = graph(
        [START, node("call", "flow.call_function", config={"function": "nowhere"})],
        ["start.then -> call"],
    )
    assert run(document(main)).result.error_code == "unknown_function"


def test_a_function_that_calls_itself_fails_and_does_not_end_the_process() -> None:
    again = function(
        [
            node("entry", "flow.function_entry"),
            node("call", "flow.call_function", config={"function": "f"}),
        ],
        ["entry.then -> call"],
    )
    main = graph(
        [START, node("call", "flow.call_function", config={"function": "f"})],
        ["start.then -> call"],
    )
    assert run(document(main, functions={"f": again})).result.error_code == "call_depth_exceeded"


# Timeouts and budgets ----------------------------------------------------------------------

LONG = 30_000


def test_a_node_that_waits_longer_than_its_timeout_fails_with_a_timeout() -> None:
    main = graph(
        [START, node("wait", "flow.delay", inputs={"duration": LONG}, timeout_ms=20)],
        ["start.then -> wait"],
    )
    started = time.monotonic()
    outcome = run(document(main))
    assert time.monotonic() - started < 5
    assert outcome.result.error_code == "timeout"
    assert outcome.failures["main:wait"].timed_out


def test_the_nodes_of_a_group_share_its_budget() -> None:
    main = graph(
        [
            START,
            node("short", "flow.delay", inputs={"duration": 1}),
            node("long", "flow.delay", inputs={"duration": LONG}, on_failure="continue"),
            record("too_late"),
            record("outside"),
        ],
        [
            "start.then -> short",
            "short.then -> long",
            "long.then -> too_late",
            "too_late.on_failure -> outside",
        ],
        groups=[
            {"id": "g", "name": "Login", "nodes": ["short", "long", "too_late"], "budget_ms": 40}
        ],
    )
    started = time.monotonic()
    outcome = run(document(main))
    assert time.monotonic() - started < 5
    # The node that used the time fails; the next node of the group has no time left; a node
    # outside the group is not touched by the budget.
    assert outcome.codes() == {"main:long": "timeout", "main:too_late": "budget_exceeded"}
    assert outcome.seen == ["outside"]
    assert outcome.result.ok


def test_the_budget_of_a_group_ends_a_node_of_a_group_inside_it() -> None:
    main = graph(
        [
            START,
            node("long", "flow.delay", inputs={"duration": LONG}, on_failure="continue"),
            record("too_late"),
            record("outside"),
        ],
        ["start.then -> long", "long.then -> too_late", "too_late.on_failure -> outside"],
        groups=[
            # The order of the file does not matter: the inner group comes first.
            {"id": "f", "name": "Form", "parent": "p", "nodes": ["long"], "budget_ms": LONG},
            {"id": "p", "name": "Page", "nodes": ["too_late"], "budget_ms": 40},
        ],
    )
    started = time.monotonic()
    outcome = run(document(main))
    assert time.monotonic() - started < 5
    assert outcome.codes() == {"main:long": "timeout", "main:too_late": "budget_exceeded"}
    assert outcome.seen == ["outside"]
    assert outcome.result.ok


def test_the_budget_of_an_inner_group_begins_again_while_the_one_around_it_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = ["a", "b", "c", "d", "e"]
    main = graph(
        [START, *(record(name, on_failure="continue") for name in names)],
        [f"{one}.then -> {two}" for one, two in itertools.pairwise(["start", *names])],
        groups=[
            {"id": "p", "name": "Page", "nodes": ["c", "e"], "budget_ms": 4500},
            {"id": "f", "name": "Form", "parent": "p", "nodes": ["a", "b", "d"], "budget_ms": 1500},
        ],
    )
    outcome = prepare(document(main))
    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr("alyvix.flow.interpreter.time", clock)

    def a_second(_position: Position) -> None:
        now[0] += 1

    # Each node takes a second between its group and its work.
    monkeypatch.setattr(outcome, "before_node", a_second)
    assert outcome.interpreter is not None
    outcome.interpreter.run()
    # The time of the form ends at `b` and begins again at `d`; the time of the page, which
    # the flow never left, ends at `e`.
    assert outcome.codes() == {"main:b": "budget_exceeded", "main:e": "budget_exceeded"}
    assert outcome.seen == ["a", "c", "d"]


@pytest.mark.parametrize("parent", ["g", "ghost"])
def test_a_group_with_a_wrong_parent_makes_no_program(parent: str) -> None:
    main = graph([START], groups=[{"id": "g", "name": "G", "parent": parent, "nodes": ["start"]}])
    with pytest.raises(ProgramError) as caught:
        compile_testcase(document(main))
    assert caught.value.code == "testcase_invalid"


def test_the_timeout_of_a_call_is_the_budget_of_the_whole_function() -> None:
    slow = function(
        [
            node("entry", "flow.function_entry"),
            node("wait", "flow.delay", inputs={"duration": LONG}, timeout_ms=LONG),
        ],
        ["entry.then -> wait"],
    )
    main = graph(
        [START, node("call", "flow.call_function", config={"function": "f"}, timeout_ms=30)],
        ["start.then -> call"],
    )
    started = time.monotonic()
    outcome = run(document(main, functions={"f": slow}))
    assert time.monotonic() - started < 5
    assert outcome.codes() == {"f:wait": "timeout", "main:call": "timeout"}
    assert outcome.failures["main:call"].timed_out


# Stop and break ----------------------------------------------------------------------------

WAITING = graph(
    [START, node("wait", "flow.delay", inputs={"duration": LONG}), record("after")],
    ["start.then -> wait", "wait.then -> after"],
)


@pytest.mark.parametrize(
    ("kind", "seen"), [("stop", ["exit"]), ("break", ["fail", "exit"])], ids=["stop", "break"]
)
def test_a_request_from_another_thread_ends_a_wait_at_once(kind: str, seen: list[str]) -> None:
    outcome = prepare(document(WAITING, fail=RECORD_FAIL, exit_=RECORD_EXIT))
    interpreter = outcome.interpreter
    assert interpreter is not None
    request = interpreter.request_stop if kind == "stop" else interpreter.request_break
    timer = threading.Timer(0.05, request)
    timer.start()
    started = time.monotonic()
    result = interpreter.run()
    timer.join()
    assert time.monotonic() - started < 5
    assert result.error_code == f"{kind}_requested"
    assert outcome.seen == seen


def test_a_request_during_fail_goes_to_exit_and_one_during_exit_ends_it() -> None:
    main = graph([START, fail("broken")], ["start.then -> broken"])
    asked = graph(
        [START, node("ask", "test.request", config={"kind": "stop"}), record("not_reached")],
        ["start.then -> ask", "ask.then -> not_reached"],
    )
    outcome = run(document(main, fail=asked, exit_=asked))
    assert outcome.reached == [
        "main:start",
        "main:broken",
        "fail:start",
        "fail:ask",
        "exit:start",
        "exit:ask",
    ]
    assert outcome.result.error_code == "broken"


def test_a_node_that_fails_after_a_stop_request_leaves_a_stopped_run() -> None:
    main = graph(
        [START, node("late", "test.boom"), record("handled")],
        ["start.then -> late", "late.on_failure -> handled"],
    )
    outcome = Outcome()

    def late(ctx: NodeContext) -> str:
        interpreter.request_stop()
        raise NodeFailure("late", "It failed while the run was asked to end.")

    interpreter = Interpreter(
        compile_testcase(document(main, fail=RECORD_FAIL, exit_=RECORD_EXIT)),
        DESCRIPTORS,
        {**outcome.implementations(), "test.boom": late},
        observer=outcome,
    )
    # The request ends the run, not the failure: `fail` does not run and nothing handles it.
    assert interpreter.run().error_code == "stop_requested"
    assert outcome.seen == ["exit"]
    assert outcome.codes() == {"main:late": "stop_requested"}


def test_a_stop_that_main_does_not_see_any_more_does_not_skip_exit() -> None:
    main = graph(
        [START, node("ask", "test.request", config={"kind": "stop"})], ["start.then -> ask"]
    )
    outcome = run(document(main, fail=RECORD_FAIL, exit_=RECORD_EXIT))
    assert outcome.result.ok
    assert outcome.seen == ["exit"]


def test_a_request_made_before_the_run_ends_main_at_its_first_node() -> None:
    outcome = prepare(document(WAITING, exit_=RECORD_EXIT))
    assert outcome.interpreter is not None
    outcome.interpreter.request_stop()
    assert outcome.interpreter.run().error_code == "stop_requested"
    assert outcome.reached == ["exit:start", "exit:x"]


# The program -------------------------------------------------------------------------------


def broken_documents() -> list[tuple[str, dict[str, Any]]]:
    two_starts = document(graph([START, node("other", "flow.start")]))
    no_entry = document(graph([START]), functions={"f": function([])})
    same_id = document(graph([START, record("a"), record("a")]))
    lost_edge = document(graph([START], ["start.then -> nowhere"]))
    two_edges = document(
        graph([START, record("a"), record("b")], ["start.then -> a", "start.then -> b"])
    )
    two_sources = document(
        graph(
            [START, node("a", "test.counter"), node("b", "test.counter"), node("r", "test.record")],
            ["a.count => r.value", "b.count => r.value"],
        )
    )
    bad_default = document(
        graph([START]), variables=[{"name": "v", "type": "integer", "default": "x"}]
    )
    twice = document(graph([START]), variables=[{"name": "v", "type": "integer"}] * 2)
    no_graphs: dict[str, Any] = {"format": 1}
    return [
        ("entry_not_single", two_starts),
        ("entry_not_single", no_entry),
        ("node_twice", same_id),
        ("edge_without_node", lost_edge),
        ("exec_output_with_two_edges", two_edges),
        ("data_input_with_two_edges", two_sources),
        ("variable_default_invalid", bad_default),
        ("variable_twice", twice),
        ("testcase_invalid", no_graphs),
    ]


@pytest.mark.parametrize(("code", "testcase"), broken_documents())
def test_a_test_case_the_interpreter_cannot_rely_on_is_refused(
    code: str, testcase: dict[str, Any]
) -> None:
    with pytest.raises(ProgramError) as raised:
        compile_testcase(testcase)
    assert raised.value.code == code


def test_the_fixtures_compile() -> None:
    for name in ("minimal", "portal_login"):
        program = compile_testcase(load_json(FIXTURES / "testcases" / name / "testcase.json"))
        assert set(program.events) == {"main", "fail", "exit"}
    pins = compile_testcase(load_json(FIXTURES / "pins" / "testcase.json"))
    assert [pin.id for pin in pins.functions["login"].inputs] == ["user", "attempts"]
