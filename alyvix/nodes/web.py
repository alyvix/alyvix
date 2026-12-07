# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Web nodes. Each one is an action of `alyvix.web.actions` on the browser of the run."""

from alyvix.flow import NodeContext
from alyvix.nodes.registry import Registry
from alyvix.web import DEFAULT_TIMEOUT_MS, Timing, WebSession, WebTimeout, actions

NODES = Registry()


def _timeout_ms(ctx: NodeContext) -> float:
    """The time the node may still wait, for the browser library."""
    remaining = ctx.remaining_ms()
    if remaining is None:
        return DEFAULT_TIMEOUT_MS
    if remaining <= 0:
        raise WebTimeout("web_timeout", "There was no time left for this step.")
    # For the library, zero means "no limit".
    return max(remaining, 1.0)


def _measured(ctx: NodeContext, timing: Timing) -> None:
    if timing.browser_ms is not None:
        ctx.timed(timing.browser_ms)


@NODES.node("web.goto")
def goto(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    timing = actions.goto(
        ctx.service(WebSession),
        url,
        wait_until=ctx.typed("wait_until", str),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"
