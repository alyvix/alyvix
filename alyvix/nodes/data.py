# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Data nodes: variables and parameters."""

from alyvix.flow import NodeContext
from alyvix.nodes.registry import Registry

NODES = Registry()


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
