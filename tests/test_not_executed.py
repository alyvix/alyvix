# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The "not executed" rule: when a graph stops, the nodes that would certainly have run are
reported, and the nodes of a branch, of a loop body or behind a handled failure are not."""

from typing import Any

from flows import DESCRIPTORS, START, document, function, graph, node, prepare, run
from specs import FIXTURES, load_json

from alyvix.flow import compile_testcase
from alyvix.flow.postdominators import LOOP_EXIT, exec_outputs, postdominators


def step(node_id: str) -> dict[str, Any]:
    """A node that does nothing and can fail."""
    return node(node_id, "test.record")


def boom(node_id: str = "boom") -> dict[str, Any]:
    """A node that fails."""
    return node(node_id, "test.boom")


def missed(main: dict[str, Any], **parts: Any) -> list[str]:
    return run(document(main, **parts)).missed()


# Straight flows, branches, handled failures ------------------------------------------------


def test_the_nodes_after_the_failure_are_not_executed() -> None:
    main = graph(
        [START, step("a"), boom(), step("b"), step("c")],
        ["start.then -> a", "a.then -> boom", "boom.then -> b", "b.then -> c"],
    )
    outcome = run(document(main))
    assert outcome.missed() == ["main:b", "main:c"]
    # `fail` and `exit` ran: nothing of them is reported.
    assert outcome.reached[-2:] == ["fail:start", "exit:start"]


def test_a_run_without_an_unhandled_failure_reports_nothing() -> None:
    main = graph(
        [START, boom(), step("handled"), step("then")],
        ["start.then -> boom", "boom.on_failure -> handled", "boom.then -> then"],
    )
    outcome = run(document(main))
    assert outcome.result.ok
    assert outcome.missed() == []


def test_the_nodes_of_a_branch_are_not_reported_and_the_node_where_branches_meet_is() -> None:
    nodes = [START, boom(), node("branch", "flow.if"), step("yes"), step("no"), step("both")]
    edges = [
        "start.then -> boom",
        "boom.then -> branch",
        "branch.true -> yes",
        "branch.false -> no",
    ]
    assert missed(graph(nodes, edges)) == ["main:branch"]
    edges += ["yes.then -> both", "no.then -> both"]
    assert missed(graph(nodes, edges)) == ["main:branch", "main:both"]
    # An output without an edge is a way to the end too.
    edges.remove("no.then -> both")
    edges.remove("branch.false -> no")
    assert missed(graph(nodes, edges)) == ["main:branch"]


def test_every_case_of_a_switch_is_a_branch() -> None:
    nodes = [
        START,
        boom(),
        node("choice", "flow.switch", config={"cases": ["a", "b"]}),
        step("after"),
    ]
    edges = [
        "start.then -> boom",
        "boom.then -> choice",
        "choice.case_0 -> after",
        "choice.default -> after",
    ]
    assert missed(graph(nodes, edges)) == ["main:choice"]
    edges.append("choice.case_1 -> after")
    assert missed(graph(nodes, edges)) == ["main:choice", "main:after"]


def test_what_follows_a_node_with_a_handled_failure_is_not_certain() -> None:
    nodes = [START, boom(), step("n"), step("then"), step("handler"), step("both")]
    edges = ["start.then -> boom", "boom.then -> n", "n.then -> then", "n.on_failure -> handler"]
    assert missed(graph(nodes, edges)) == ["main:n"]
    edges += ["then.then -> both", "handler.then -> both"]
    assert missed(graph(nodes, edges)) == ["main:n", "main:both"]


def test_nothing_is_certain_after_a_branch_that_ends_the_graph() -> None:
    nodes = [
        START,
        boom(),
        node("branch", "flow.if"),
        node("give_up", "flow.fail", inputs={"message": "No."}),
        step("go_on"),
    ]
    edges = [
        "start.then -> boom",
        "boom.then -> branch",
        "branch.true -> give_up",
        "branch.false -> go_on",
    ]
    assert missed(graph(nodes, edges)) == ["main:branch"]


# Loops, sequences, try ---------------------------------------------------------------------

LOOP = node("loop", "flow.for_range", inputs={"end": 3})


def test_the_body_of_a_loop_is_not_certain_and_its_completed_output_is() -> None:
    main = graph(
        [START, boom(), LOOP, step("body"), step("done")],
        ["start.then -> boom", "boom.then -> loop", "loop.body -> body", "loop.completed -> done"],
    )
    assert missed(main) == ["main:loop", "main:done"]


def test_a_failure_in_a_loop_body_reports_the_rest_of_the_turn_with_its_key() -> None:
    main = graph(
        [START, LOOP, step("first"), boom(), step("rest"), step("done")],
        [
            "start.then -> loop",
            "loop.body -> first",
            "first.then -> boom",
            "boom.then -> rest",
            "loop.completed -> done",
        ],
    )
    outcome = run(document(main))
    # Not the loop itself: it was running. Not `first`: no later turn is certain.
    assert [(p.node, p.iteration) for p in outcome.skipped] == [("rest", (0,)), ("done", ())]


def test_loops_inside_each_other_give_each_node_the_keys_of_its_level() -> None:
    main = graph(
        [
            START,
            node("outer", "flow.for_each", inputs={"items": ["x", "y"]}),
            node("inner", "flow.for_range", inputs={"start": 5, "end": 7}),
            boom(),
            step("rest"),
            step("after_inner"),
            step("after_outer"),
        ],
        [
            "start.then -> outer",
            "outer.body -> inner",
            "inner.body -> boom",
            "boom.then -> rest",
            "inner.completed -> after_inner",
            "outer.completed -> after_outer",
        ],
    )
    outcome = run(document(main))
    assert [(p.node, p.iteration) for p in outcome.skipped] == [
        ("rest", (0, 5)),
        ("after_inner", (0,)),
        ("after_outer", ()),
    ]


def test_a_break_loop_in_a_branch_keeps_the_completed_output_certain() -> None:
    main = graph(
        [
            START,
            LOOP,
            boom(),
            node("branch", "flow.if"),
            node("leave", "flow.break_loop"),
            step("rest"),
            step("done"),
        ],
        [
            "start.then -> loop",
            "loop.body -> boom",
            "boom.then -> branch",
            "branch.true -> leave",
            "branch.false -> rest",
            "loop.completed -> done",
        ],
    )
    outcome = run(document(main))
    assert [(p.node, p.iteration) for p in outcome.skipped] == [("branch", (0,)), ("done", ())]


def test_a_while_with_a_handled_failure_makes_what_follows_uncertain() -> None:
    nodes = [START, boom(), node("loop", "flow.while"), step("done"), step("gave_up")]
    edges = ["start.then -> boom", "boom.then -> loop", "loop.completed -> done"]
    assert missed(graph(nodes, edges)) == ["main:loop", "main:done"]
    edges.append("loop.on_failure -> gave_up")
    assert missed(graph(nodes, edges)) == ["main:loop"]


def test_the_outputs_of_a_sequence_are_all_certain_in_their_order() -> None:
    nodes = [
        START,
        node("seq", "flow.sequence", config={"count": 3}),
        boom(),
        step("a"),
        step("b"),
        step("c"),
        step("d"),
    ]
    edges = [
        "start.then -> seq",
        "seq.then_0 -> boom",
        "boom.then -> a",
        "seq.then_2 -> c",
        "c.then -> d",
        "seq.then_1 -> b",
    ]
    assert missed(graph(nodes, edges)) == ["main:a", "main:b", "main:c", "main:d"]
    # Seen from before the sequence, the sequence node and all its outputs are certain.
    edges[0:2] = ["start.then -> boom", "boom.then -> seq", "seq.then_0 -> a"]
    edges.remove("boom.then -> a")
    assert missed(graph(nodes, edges)) == ["main:seq", "main:a", "main:b", "main:c", "main:d"]


def test_a_sequence_in_a_loop_body_goes_back_to_the_loop() -> None:
    main = graph(
        [
            START,
            LOOP,
            node("seq", "flow.sequence", config={"count": 2}),
            boom(),
            step("b"),
            step("done"),
        ],
        [
            "start.then -> loop",
            "loop.body -> seq",
            "seq.then_0 -> boom",
            "seq.then_1 -> b",
            "loop.completed -> done",
        ],
    )
    outcome = run(document(main))
    assert [(p.node, p.iteration) for p in outcome.skipped] == [("b", (0,)), ("done", ())]


TRY_NODES = [
    START,
    boom(),
    node("try", "flow.try"),
    step("b1"),
    step("b2"),
    step("on_error"),
    step("finally"),
]


def test_only_the_first_node_of_a_try_body_is_certain() -> None:
    edges = [
        "start.then -> boom",
        "boom.then -> try",
        "try.body -> b1",
        "b1.then -> b2",
        "try.on_error -> on_error",
        "try.finally -> finally",
    ]
    # `b1` may fail, and then `b2` does not run; `finally` runs in both cases.
    assert missed(graph(TRY_NODES, edges)) == ["main:try", "main:b1", "main:finally"]


def test_a_failure_that_a_try_handles_reports_nothing() -> None:
    edges = ["start.then -> try", "try.body -> boom", "boom.then -> b2", "try.finally -> finally"]
    outcome = run(document(graph(TRY_NODES, edges)))
    assert outcome.result.ok
    assert outcome.missed() == []


def test_a_failure_in_on_error_reports_the_rest_of_it_and_finally() -> None:
    nodes = [*TRY_NODES, boom("again"), step("rest")]
    edges = [
        "start.then -> try",
        "try.body -> boom",
        "try.on_error -> again",
        "again.then -> rest",
        "try.finally -> finally",
    ]
    assert missed(graph(nodes, edges)) == ["main:rest", "main:finally"]


# Functions ---------------------------------------------------------------------------------

INNER = function(
    [node("entry", "flow.function_entry"), boom(), step("g_rest"), node("done", "flow.return")],
    ["entry.then -> boom", "boom.then -> g_rest", "g_rest.then -> done"],
)
OUTER = function(
    [
        node("entry", "flow.function_entry"),
        node("call_g", "flow.call_function", config={"function": "g"}),
        step("f_rest"),
    ],
    ["entry.then -> call_g", "call_g.then -> f_rest"],
)
FUNCTIONS = {"f": OUTER, "g": INNER}
CALL_F = node("call_f", "flow.call_function", config={"function": "f"})


def test_the_rule_is_applied_to_each_caller_up_the_call_stack() -> None:
    main = graph([START, CALL_F, step("m_rest")], ["start.then -> call_f", "call_f.then -> m_rest"])
    outcome = run(document(main, functions=FUNCTIONS))
    assert [(p.graph, p.node, p.call_stack) for p in outcome.skipped] == [
        ("g", "g_rest", (("main", "call_f"), ("f", "call_g"))),
        ("g", "done", (("main", "call_f"), ("f", "call_g"))),
        ("f", "f_rest", (("main", "call_f"),)),
        ("main", "m_rest", ()),
    ]


def test_the_rule_stops_at_the_caller_that_handles_the_failure() -> None:
    main = graph(
        [START, CALL_F, step("m_rest"), step("handled")],
        ["start.then -> call_f", "call_f.then -> m_rest", "call_f.on_failure -> handled"],
    )
    outcome = run(document(main, functions=FUNCTIONS))
    assert outcome.result.ok
    assert outcome.missed() == ["g:g_rest", "g:done", "f:f_rest"]


def test_a_call_that_is_not_executed_reports_the_certain_nodes_of_its_function() -> None:
    main = graph([START, boom(), CALL_F], ["start.then -> boom", "boom.then -> call_f"])
    outcome = run(document(main, functions=FUNCTIONS))
    assert outcome.missed() == [
        "main:call_f",
        "f:entry",
        "f:call_g",
        "g:entry",
        "g:boom",
        "g:g_rest",
        "g:done",
        "f:f_rest",
    ]
    assert outcome.skipped[4].call_stack == (("main", "call_f"), ("f", "call_g"))


def test_a_function_called_in_a_loop_keeps_the_key_of_the_turn() -> None:
    main = graph(
        [START, LOOP, node("call_g", "flow.call_function", config={"function": "g"}), step("rest")],
        ["start.then -> loop", "loop.body -> call_g", "call_g.then -> rest"],
    )
    outcome = run(document(main, functions=FUNCTIONS))
    assert [(p.graph, p.node, p.iteration) for p in outcome.skipped] == [
        ("g", "g_rest", (0,)),
        ("g", "done", (0,)),
        ("main", "rest", (0,)),
    ]


def test_a_function_that_calls_itself_does_not_report_without_end() -> None:
    again = function(
        [
            node("entry", "flow.function_entry"),
            node("call", "flow.call_function", config={"function": "f"}),
        ],
        ["entry.then -> call"],
    )
    main = graph(
        [START, boom(), node("call", "flow.call_function", config={"function": "f"})],
        ["start.then -> boom", "boom.then -> call"],
    )
    outcome = run(document(main, functions={"f": again}))
    assert outcome.missed()[:3] == ["main:call", "f:entry", "f:call"]
    assert len(outcome.skipped) < 100


def test_nothing_is_certain_after_a_branch_that_returns() -> None:
    early = function(
        [
            node("entry", "flow.function_entry"),
            boom(),
            node("branch", "flow.if"),
            node("early", "flow.return"),
            step("late"),
        ],
        [
            "entry.then -> boom",
            "boom.then -> branch",
            "branch.true -> early",
            "branch.false -> late",
        ],
    )
    main = graph(
        [START, node("call", "flow.call_function", config={"function": "f"})],
        ["start.then -> call"],
    )
    assert missed(main, functions={"f": early}) == ["f:branch"]


# Stop and break ----------------------------------------------------------------------------

ASK = node("ask", "test.request", config={"kind": "stop"})


def test_a_stop_reports_the_rest_of_the_graph() -> None:
    main = graph(
        [START, ASK, step("a"), step("b")], ["start.then -> ask", "ask.then -> a", "a.then -> b"]
    )
    assert missed(main) == ["main:a", "main:b"]


def test_a_stop_before_the_first_node_reports_the_whole_graph() -> None:
    main = graph([START, step("a")], ["start.then -> a"])
    outcome = prepare(document(main))
    assert outcome.interpreter is not None
    outcome.interpreter.request_stop()
    outcome.interpreter.run()
    assert outcome.missed() == ["main:start", "main:a"]


def test_a_stop_inside_a_function_reports_the_function_and_its_callers() -> None:
    asked = function(
        [node("entry", "flow.function_entry"), ASK, step("f_rest")],
        ["entry.then -> ask", "ask.then -> f_rest"],
    )
    main = graph(
        [START, LOOP, CALL_F, step("rest"), step("done")],
        [
            "start.then -> loop",
            "loop.body -> call_f",
            "call_f.then -> rest",
            "loop.completed -> done",
        ],
    )
    outcome = run(document(main, functions={"f": asked}))
    assert [(p.graph, p.node, p.iteration) for p in outcome.skipped] == [
        ("f", "f_rest", (0,)),
        ("main", "rest", (0,)),
        ("main", "done", ()),
    ]


def test_a_stop_seen_after_a_loop_does_not_report_the_body_of_the_loop() -> None:
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 1}),
            ASK,
            step("body_rest"),
            step("done"),
        ],
        [
            "start.then -> loop",
            "loop.body -> ask",
            "ask.then -> body_rest",
            "loop.completed -> done",
        ],
    )
    # The request arrives in the only turn: the rest of that turn and `done` are reported.
    outcome = run(document(main))
    assert [(p.node, p.iteration) for p in outcome.skipped] == [("body_rest", (0,)), ("done", ())]

    after = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 1}), step("body"), ASK, step("done")],
        ["start.then -> loop", "loop.body -> body", "loop.completed -> ask", "ask.then -> done"],
    )
    assert missed(after) == ["main:done"]

    # The request is made by the last node of the last turn and seen when the loop is over:
    # the loop is not reported, it ran.
    last = graph(
        [START, node("loop", "flow.for_range", inputs={"end": 1}), ASK, step("done")],
        ["start.then -> loop", "loop.body -> ask", "loop.completed -> done"],
    )
    outcome = run(document(last))
    assert [(p.node, p.iteration) for p in outcome.skipped] == [("done", ())]


# The analysis itself -----------------------------------------------------------------------


def test_edges_that_go_back_do_not_stop_the_analysis() -> None:
    nodes = [START, boom(), step("work"), node("again", "flow.if"), step("done")]
    edges = [
        "start.then -> boom",
        "boom.then -> work",
        "work.then -> again",
        "again.true -> work",
        "again.false -> done",
    ]
    assert missed(graph(nodes, edges)) == ["main:work", "main:again", "main:done"]
    # Without the edge to `done` the other output of the If still ends the flow.
    edges.remove("again.false -> done")
    assert missed(graph(nodes, edges)) == ["main:work", "main:again"]
    # A circle without a way out has no end, so nothing is certain before the end.
    circle = ["start.then -> boom", "boom.then -> work", "work.then -> done", "done.then -> work"]
    assert missed(graph(nodes, circle)) == []


def test_a_node_type_that_is_not_known_may_end_the_flow() -> None:
    main = graph(
        [START, boom(), node("unknown", "pack.something"), step("after")],
        ["start.then -> boom", "boom.then -> unknown", "unknown.then -> after"],
    )
    assert missed(main) == ["main:unknown"]


def test_the_exit_of_a_loop_is_in_the_list_of_what_follows_its_body() -> None:
    main = graph(
        [START, LOOP, step("body"), step("done")],
        ["start.then -> loop", "loop.body -> body", "loop.completed -> done"],
    )
    following = postdominators(compile_testcase(document(main)).events["main"], DESCRIPTORS)
    assert following == {
        "start": ("loop", LOOP_EXIT + "loop", "done"),
        "loop": (LOOP_EXIT + "loop", "done"),
        "body": ("loop", LOOP_EXIT + "loop", "done"),
        "done": (),
    }


def test_the_execution_outputs_of_a_node_follow_the_rules_of_its_descriptor() -> None:
    testcase = load_json(FIXTURES / "pins" / "testcase.json")
    expected = load_json(FIXTURES / "pins" / "expected.json")
    checked = 0
    for kind in ("graphs", "functions"):
        for graph_id, body in testcase[kind].items():
            for item in body["nodes"]:
                wanted = [
                    pin[1]
                    for pin in expected[kind][graph_id][item["id"]]
                    if pin[0] == "exec_output"
                ]
                found = exec_outputs(DESCRIPTORS[item["type"]], item.get("config", {}))
                assert found == wanted, item["id"]
                checked += 1
    assert checked > 20
    rule = {
        "as": "exec_outputs",
        "from": "config_items",
        "config": "names",
        "id": "on_{name}",
        "skip": 1,
    }
    descriptor = {"exec": {"inputs": ["in"], "outputs": ["then"]}, "dynamic_pins": [rule]}
    names = [
        {"name": "skipped"},
        {"name": "a"},
        {"name": "not valid"},
        {"name": "a"},
        "b",
        {"name": "c"},
    ]
    assert exec_outputs(descriptor, {"names": names}) == ["then", "on_a", "on_", "on_c"]
    assert exec_outputs(descriptor, {"names": "no list"}) == ["then"]
