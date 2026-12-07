# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Data nodes: variables, parameters, literals, lists, maps, JSON, time and random values.

A node never changes a value in place: `list.append` gives a new list.
"""

import json
import re
import secrets
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alyvix.flow import NodeContext, NodeFailure, TypeMismatch, convert
from alyvix.nodes.registry import Registry

NODES = Registry()

# A rule of dynamic pins gives at most this many pins (alyvix/spec/README.md).
_MAX_INPUTS = 256
# The longest text `random.string` makes: enough for any name or password, and a test case
# cannot ask for a text that fills the memory.
_MAX_RANDOM_LENGTH = 100_000
# A path of `json.get`: keys and [index] steps, such as items[0].name or [2].
_PATH = re.compile(r"(?:[^.\[\]]+|\[-?\d{1,18}\])(?:\.[^.\[\]]+|\[-?\d{1,18}\])*")
_STEP = re.compile(r"\[(-?\d+)\]|([^.\[\]]+)")


@NODES.node("data.get_variable")
def get_variable(ctx: NodeContext) -> None:
    ctx.set_output("value", ctx.variable(ctx.setting("variable", str)))


@NODES.node("data.set_variable")
def set_variable(ctx: NodeContext) -> str:
    stored = ctx.set_variable(ctx.setting("variable", str), ctx.input("value"))
    ctx.set_output("value", stored)
    return "then"


@NODES.node("data.get_parameter")
def get_parameter(ctx: NodeContext) -> None:
    ctx.set_output("value", ctx.parameter(ctx.setting("parameter", str)))


@NODES.node("data.literal")
def literal(ctx: NodeContext) -> None:
    kind = ctx.setting("type", str)
    try:
        ctx.set_output("value", convert(ctx.config.get("value"), kind, literal=True))
    except TypeMismatch as error:
        raise NodeFailure("type_mismatch", f"The value of the literal: {error}.") from None


@NODES.node("data.make_list")
def make_list(ctx: NodeContext) -> None:
    count = min(ctx.setting("count", int), _MAX_INPUTS)
    ctx.set_output("list", [ctx.input(f"item_{index}") for index in range(count)])


@NODES.node("data.make_map")
def make_map(ctx: NodeContext) -> None:
    keys = ctx.setting("keys", list)[:_MAX_INPUTS]
    if not all(isinstance(key, str) for key in keys):
        raise NodeFailure("config_invalid", "The setting 'keys' of the node is not valid.")
    ctx.set_output("map", {key: ctx.input(f"value_{index}") for index, key in enumerate(keys)})


@NODES.node("list.get")
def list_get(ctx: NodeContext) -> None:
    items = ctx.typed("list", list)
    index = ctx.typed("index", int)
    if not -len(items) <= index < len(items):
        raise NodeFailure(
            "index_out_of_range", f"The list has {len(items)} items: there is no item {index}."
        )
    ctx.set_output("item", items[index])


@NODES.node("list.append")
def list_append(ctx: NodeContext) -> None:
    ctx.set_output("list", [*ctx.typed("list", list), ctx.input("item")])


@NODES.node("list.length")
def list_length(ctx: NodeContext) -> None:
    ctx.set_output("length", len(ctx.typed("list", list)))


@NODES.node("map.get")
def map_get(ctx: NodeContext) -> None:
    values = ctx.typed("map", dict)
    key = ctx.typed("key", str)
    # Without the key and without a default, `value` has no value: a node that reads it fails.
    missing = object()
    value = values[key] if key in values else ctx.input("default", missing)
    if value is not missing:
        ctx.set_output("value", value)
    ctx.set_output("found", key in values)


@NODES.node("map.keys")
def map_keys(ctx: NodeContext) -> None:
    ctx.set_output("keys", list(ctx.typed("map", dict)))


@NODES.node("json.parse")
def json_parse(ctx: NodeContext) -> None:
    try:
        value = json.loads(ctx.typed("text", str), parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise NodeFailure("json_invalid", "The text is not valid JSON.") from None
    ctx.set_output("value", value)


def _no_constant(name: str) -> object:
    # NaN and Infinity are not JSON, although the parser of the standard library takes them.
    raise ValueError(name)


@NODES.node("json.get")
def json_get(ctx: NodeContext) -> None:
    value = ctx.input("value")
    path = ctx.typed("path", str)
    if path and not _PATH.fullmatch(path):
        raise NodeFailure("path_invalid", "The path is not valid: write it as items[0].name.")
    found = True
    for step in _STEP.finditer(path):
        index, key = step[1], step[2]
        if index is not None and isinstance(value, list) and -len(value) <= int(index) < len(value):
            value = value[int(index)]
        elif key is not None and isinstance(value, dict) and key in value:
            value = value[key]
        else:
            value, found = None, False
            break
    ctx.set_output("value", value)
    ctx.set_output("found", found)


@NODES.node("time.now")
def time_now(ctx: NodeContext) -> None:
    ctx.set_output("value", datetime.now(UTC))


@NODES.node("time.format")
def time_format(ctx: NodeContext) -> None:
    value = ctx.typed("value", datetime)
    name = ctx.typed("timezone", str)
    try:
        zone = ZoneInfo(name)
    # A name that is not a path of the database, or too long for the file system.
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise NodeFailure("timezone_unknown", f"The time zone '{name}' is not known.") from None
    try:
        text = value.astimezone(zone).strftime(ctx.typed("format", str))
    except ValueError:
        raise NodeFailure("format_invalid", "The format of the date is not valid.") from None
    ctx.set_output("text", text)


@NODES.node("random.integer")
def random_integer(ctx: NodeContext) -> None:
    low, high = ctx.typed("min", int), ctx.typed("max", int)
    if low > high:
        raise NodeFailure("range_invalid", "The minimum is larger than the maximum.")
    ctx.set_output("value", low + secrets.randbelow(high - low + 1))


@NODES.node("random.string")
def random_string(ctx: NodeContext) -> None:
    length, alphabet = ctx.typed("length", int), ctx.typed("alphabet", str)
    if not 0 <= length <= _MAX_RANDOM_LENGTH:
        raise NodeFailure(
            "length_invalid", f"The length must be between 0 and {_MAX_RANDOM_LENGTH}."
        )
    if not alphabet:
        raise NodeFailure("alphabet_empty", "The alphabet has no characters.")
    ctx.set_output("value", "".join(secrets.choice(alphabet) for _ in range(length)))
