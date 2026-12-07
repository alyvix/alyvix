# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Utility nodes: the log of the run and secrets.

`util.set_output` comes with the recorder of the report.
"""

from alyvix.flow import NodeContext, NodeFailure, Secret
from alyvix.nodes.registry import Registry

NODES = Registry()

_LEVELS = ("debug", "info", "warning", "error")


@NODES.node("util.log")
def log(ctx: NodeContext) -> str:
    level = ctx.typed("level", str)
    if level not in _LEVELS:
        raise NodeFailure("level_invalid", f"The level must be one of {', '.join(_LEVELS)}.")
    ctx.log(level, ctx.typed("message", str))
    return "then"


@NODES.node("util.reveal_secret")
def reveal_secret(ctx: NodeContext) -> None:
    ctx.set_output("text", ctx.typed("secret", Secret).reveal())
