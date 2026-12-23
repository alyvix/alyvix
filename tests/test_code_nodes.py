# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Code nodes without a browser: reading their files, checking them against the nodes, and
running them with their measures."""

import ast
import sys
from typing import Any

import pytest
from code_cases import code_case, python, run_code
from flows import START, document, graph, node

from alyvix import flow, perf
from alyvix.flow.code import CodeInvalid, Declared, measures_in, parse, signature

ORDER = """
import time

from alyvix import node, perf

@node
def run(ctx, order_id: str, retries: int = 2) -> {"total": float, "currency": str}:
    ctx.log(f"order {order_id}, {retries} retries")
    with perf.measure("search order", warning_ms=0):
        with perf.measure("open order"):
            # Longer than one tick of the clock, so the limit of 0 is passed on every system.
            time.sleep(0.05)
    return {"total": 12, "currency": "EUR"}
"""
ORDER_PINS: dict[str, Any] = {
    "inputs": [
        {"id": "order_id", "type": "string"},
        {"id": "retries", "type": "integer", "optional": True},
    ],
    "outputs": [{"id": "total", "type": "float"}, {"id": "currency", "type": "string"}],
}


def tree(source: str) -> ast.Module:
    return parse(source, "code/n1.py")[0]


# Reading the files -----------------------------------------------------------------------------


def test_the_signature_gives_the_pins_of_the_node() -> None:
    found = signature(tree(ORDER))
    assert found.function == "run"
    assert {"inputs": found.inputs, "outputs": found.outputs} == ORDER_PINS


def test_annotations_are_types_of_the_type_system() -> None:
    source = """
import alyvix

@alyvix.node
def go(ctx, a, b: bool, c: list[int], d: dict[str, float], e: "secret", *, f: "list<string>" = []):
    pass
"""
    found = signature(tree(source))
    assert [(pin["id"], pin["type"], "optional" in pin) for pin in found.inputs] == [
        ("a", "any", False),
        ("b", "boolean", False),
        ("c", "list<integer>", False),
        ("d", "map<string,float>", False),
        ("e", "secret", False),
        ("f", "list<string>", True),
    ]
    assert found.outputs == []


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("def run(ctx):\n    pass\n", "The code needs exactly one function marked with @node."),
        ("@node\ndef a(ctx): pass\n@node\ndef b(ctx): pass\n", "exactly one function"),
        ("@node\ndef run(ctx, *rest): pass\n", "only named parameters"),
        ("@node\ndef run(): pass\n", "needs ctx as its first parameter"),
        ("@node\ndef run(ctx, a: set): pass\n", "The type of 'a' at line 2"),
        ("@node\ndef run(ctx, a: list[list[int]]): pass\n", "The type of 'a' at line 2"),
        ("@node\ndef run(ctx) -> float: pass\n", "must declare its outputs as a dict"),
        ("@node\ndef run(ctx) -> {1: int}: pass\n", "must declare its outputs as a dict"),
    ],
)
def test_a_signature_that_cannot_give_pins_is_refused(source: str, message: str) -> None:
    with pytest.raises(CodeInvalid, match=message):
        signature(tree(source))


def test_a_syntax_error_names_its_line() -> None:
    with pytest.raises(CodeInvalid, match="syntax error at line 2"):
        parse("x = 1\nif\n", "code/n1.py")
    # Found only when the code is compiled.
    with pytest.raises(CodeInvalid, match="syntax error at line 1"):
        parse("return 1\n", "code/n1.py")


def test_declared_measures_are_those_that_certainly_begin() -> None:
    source = """
from alyvix import perf
from alyvix.perf import measure

with perf.measure("first", warning_ms=10):
    with measure(name="inner"), perf.measure("second"):
        pass
if ready:
    with perf.measure("in a branch"):
        pass
for row in rows:
    with perf.measure("in a loop"):
        pass
try:
    with perf.measure("tried"):
        pass
except ValueError:
    with perf.measure("handled"):
        pass
finally:
    with perf.measure("always"):
        pass
with perf.measure(f"computed {row}"), open("f") as file:
    pass

@perf.measured("helper")
def helper():
    with perf.measure("inside a helper"):
        pass

with perf.measure("first"):
    pass
"""
    assert measures_in(tree(source), script=True) == [
        Declared("first", None),
        Declared("inner", "first"),
        Declared("second", "inner"),
        Declared("tried", None),
        Declared("always", None),
        Declared("helper", None),
    ]
    # In a node file, only the function of the node counts.
    assert measures_in(tree(ORDER), script=False) == [
        Declared("search order", None),
        Declared("open order", "search order"),
    ]


# Checking the files ----------------------------------------------------------------------------


def issues(steps: list[dict[str, Any]], code: dict[str, str] | None) -> list[tuple[str, str]]:
    main = graph([START, *steps])
    return [(issue.code, issue.message) for issue in flow.check(document(main), code)]


def test_the_validation_compares_the_node_with_its_file() -> None:
    order = python("n1", {"order_id": "A-1"}, **ORDER_PINS)
    assert issues([order], {"code/n1.py": ORDER}) == []
    assert issues([order], None) == []
    assert issues([order], {}) == [("code_missing", "The code file code/n1.py is missing.")]
    assert issues([order], {"code/n1.py": "@node\ndef run(ctx:\n"}) == [
        ("code_invalid", "The code has a syntax error at line 2.")
    ]
    changed = python("n1", {"order_id": "A-1"}, inputs=ORDER_PINS["inputs"], outputs=[])
    assert [code for code, _ in issues([changed], {"code/n1.py": ORDER})] == [
        "code_signature_mismatch"
    ]
    script = node("n2", "code.script")
    assert issues([script], {"code/n2.py": "print('hello')\n"}) == []
    assert [code for code, _ in issues([script], {"code/n2.py": "if\n"})] == ["code_invalid"]


def test_validate_lists_the_declared_measures_unless_the_setting_is_off() -> None:
    made = document(graph([START, python("n1", {"order_id": "A-1"}, **ORDER_PINS)]))
    code = {"code/n1.py": ORDER}
    assert flow.declared_measures(made, code) == [
        {"graph": "main", "node": "n1", "name": "search order"},
        {"graph": "main", "node": "n1", "name": "open order"},
    ]
    made["settings"]["measures"]["declared_from_code"] = False
    assert flow.declared_measures(made, code) == []


# Running them ----------------------------------------------------------------------------------


def test_the_function_gets_the_inputs_and_gives_the_outputs() -> None:
    case = code_case(
        [
            python("order", {"order_id": "A-1"}, **ORDER_PINS),
            node("show_total", "util.set_output", inputs={"name": "total"}),
            node("show_currency", "util.set_output", inputs={"name": "currency"}),
        ],
        {"code/order.py": ORDER},
        ["order.total => show_total.value", "order.currency => show_currency.value"],
    )
    done = run_code(case)
    assert done.outcome.exit == "warning"
    assert done.outputs() == {"total": 12.0, "currency": "EUR"}
    assert done.logs() == ["order A-1, 2 retries"]
    assert done.details() == [
        ("search order", "warning", "Python code order"),
        ("open order", "ok", "search order"),
    ]
    measure = done.span("search order")
    assert measure["ref"] == {"graph": "main", "node": "order", "detail": "search order"}
    assert measure["warning_ms"] == 0
    assert done.span("Python code order")["status"] == "warning"


def test_an_error_of_the_code_fails_the_node_with_its_kind_and_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = """
from alyvix import node, perf

@node
def run(ctx) -> {}:
    with perf.measure("before"):
        pass
    if ctx.params["wanted"]:
        with perf.measure("in a branch"):
            pass
    raise ValueError("the order is missing")
    with perf.measure("after"):
        with perf.measure("inside after"):
            pass
"""
    case = code_case(
        [python("n1")],
        {"code/n1.py": source},
        parameters=[{"name": "wanted", "type": "boolean", "default": False}],
    )
    done = run_code(case)
    # The text of the error may hold any value: it stays out of the message.
    assert (done.outcome.error_code, done.outcome.error_message) == (
        "code_error",
        "The code stopped with ValueError at line 11 of code/n1.py.",
    )
    assert done.details() == [
        ("before", "ok", "Python code 1"),
        ("after", "not_executed", "Python code 1"),
        ("inside after", "not_executed", "after"),
    ]
    assert done.span("Python code 1")["status"] == "failed"
    # The whole trace is in the technical log only.
    assert "the order is missing" in caplog.text


def test_a_failure_that_the_code_handles_does_not_fail_the_node() -> None:
    source = """
from alyvix import node, perf

@node
def run(ctx) -> {}:
    try:
        with perf.measure("tried"):
            perf.measure("").__enter__()
    except Exception:
        pass
"""
    done = run_code(code_case([python("n1")], {"code/n1.py": source}))
    assert done.outcome.exit == "ok"
    assert done.details() == [("tried", "failed", "Python code 1")]
    assert done.span("Python code 1")["status"] == "ok"


def test_a_measure_that_runs_again_gets_a_key() -> None:
    source = """
from alyvix import perf

for number in range(3):
    with perf.measure("row"):
        perf.mark("seen")
for order in ("a", "b"):
    with perf.measure("order", key=order):
        pass
"""
    done = run_code(code_case([node("n1", "code.script")], {"code/n1.py": source}))
    assert done.outcome.exit == "ok"
    keys = [(span["name"], span["iteration"]) for span in done.spans if span["kind"] == "detail"]
    assert keys == [
        ("row", []),
        ("seen", []),
        ("row", [1]),
        ("seen", []),
        ("row", [2]),
        ("seen", []),
        ("order", ["a"]),
        ("order", ["b"]),
    ]
    assert done.span("seen")["attributes"] == {"mark": True}


def test_children_off_hides_the_spans_of_the_code() -> None:
    source = "from alyvix import perf\nwith perf.measure('hidden'):\n    pass\n"
    step = {**node("n1", "code.script"), "measure": {"enabled": True, "children": False}}
    done = run_code(code_case([step], {"code/n1.py": source}))
    assert done.outcome.exit == "ok"
    assert done.details() == []


def test_a_script_is_the_main_module_and_sees_the_variables() -> None:
    source = """
from alyvix import perf

assert __name__ == "__main__"
perf.measured("decorated")(lambda: None)()
"""
    done = run_code(code_case([node("n1", "code.script")], {"code/n1.py": source}))
    assert done.outcome.exit == "ok"
    assert done.details() == [("decorated", "ok", "Script 1")]


def test_the_variables_of_the_test_case_are_read_and_written() -> None:
    source = """
from alyvix import node

@node
def run(ctx) -> {}:
    ctx.set_variable("count", ctx.variable("count") + 1)
"""
    show = node("show", "util.set_output", inputs={"name": "count", "value": {"var": "count"}})
    case = code_case(
        [python("n1"), show],
        {"code/n1.py": source},
        variables=[{"name": "count", "type": "integer", "default": 1}],
    )
    assert run_code(case).outputs() == {"count": 2}


def test_code_lib_is_importable_only_while_the_code_runs() -> None:
    source = """
from alyvix import node
import helpers_of_the_case

@node
def run(ctx) -> {"value": int}:
    return {"value": helpers_of_the_case.double(21)}
"""
    case = code_case(
        [
            python("n1", outputs=[{"id": "value", "type": "integer"}]),
            node("show", "util.set_output", inputs={"name": "value"}),
        ],
        {
            "code/n1.py": source,
            "code/lib/helpers_of_the_case.py": "def double(number):\n    return 2 * number\n",
        },
        ["n1.value => show.value"],
    )
    finders = list(sys.meta_path)
    assert run_code(case).outputs() == {"value": 42}
    assert "helpers_of_the_case" not in sys.modules
    assert sys.meta_path == finders


def test_a_broken_module_of_code_lib_names_its_line() -> None:
    case = code_case(
        [node("n1", "code.script")],
        {"code/n1.py": "import broken_helper\n", "code/lib/broken_helper.py": "x = (\n"},
    )
    done = run_code(case)
    assert done.outcome.error_message == (
        "The code stopped with SyntaxError at line 1 of code/lib/broken_helper.py."
    )
    assert "broken_helper" not in sys.modules


def test_outputs_must_be_returned_with_their_types() -> None:
    for body, code in (
        ("return 3", "code_result_invalid"),
        ("return {}", "output_missing"),
        ("return {'total': 'many'}", "type_mismatch"),
    ):
        source = (
            f"from alyvix import node\n@node\ndef run(ctx) -> {{'total': float}}:\n    {body}\n"
        )
        step = python("n1", outputs=[{"id": "total", "type": "float"}])
        done = run_code(code_case([step], {"code/n1.py": source}))
        assert done.outcome.error_code == code


def test_the_functions_for_code_work_only_while_a_code_node_runs() -> None:
    with pytest.raises(RuntimeError, match="only in the code of a code node"), perf.measure("x"):
        pass


def test_code_nested_too_deeply_is_refused_and_does_not_stop_the_program() -> None:
    with pytest.raises(CodeInvalid, match="nested too deeply"):
        parse("x = a" + ".b" * 200_000, "code/n1.py")
