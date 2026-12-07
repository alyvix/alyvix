# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Utility nodes: the log of the run, the values shown in its report, and secrets."""

from alyvix.flow import NodeContext, NodeFailure, Secret
from alyvix.nodes.registry import Registry
from alyvix.perf import SpanRecorder

NODES = Registry()

_LEVELS = ("debug", "info", "warning", "error")


@NODES.node("util.log")
def log(ctx: NodeContext) -> str:
    level = ctx.typed("level", str)
    if level not in _LEVELS:
        raise NodeFailure("level_invalid", f"The level must be one of {', '.join(_LEVELS)}.")
    ctx.log(level, ctx.typed("message", str))
    return "then"


@NODES.node("util.set_output")
def set_output(ctx: NodeContext) -> str:
    name = ctx.typed("name", str)
    if not name:
        raise NodeFailure("name_empty", "The output needs a name.")
    ctx.service(SpanRecorder).set_output(ctx.position, name, ctx.input("value"))
    return "then"


@NODES.node("util.reveal_secret")
def reveal_secret(ctx: NodeContext) -> None:
    ctx.set_output("text", ctx.typed("secret", Secret).reveal())
