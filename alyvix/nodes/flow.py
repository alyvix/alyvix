# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Flow nodes: start, functions, branches, loops, failures, waiting.

`flow.comment`, `flow.reroute` and `flow.reroute_exec` have no implementation: the flow never
reaches them.
"""

import re

from alyvix.flow import NodeContext, NodeFailure
from alyvix.flow.errors import BreakLoop, Return, UnhandledFailure
from alyvix.nodes.registry import Registry

NODES = Registry()

# A rule of dynamic pins gives at most this many pins (spec/README.md).
_MAX_OUTPUTS = 256
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]*")


@NODES.node("flow.start")
def start(ctx: NodeContext) -> str:
    return "then"


@NODES.node("flow.function_entry")
def function_entry(ctx: NodeContext) -> str:
    for pin, value in ctx.arguments.items():
        ctx.set_output(pin, value)
    return "then"


@NODES.node("flow.return")
def return_(ctx: NodeContext) -> None:
    function = ctx.current_function
    if function is None:
        raise NodeFailure("return_outside_function", "A Return node works only in a function.")
    raise Return({pin.id: ctx.input(pin.id, as_type=pin.type) for pin in function.outputs})


@NODES.node("flow.call_function")
def call_function(ctx: NodeContext) -> str:
    function = ctx.function(ctx.setting("function", str))
    arguments = {pin.id: ctx.input(pin.id, as_type=pin.type) for pin in function.inputs}
    for pin, value in ctx.call(function.id, arguments).items():
        ctx.set_output(pin, value)
    return "then"


@NODES.node("flow.if")
def if_(ctx: NodeContext) -> str:
    return "true" if ctx.typed("condition", bool) else "false"


@NODES.node("flow.switch")
def switch(ctx: NodeContext) -> str:
    value = ctx.typed("value", str)
    cases = ctx.setting("cases", list)[:_MAX_OUTPUTS]
    return f"case_{cases.index(value)}" if value in cases else "default"


@NODES.node("flow.sequence")
def sequence(ctx: NodeContext) -> None:
    for index in range(min(ctx.setting("count", int), _MAX_OUTPUTS)):
        ctx.run_output(f"then_{index}")


@NODES.node("flow.for_each")
def for_each(ctx: NodeContext) -> str:
    for index, item in enumerate(ctx.typed("items", list)):
        ctx.set_output("item", item)
        ctx.set_output("index", index)
        try:
            ctx.run_output("body", iteration=index)
        except BreakLoop:
            break
    return "completed"


@NODES.node("flow.for_range")
def for_range(ctx: NodeContext) -> str:
    step = ctx.typed("step", int)
    if step == 0:
        raise NodeFailure("step_is_zero", "The step of a For range cannot be zero.")
    for index in range(ctx.typed("start", int), ctx.typed("end", int), step):
        ctx.set_output("index", index)
        try:
            ctx.run_output("body", iteration=index)
        except BreakLoop:
            break
    return "completed"


@NODES.node("flow.while")
def while_(ctx: NodeContext) -> str:
    limit = ctx.typed("max_iterations", int)
    index = 0
    while ctx.typed("condition", bool):
        if index >= limit:
            raise NodeFailure("max_iterations", f"The loop did not end after {limit} iterations.")
        ctx.set_output("index", index)
        try:
            ctx.run_output("body", iteration=index)
        except BreakLoop:
            break
        index += 1
        # The condition is computed again for each turn.
        ctx.refresh()
    return "completed"


@NODES.node("flow.break_loop")
def break_loop(ctx: NodeContext) -> None:
    if not ctx.in_loop:
        raise NodeFailure("break_outside_loop", "A Break loop node works only in a loop.")
    raise BreakLoop


@NODES.node("flow.try")
def try_(ctx: NodeContext) -> str:
    # `finally` is where the flow goes on, with or without a failure in the body. A failure in
    # the nodes of on_error is a new failure and goes up.
    try:
        ctx.run_output("body")
    except UnhandledFailure as unhandled:
        ctx.set_output("error_code", unhandled.failure.code)
        ctx.set_output("error_message", unhandled.failure.message)
        ctx.run_output("on_error")
    return "finally"


@NODES.node("flow.fail")
def fail(ctx: NodeContext) -> None:
    code = ctx.typed("code", str)
    raise NodeFailure(
        code if _ERROR_CODE.fullmatch(code) else "user_failure", ctx.typed("message", str)
    )


@NODES.node("flow.delay")
def delay(ctx: NodeContext) -> str:
    ctx.sleep(ctx.typed("duration", float))
    return "then"
