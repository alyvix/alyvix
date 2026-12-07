# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Text nodes and conversions.

Regular expressions are those of the Python `re` module. A length counts Unicode code points.
"""

import math
import re
from datetime import datetime

from alyvix.flow import NodeContext, NodeFailure, TypeMismatch, render, to_text
from alyvix.flow.values import type_name
from alyvix.nodes.registry import Registry

NODES = Registry()

# A rule of dynamic pins gives at most this many pins (alyvix/spec/README.md).
_MAX_INPUTS = 256
_BOOLEANS = {"true": True, "false": False}


def _pattern(ctx: NodeContext) -> re.Pattern[str]:
    flags = re.IGNORECASE if ctx.typed("ignore_case", bool) else 0
    try:
        return re.compile(ctx.typed("pattern", str), flags)
    except re.error:
        raise NodeFailure("pattern_invalid", "The regular expression is not valid.") from None


@NODES.node("string.format")
def format_(ctx: NodeContext) -> None:
    missing = object()

    def value(name: str) -> object:
        found = ctx.input(name, missing, as_type="any")
        # A name without a value stays in the text as it is written.
        return "${" + name + "}" if found is missing else found

    try:
        ctx.set_output("text", render(ctx.typed("template", str), value))
    except TypeMismatch as error:
        raise NodeFailure("type_mismatch", f"A place of the template: {error}.") from None


@NODES.node("string.concat")
def concat(ctx: NodeContext) -> None:
    count = min(ctx.setting("count", int), _MAX_INPUTS)
    texts = [str(ctx.input(f"text_{index}", as_type="string")) for index in range(count)]
    ctx.set_output("text", ctx.typed("separator", str).join(texts))


@NODES.node("string.replace")
def replace(ctx: NodeContext) -> None:
    text, search = ctx.typed("text", str), ctx.typed("search", str)
    replacement = ctx.typed("replacement", str)
    if not ctx.typed("regex", bool):
        # An empty search finds nothing to replace.
        ctx.set_output("text", text.replace(search, replacement) if search else text)
        return
    try:
        pattern = re.compile(search)
    except re.error:
        raise NodeFailure("pattern_invalid", "The regular expression is not valid.") from None
    try:
        ctx.set_output("text", pattern.sub(replacement, text))
    except re.error:
        raise NodeFailure(
            "replacement_invalid", "The replacement is not valid for this regular expression."
        ) from None


@NODES.node("string.split")
def split(ctx: NodeContext) -> None:
    text, separator = ctx.typed("text", str), ctx.typed("separator", str)
    # An empty separator cuts between every two characters.
    ctx.set_output("parts", text.split(separator) if separator else list(text))


@NODES.node("string.regex_match")
def regex_match(ctx: NodeContext) -> None:
    pattern = _pattern(ctx)
    ctx.set_output("matched", pattern.search(ctx.typed("text", str)) is not None)


@NODES.node("string.regex_extract")
def regex_extract(ctx: NodeContext) -> None:
    pattern = _pattern(ctx)
    group = ctx.typed("group", int)
    if not 0 <= group <= pattern.groups:
        raise NodeFailure("group_out_of_range", f"The regular expression has no group {group}.")
    match = pattern.search(ctx.typed("text", str))
    # A group that took no part in the match is not found.
    value = match[group] if match is not None else None
    ctx.set_output("value", value or "")
    ctx.set_output("found", value is not None)


@NODES.node("string.length")
def length(ctx: NodeContext) -> None:
    ctx.set_output("length", len(ctx.typed("text", str)))


# The input `value` of a conversion has the type `T`, which the interpreter does not check: the
# nodes below take the types of their descriptor. A whole number is taken where a float is,
# because a literal on a pin of type `T` is not converted.


def _wrong_type(value: object) -> NodeFailure:
    return NodeFailure(
        "type_mismatch", f"A value of type {type_name(value)} cannot be converted by this node."
    )


def _conversion_failed(kind: str) -> NodeFailure:
    return NodeFailure("conversion_failed", f"The value is not {kind}.")


@NODES.node("convert.to_string")
def to_string(ctx: NodeContext) -> None:
    value = ctx.input("value")
    if not isinstance(value, int | float | str | datetime):
        raise _wrong_type(value)
    ctx.set_output("text", to_text(value))


@NODES.node("convert.to_integer")
def to_integer(ctx: NodeContext) -> None:
    value = ctx.input("value")
    if not isinstance(value, int | float | str):
        raise _wrong_type(value)
    try:
        # A float loses its decimals: 2.9 gives 2 and -2.9 gives -2.
        ctx.set_output("result", int(value))
    except (ValueError, OverflowError):
        raise _conversion_failed("a whole number") from None


@NODES.node("convert.to_float")
def to_float(ctx: NodeContext) -> None:
    value = ctx.input("value")
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise _wrong_type(value)
    try:
        result = float(value)
    except (ValueError, OverflowError):
        raise _conversion_failed("a number") from None
    if not math.isfinite(result):
        raise _conversion_failed("a finite number")
    ctx.set_output("result", result)


@NODES.node("convert.to_boolean")
def to_boolean(ctx: NodeContext) -> None:
    value = ctx.input("value")
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise _wrong_type(value)
    if not isinstance(value, str):
        ctx.set_output("result", value != 0)
        return
    result = _BOOLEANS.get(value.strip().lower())
    if result is None:
        raise _conversion_failed("true or false")
    ctx.set_output("result", result)
