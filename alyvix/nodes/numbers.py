# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Math, comparison and logic nodes.

A boolean is not a number here. The result of `math.add` and of the other nodes with numbers
of type `T` follows the inputs: two whole numbers give a whole number, otherwise a float.
"""

import math
import operator
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, TypeGuard

from alyvix.flow import Implementation, NodeContext, NodeFailure
from alyvix.flow.values import type_name
from alyvix.nodes.registry import Registry

NODES = Registry()

# Rounding to more digits than this keeps every float as it is, and to fewer gives zero.
_ROUND_DIGITS = 400

type _Number = int | float


def _is_number(value: object) -> TypeGuard[_Number]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _number_input(ctx: NodeContext, pin: str) -> _Number:
    """A data input of type `T` that must be a number."""
    value = ctx.input(pin)
    if not _is_number(value):
        raise NodeFailure(
            "type_mismatch",
            f"The input '{pin}' needs a number, not a value of type {type_name(value)}.",
        )
    return value


def _calculate(operation: Callable[[Any, Any], Any], a: _Number, b: _Number) -> _Number:
    """`operation` on two whole numbers, or else on two floats. A result too large for a float
    is a failure."""
    try:
        whole = isinstance(a, int) and isinstance(b, int)
        result: _Number = operation(a, b) if whole else operation(float(a), float(b))
    except OverflowError:
        result = math.inf
    if isinstance(result, float) and not math.isfinite(result):
        raise NodeFailure("number_out_of_range", "The result is too large to be a number.")
    return result


def _arithmetic(operation: Callable[[Any, Any], Any]) -> Implementation:
    def run(ctx: NodeContext) -> None:
        a, b = _number_input(ctx, "a"), _number_input(ctx, "b")
        ctx.set_output("result", _calculate(operation, a, b))

    return run


for _id, _operation in (
    ("math.add", operator.add),
    ("math.sub", operator.sub),
    ("math.mul", operator.mul),
    ("math.min", min),
    ("math.max", max),
):
    NODES.node(_id)(_arithmetic(_operation))


@NODES.node("math.div")
def div(ctx: NodeContext) -> None:
    a, b = ctx.typed("a", float), ctx.typed("b", float)
    if b == 0:
        raise NodeFailure("division_by_zero", "A number cannot be divided by zero.")
    ctx.set_output("result", _calculate(operator.truediv, a, b))


@NODES.node("math.mod")
def mod(ctx: NodeContext) -> None:
    a, b = ctx.typed("a", int), ctx.typed("b", int)
    if b == 0:
        raise NodeFailure("division_by_zero", "A number cannot be divided by zero.")
    # The remainder has the sign of the divisor, as in Python: -7 mod 3 is 2.
    ctx.set_output("result", a % b)


@NODES.node("math.round")
def round_(ctx: NodeContext) -> None:
    value = Decimal(repr(ctx.typed("value", float)))
    digits = max(-_ROUND_DIGITS, min(ctx.typed("digits", int), _ROUND_DIGITS))
    # Half away from zero, on the number as it is written: 2.675 gives 2.68. With more digits
    # than the number has, it stays as it is.
    with suppress(InvalidOperation):
        value = value.quantize(Decimal(f"1e{-digits}"), ROUND_HALF_UP)
    ctx.set_output("result", float(value))


@NODES.node("compare.eq")
def eq(ctx: NodeContext) -> None:
    ctx.set_output("result", _equal(ctx.input("a"), ctx.input("b")))


@NODES.node("compare.ne")
def ne(ctx: NodeContext) -> None:
    ctx.set_output("result", not _equal(ctx.input("a"), ctx.input("b")))


def _equal(a: object, b: object) -> bool:
    """Values of different types are not equal; a whole number and a float are compared as
    numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_equal, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(item, b[key]) for key, item in a.items())
    return a == b


def _order(test: Callable[[Any, Any], bool]) -> Implementation:
    def run(ctx: NodeContext) -> None:
        a, b = ctx.input("a"), ctx.input("b")
        if not (
            (_is_number(a) and _is_number(b))
            or (isinstance(a, str) and isinstance(b, str))
            or (isinstance(a, datetime) and isinstance(b, datetime))
        ):
            raise NodeFailure(
                "type_mismatch",
                f"A value of type {type_name(a)} cannot be compared with a value of type "
                f"{type_name(b)}: two numbers, two texts or two dates are needed.",
            )
        ctx.set_output("result", test(a, b))

    return run


for _id, _test in (
    ("compare.lt", operator.lt),
    ("compare.le", operator.le),
    ("compare.gt", operator.gt),
    ("compare.ge", operator.ge),
):
    NODES.node(_id)(_order(_test))


@NODES.node("logic.and")
def and_(ctx: NodeContext) -> None:
    ctx.set_output("result", ctx.typed("a", bool) and ctx.typed("b", bool))


@NODES.node("logic.or")
def or_(ctx: NodeContext) -> None:
    ctx.set_output("result", ctx.typed("a", bool) or ctx.typed("b", bool))


@NODES.node("logic.not")
def not_(ctx: NodeContext) -> None:
    ctx.set_output("result", not ctx.typed("value", bool))
