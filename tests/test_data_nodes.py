# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The data and utility nodes of `alyvix.nodes`, each on a small test case."""

import sys
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from flows import START, Outcome, document, graph, node, run
from specs import NODES, load_json

from alyvix.nodes import builtin

NOON = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
PASSWORD = [{"name": "password", "type": "secret"}]
SECRETS = {"password": "hunter2"}


def literal(value: object) -> dict[str, object]:
    """An input source with a literal value; also for a value that is a map."""
    return {"value": value}


def evaluate(
    kind: str,
    inputs: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    outputs: tuple[str, ...] = ("result",),
) -> Outcome:
    """Run a node whose outputs a test.record node (one output) or a test.pair node (two
    outputs) reads."""
    fields = {} if config is None else {"config": config}
    reader, pins = ("test.record", ("value",)) if len(outputs) == 1 else ("test.pair", ("a", "b"))
    edges = [f"n.{out} => r.{pin}" for out, pin in zip(outputs, pins, strict=True)]
    main = graph(
        [START, node("n", kind, inputs=inputs, **fields), node("r", reader)],
        ["start.then -> r", *edges],
    )
    return run(document(main, parameters=PASSWORD), secrets=SECRETS)


# Each node with normal values ---------------------------------------------------------------

CASES: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None, tuple[str, ...], object]] = [
    # Literals, lists and maps.
    ("data.literal", None, {"type": "integer", "value": 5}, ("value",), 5),
    ("data.literal", None, {"type": "float", "value": 5}, ("value",), 5.0),
    (
        "data.literal",
        None,
        {"type": "datetime", "value": "2026-12-07T13:00+01:00"},
        ("value",),
        NOON,
    ),
    ("data.literal", None, {"type": "list<float>", "value": [1, 2]}, ("value",), [1.0, 2.0]),
    (
        "data.make_list",
        {"item_0": 1, "item_1": "a", "item_2": True},
        {"count": 3},
        ("list",),
        [1, "a", True],
    ),
    ("data.make_list", None, {"count": 0}, ("list",), []),
    (
        "data.make_map",
        {"value_0": 1, "value_1": literal({"x": 2})},
        {"keys": ["a", "b"]},
        ("map",),
        {"a": 1, "b": {"x": 2}},
    ),
    ("list.get", {"list": [10, 20, 30], "index": 1}, None, ("item",), 20),
    ("list.get", {"list": [10, 20, 30], "index": -1}, None, ("item",), 30),
    ("list.append", {"list": [1], "item": 2}, None, ("list",), [1, 2]),
    ("list.append", {"list": [], "item": "x"}, None, ("list",), ["x"]),
    ("list.length", {"list": [1, 2, 3]}, None, ("length",), 3),
    ("map.get", {"map": literal({"a": 1}), "key": "a"}, None, ("value", "found"), (1, True)),
    (
        "map.get",
        {"map": literal({"a": 1}), "key": "b", "default": 0},
        None,
        ("value", "found"),
        (0, False),
    ),
    ("map.keys", {"map": literal({"b": 1, "a": 2})}, None, ("keys",), ["b", "a"]),
    # Text.
    (
        "string.format",
        {"template": "${user} has ${n} of ${items}, ${nobody}", "user": "ada", "n": 2.0},
        None,
        ("text",),
        "ada has 2.0 of ${items}, ${nobody}",
    ),
    (
        "string.format",
        {
            "template": "${items} ${map} ${none}",
            "items": [1, "x"],
            "map": literal({}),
            "none": None,
        },
        None,
        ("text",),
        '[1, "x"] {} null',
    ),
    (
        "string.concat",
        {"text_0": "a", "text_1": "b", "text_2": "c", "separator": "-"},
        {"count": 3},
        ("text",),
        "a-b-c",
    ),
    ("string.concat", {"text_0": "a", "text_1": "b"}, {"count": 2}, ("text",), "ab"),
    ("string.replace", {"text": "a.b.c", "search": "."}, None, ("text",), "abc"),
    ("string.replace", {"text": "a.b", "search": ".", "replacement": "-"}, None, ("text",), "a-b"),
    ("string.replace", {"text": "abc", "search": "", "replacement": "-"}, None, ("text",), "abc"),
    (
        "string.replace",
        {"text": "a1 b22", "search": r"(\w)(\d+)", "replacement": r"\2\1", "regex": True},
        None,
        ("text",),
        "1a 22b",
    ),
    ("string.split", {"text": "a,b,,c", "separator": ","}, None, ("parts",), ["a", "b", "", "c"]),
    ("string.split", {"text": "abc", "separator": ""}, None, ("parts",), ["a", "b", "c"]),
    ("string.split", {"text": "", "separator": ","}, None, ("parts",), [""]),
    ("string.regex_match", {"text": "Hello", "pattern": "^h"}, None, ("matched",), False),
    (
        "string.regex_match",
        {"text": "Hello", "pattern": "^h", "ignore_case": True},
        None,
        ("matched",),
        True,
    ),
    (
        "string.regex_extract",
        {"text": "Order 1234 sent", "pattern": r"order (\d+)", "group": 1, "ignore_case": True},
        None,
        ("value", "found"),
        ("1234", True),
    ),
    (
        "string.regex_extract",
        {"text": "Order 1234 sent", "pattern": r"Order \d+"},
        None,
        ("value", "found"),
        ("Order 1234", True),
    ),
    (
        "string.regex_extract",
        {"text": "nothing", "pattern": r"\d+"},
        None,
        ("value", "found"),
        ("", False),
    ),
    (
        "string.regex_extract",
        {"text": "b", "pattern": "(a)|b", "group": 1},
        None,
        ("value", "found"),
        ("", False),
    ),
    ("string.length", {"text": "héllo"}, None, ("length",), 5),
    # Numbers: the result follows the inputs.
    ("math.add", {"a": 2, "b": 3}, None, ("result",), 5),
    ("math.add", {"a": 2, "b": 0.5}, None, ("result",), 2.5),
    ("math.add", {"a": 1.5, "b": 1.5}, None, ("result",), 3.0),
    ("math.add", {"a": 10**30, "b": 1}, None, ("result",), 10**30 + 1),
    ("math.sub", {"a": 5, "b": 7}, None, ("result",), -2),
    ("math.mul", {"a": 3, "b": 2.0}, None, ("result",), 6.0),
    ("math.min", {"a": 2, "b": 3}, None, ("result",), 2),
    ("math.min", {"a": 2, "b": 3.5}, None, ("result",), 2.0),
    ("math.max", {"a": 2, "b": 3.5}, None, ("result",), 3.5),
    ("math.div", {"a": 7, "b": 2}, None, ("result",), 3.5),
    ("math.div", {"a": 6, "b": 3}, None, ("result",), 2.0),
    ("math.mod", {"a": 7, "b": 3}, None, ("result",), 1),
    ("math.mod", {"a": -7, "b": 3}, None, ("result",), 2),
    ("math.round", {"value": 2.5}, None, ("result",), 3.0),
    ("math.round", {"value": -2.5}, None, ("result",), -3.0),
    ("math.round", {"value": 2.675, "digits": 2}, None, ("result",), 2.68),
    ("math.round", {"value": 1234.5, "digits": -2}, None, ("result",), 1200.0),
    ("math.round", {"value": 1234.5, "digits": -(10**9)}, None, ("result",), 0.0),
    ("math.round", {"value": 0.1, "digits": 10**9}, None, ("result",), 0.1),
    ("math.round", {"value": 1e300}, None, ("result",), 1e300),
    # Comparisons and logic.
    ("compare.eq", {"a": 1, "b": 1.0}, None, ("result",), True),
    ("compare.eq", {"a": True, "b": 1}, None, ("result",), False),
    ("compare.eq", {"a": "1", "b": 1}, None, ("result",), False),
    ("compare.eq", {"a": [1, True], "b": [1, 1]}, None, ("result",), False),
    ("compare.eq", {"a": literal({"a": [1]}), "b": literal({"a": [1.0]})}, None, ("result",), True),
    ("compare.ne", {"a": 1, "b": 2}, None, ("result",), True),
    ("compare.ne", {"a": "x", "b": "x"}, None, ("result",), False),
    ("compare.lt", {"a": 1, "b": 2.5}, None, ("result",), True),
    ("compare.lt", {"a": "b", "b": "a"}, None, ("result",), False),
    ("compare.le", {"a": 2, "b": 2}, None, ("result",), True),
    ("compare.gt", {"a": 3, "b": 2}, None, ("result",), True),
    ("compare.ge", {"a": 2, "b": 3}, None, ("result",), False),
    ("logic.and", {"a": True, "b": False}, None, ("result",), False),
    ("logic.and", {"a": True, "b": True}, None, ("result",), True),
    ("logic.or", {"a": False, "b": True}, None, ("result",), True),
    ("logic.or", {"a": False, "b": False}, None, ("result",), False),
    ("logic.not", {"value": False}, None, ("result",), True),
    # Conversions.
    ("convert.to_string", {"value": 2.0}, None, ("text",), "2.0"),
    ("convert.to_string", {"value": True}, None, ("text",), "true"),
    ("convert.to_string", {"value": "as it is"}, None, ("text",), "as it is"),
    ("convert.to_integer", {"value": " -42 "}, None, ("result",), -42),
    ("convert.to_integer", {"value": 2.9}, None, ("result",), 2),
    ("convert.to_integer", {"value": -2.9}, None, ("result",), -2),
    ("convert.to_integer", {"value": True}, None, ("result",), 1),
    ("convert.to_float", {"value": "3.5"}, None, ("result",), 3.5),
    ("convert.to_float", {"value": 2}, None, ("result",), 2.0),
    ("convert.to_boolean", {"value": " TRUE "}, None, ("result",), True),
    ("convert.to_boolean", {"value": "false"}, None, ("result",), False),
    ("convert.to_boolean", {"value": 0}, None, ("result",), False),
    ("convert.to_boolean", {"value": 0.5}, None, ("result",), True),
    # JSON.
    ("json.parse", {"text": '{"a": [1, 2.5, null]}'}, None, ("value",), {"a": [1, 2.5, None]}),
    (
        "json.get",
        {"value": literal({"items": [{"name": "x"}]}), "path": "items[0].name"},
        None,
        ("value", "found"),
        ("x", True),
    ),
    (
        "json.get",
        {"value": literal({"items": [{"name": "x"}]}), "path": "items[-1]"},
        None,
        ("value", "found"),
        ({"name": "x"}, True),
    ),
    ("json.get", {"value": [[1, 2]], "path": "[0][1]"}, None, ("value", "found"), (2, True)),
    ("json.get", {"value": [1], "path": ""}, None, ("value", "found"), ([1], True)),
    (
        "json.get",
        {"value": literal({"a": None}), "path": "a"},
        None,
        ("value", "found"),
        (None, True),
    ),
    ("json.get", {"value": [1], "path": "[1]"}, None, ("value", "found"), (None, False)),
    ("json.get", {"value": [1], "path": "a"}, None, ("value", "found"), (None, False)),
    ("json.get", {"value": "text", "path": "a.b"}, None, ("value", "found"), (None, False)),
    # Time and random values that do not depend on chance.
    ("time.format", {"value": "2026-12-07T12:00:00Z"}, None, ("text",), "2026-12-07 12:00:00"),
    (
        "time.format",
        {"value": "2026-12-07T12:00:00Z", "format": "%d/%m/%Y %H:%M", "timezone": "Europe/Rome"},
        None,
        ("text",),
        "07/12/2026 13:00",
    ),
    ("random.integer", {"min": 5, "max": 5}, None, ("value",), 5),
    ("random.string", {"length": 3, "alphabet": "a"}, None, ("value",), "aaa"),
    ("random.string", {"length": 0}, None, ("value",), ""),
    # Secrets.
    ("util.reveal_secret", {"secret": {"param": "password"}}, None, ("text",), "hunter2"),
]


@pytest.mark.parametrize(("kind", "inputs", "config", "outputs", "expected"), CASES)
def test_a_node_gives_its_result(
    kind: str,
    inputs: dict[str, Any] | None,
    config: dict[str, Any] | None,
    outputs: tuple[str, ...],
    expected: object,
) -> None:
    outcome = evaluate(kind, inputs, config, outputs)
    assert outcome.result.ok, outcome.result.error_message
    assert outcome.seen == [expected]
    # 1 == 1.0 == True in Python: the type of the result is part of it.
    assert type(outcome.seen[0]) is type(expected)


# Each failure a node can have --------------------------------------------------------------

FAILURES: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None, tuple[str, ...], str]] = [
    ("data.literal", None, {"type": "integer", "value": "five"}, ("value",), "type_mismatch"),
    ("data.make_list", {"item_0": 1}, {"count": 2}, ("list",), "input_missing"),
    ("data.make_map", {"value_0": 1}, {"keys": [1]}, ("map",), "config_invalid"),
    ("list.get", {"list": [1], "index": 1}, None, ("item",), "index_out_of_range"),
    ("list.get", {"list": [1], "index": -2}, None, ("item",), "index_out_of_range"),
    ("list.get", {"list": "text", "index": 0}, None, ("item",), "type_mismatch"),
    ("list.append", {"list": literal({}), "item": 1}, None, ("list",), "type_mismatch"),
    ("list.length", {"list": literal({"a": 1})}, None, ("length",), "type_mismatch"),
    # Without a default, the value of a missing key cannot be read; `found` can.
    ("map.get", {"map": literal({}), "key": "a"}, None, ("value",), "output_not_set"),
    ("map.get", {"map": [1], "key": "a"}, None, ("found",), "type_mismatch"),
    ("map.keys", {"map": [1]}, None, ("keys",), "type_mismatch"),
    (
        "string.format",
        {"template": "Basic ${key}", "key": {"param": "password"}},
        None,
        ("text",),
        "type_mismatch",
    ),
    ("string.concat", {"text_0": "a", "text_1": 2}, {"count": 2}, ("text",), "type_mismatch"),
    ("string.concat", {"text_0": "a"}, {"count": 2}, ("text",), "input_missing"),
    (
        "string.replace",
        {"text": "a", "search": "(", "regex": True},
        None,
        ("text",),
        "pattern_invalid",
    ),
    (
        "string.replace",
        {"text": "a", "search": "(a)", "replacement": r"\2", "regex": True},
        None,
        ("text",),
        "replacement_invalid",
    ),
    ("string.regex_match", {"text": "a", "pattern": "["}, None, ("matched",), "pattern_invalid"),
    ("string.regex_extract", {"text": "a", "pattern": "*"}, None, ("found",), "pattern_invalid"),
    (
        "string.regex_extract",
        {"text": "a", "pattern": "(a)", "group": 2},
        None,
        ("found",),
        "group_out_of_range",
    ),
    (
        "string.regex_extract",
        {"text": "a", "pattern": "a", "group": -1},
        None,
        ("found",),
        "group_out_of_range",
    ),
    ("math.add", {"a": True, "b": 1}, None, ("result",), "type_mismatch"),
    ("math.sub", {"a": "1", "b": 1}, None, ("result",), "type_mismatch"),
    ("math.mul", {"a": 1e308, "b": 10}, None, ("result",), "number_out_of_range"),
    ("math.add", {"a": 10**400, "b": 0.5}, None, ("result",), "number_out_of_range"),
    ("math.max", {"a": 10**400, "b": 0.5}, None, ("result",), "number_out_of_range"),
    ("math.div", {"a": 1, "b": 0}, None, ("result",), "division_by_zero"),
    ("math.div", {"a": 1e308, "b": 1e-308}, None, ("result",), "number_out_of_range"),
    ("math.mod", {"a": 1, "b": 0}, None, ("result",), "division_by_zero"),
    ("compare.lt", {"a": 1, "b": "2"}, None, ("result",), "type_mismatch"),
    ("compare.ge", {"a": True, "b": False}, None, ("result",), "type_mismatch"),
    ("compare.gt", {"a": [2], "b": [1]}, None, ("result",), "type_mismatch"),
    ("convert.to_string", {"value": [1]}, None, ("text",), "type_mismatch"),
    ("convert.to_string", {"value": {"param": "password"}}, None, ("text",), "type_mismatch"),
    ("convert.to_integer", {"value": "4.5"}, None, ("result",), "conversion_failed"),
    ("convert.to_integer", {"value": "four"}, None, ("result",), "conversion_failed"),
    ("convert.to_integer", {"value": None}, None, ("result",), "type_mismatch"),
    ("convert.to_float", {"value": "nan"}, None, ("result",), "conversion_failed"),
    ("convert.to_float", {"value": "x"}, None, ("result",), "conversion_failed"),
    ("convert.to_float", {"value": 10**400}, None, ("result",), "conversion_failed"),
    ("convert.to_float", {"value": True}, None, ("result",), "type_mismatch"),
    ("convert.to_boolean", {"value": "yes"}, None, ("result",), "conversion_failed"),
    ("convert.to_boolean", {"value": True}, None, ("result",), "type_mismatch"),
    ("json.parse", {"text": "{"}, None, ("value",), "json_invalid"),
    ("json.parse", {"text": "[NaN]"}, None, ("value",), "json_invalid"),
    ("json.parse", {"text": "[" * 100_000}, None, ("value",), "json_invalid"),
    ("json.parse", {"text": "[" * 257 + "]" * 257}, None, ("value",), "json_invalid"),
    ("json.parse", {"text": "1e999"}, None, ("value",), "json_invalid"),
    ("json.get", {"value": [1], "path": "a..b"}, None, ("value",), "path_invalid"),
    ("json.get", {"value": [1], "path": "a[x]"}, None, ("value",), "path_invalid"),
    ("json.get", {"value": {"param": "password"}, "path": "a"}, None, ("value",), "type_mismatch"),
    (
        "time.format",
        {"value": NOON.isoformat(), "timezone": "Mars/Base"},
        None,
        ("text",),
        "timezone_unknown",
    ),
    (
        "time.format",
        {"value": NOON.isoformat(), "timezone": "../x"},
        None,
        ("text",),
        "timezone_unknown",
    ),
    (
        "time.format",
        {"value": NOON.isoformat(), "timezone": "x" * 300},
        None,
        ("text",),
        "timezone_unknown",
    ),
    ("random.integer", {"min": 5, "max": 4}, None, ("value",), "range_invalid"),
    ("random.integer", {"min": 0}, None, ("value",), "input_missing"),
    ("random.string", {"length": -1}, None, ("value",), "length_invalid"),
    ("random.string", {"length": 10**9}, None, ("value",), "length_invalid"),
    ("random.string", {"alphabet": ""}, None, ("value",), "alphabet_empty"),
]


@pytest.mark.parametrize(("kind", "inputs", "config", "outputs", "code"), FAILURES)
def test_a_node_fails_with_a_stable_code(
    kind: str,
    inputs: dict[str, Any] | None,
    config: dict[str, Any] | None,
    outputs: tuple[str, ...],
    code: str,
) -> None:
    outcome = evaluate(kind, inputs, config, outputs)
    assert outcome.result.error_code == code
    message = str(outcome.result.error_message)
    # One sentence for a user: no secret, no detail of the code.
    assert message.endswith(".")
    assert "hunter2" not in message
    assert "Traceback" not in message


@pytest.mark.skipif(sys.platform != "win32", reason="only the C library of Windows refuses it")
def test_a_date_format_that_the_platform_refuses_is_a_failure() -> None:
    outcome = evaluate("time.format", {"value": NOON.isoformat(), "format": "%Q"}, None, ("text",))
    assert outcome.result.error_code == "format_invalid"


# Behaviours that need more than one node ---------------------------------------------------


def test_list_append_gives_a_new_list_and_keeps_the_old_one() -> None:
    main = graph(
        [
            START,
            node("get", "data.get_variable", config={"variable": "items"}),
            node("append", "list.append", inputs={"item": 2}),
            node("r", "test.pair"),
        ],
        ["start.then -> r", "get.value => append.list", "append.list => r.a", "get.value => r.b"],
    )
    variables = [{"name": "items", "type": "list<integer>", "default": [1]}]
    assert run(document(main, variables=variables)).seen == [([1, 2], [1])]


def test_a_secret_inside_a_list_cannot_become_text() -> None:
    main = graph(
        [
            START,
            node(
                "items",
                "data.make_list",
                config={"count": 1},
                inputs={"item_0": {"param": "password"}},
            ),
            node("format", "string.format", inputs={"template": "${items}"}),
            node("r", "test.record"),
        ],
        ["start.then -> r", "items.list => format.items", "format.text => r.value"],
    )
    outcome = run(document(main, parameters=PASSWORD), secrets=SECRETS)
    assert outcome.result.error_code == "type_mismatch"
    assert "hunter2" not in str(outcome.result.error_message)


def test_dates_are_compared_as_dates() -> None:
    main = graph(
        [
            START,
            node("early", "data.literal", config={"type": "datetime", "value": NOON.isoformat()}),
            node(
                "late",
                "data.literal",
                config={"type": "datetime", "value": "2026-12-07T14:00+01:00"},
            ),
            node("lt", "compare.lt"),
            node("r", "test.record"),
        ],
        ["start.then -> r", "early.value => lt.a", "late.value => lt.b", "lt.result => r.value"],
    )
    assert run(document(main)).seen == [True]


def test_logic_and_does_not_read_its_second_input_when_the_first_is_false() -> None:
    # The second input would fail: an index out of range.
    main = graph(
        [
            START,
            node("item", "list.get", inputs={"list": [], "index": 0}),
            node("and", "logic.and", inputs={"a": False}),
            node("r", "test.record"),
        ],
        ["start.then -> r", "item.item => and.b", "and.result => r.value"],
    )
    assert run(document(main)).seen == [False]


def test_time_now_gives_the_current_time_in_utc() -> None:
    before = datetime.now(UTC)
    outcome = evaluate("time.now", outputs=("value",))
    now = outcome.seen[0]
    assert isinstance(now, datetime)
    assert now.tzinfo is UTC
    assert before <= now <= before + timedelta(seconds=5)


def test_random_values_stay_in_their_limits_and_use_the_alphabet() -> None:
    main = graph(
        [
            START,
            node("loop", "flow.for_range", inputs={"end": 60}),
            node("number", "random.integer", inputs={"min": -1, "max": 1}),
            node("text", "random.string", inputs={"alphabet": "xy"}),
            node("r", "test.pair"),
        ],
        ["start.then -> loop", "loop.body -> r", "number.value => r.a", "text.value => r.b"],
    )
    seen = cast(list[tuple[int, str]], run(document(main)).seen)
    numbers = {number for number, _ in seen}
    texts = {text for _, text in seen}
    assert numbers == {-1, 0, 1}
    assert all(len(text) == 8 and set(text) <= {"x", "y"} for text in texts)
    assert len(texts) > 1


def test_util_log_writes_a_line_with_its_level() -> None:
    main = graph(
        [
            START,
            node("a", "util.log", inputs={"message": "Disk is full.", "level": "warning"}),
            node("b", "util.log", inputs={"message": "Done."}),
            node("c", "util.log", inputs={"message": "Loud.", "level": "loud"}),
        ],
        ["start.then -> a", "a.then -> b", "b.then -> c"],
    )
    outcome = run(document(main))
    assert outcome.logs == [("warning", "Disk is full."), ("info", "Done.")]
    assert outcome.result.error_code == "level_invalid"


def test_util_log_does_not_take_a_secret() -> None:
    main = graph(
        [START, node("a", "util.log", inputs={"message": {"param": "password"}})],
        ["start.then -> a"],
    )
    outcome = run(document(main, parameters=PASSWORD), secrets=SECRETS)
    assert outcome.result.error_code == "type_mismatch"
    assert outcome.logs == []


def test_reveal_secret_takes_only_a_secret() -> None:
    main = graph(
        [
            START,
            node("text", "test.any", config={"value": "plain"}),
            node("reveal", "util.reveal_secret"),
            node("r", "test.record"),
        ],
        ["start.then -> r", "text.value => reveal.secret", "reveal.text => r.value"],
    )
    assert run(document(main)).result.error_code == "type_mismatch"
    # A literal of a secret pin is a secret.
    assert evaluate("util.reveal_secret", {"secret": "a literal"}, None, ("text",)).seen == [
        "a literal"
    ]


# Coverage of the catalog -------------------------------------------------------------------


def test_every_node_type_that_runs_has_an_implementation() -> None:
    expected = {
        descriptor["id"]
        for name in (
            "flow.json",
            "data.json",
            "util.json",
            "perf.json",
            "web.json",
            "code.json",
            "vision.json",
        )
        for descriptor in load_json(NODES / name)["nodes"]
        if not descriptor.get("editor_only", False)
    }
    implemented = set(builtin())
    assert sorted(expected - implemented) == []
    # And nothing is implemented that the editor never puts in a test case.
    assert sorted(implemented - expected) == []
