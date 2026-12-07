# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Web nodes. Each one is an action of `alyvix.web.actions` on the browser of the run."""

import time
from typing import Any

from alyvix.flow import NodeContext, NodeFailure, NodeTimeout, Secret
from alyvix.nodes.registry import Registry
from alyvix.web import DEFAULT_TIMEOUT_MS, Timing, WebSession, WebTimeout, actions, locators

NODES = Registry()

# How often `web.switch_page` looks again for a page that is not open yet.
_PAGE_POLL_MS = 100.0


def _timeout_ms(ctx: NodeContext) -> float:
    """The time the node may still wait, for the browser library."""
    remaining = ctx.remaining_ms()
    if remaining is None:
        return DEFAULT_TIMEOUT_MS
    if remaining <= 0:
        raise WebTimeout("web_timeout", "There was no time left for this step.")
    # For the library, zero means "no limit".
    return max(remaining, 1.0)


def _measured(ctx: NodeContext, timing: Timing | None) -> None:
    """Report the measure of the step, the details of its level and its watched requests."""
    if timing is None:
        return
    if timing.browser_ms is not None:
        ctx.timed(timing.browser_ms)
    for name, value in timing.details.items():
        ctx.attribute(name, value)
    for request in timing.watched:
        ctx.detail(
            request.name,
            request.started_at,
            request.duration_ms,
            warning_ms=request.warning_ms,
            critical_ms=request.critical_ms,
        )


def _session(ctx: NodeContext) -> WebSession:
    """The browser of the run, set to the detail level of this node."""
    session = ctx.service(WebSession)
    session.detail_level = ctx.detail_level
    return session


def _locator(ctx: NodeContext, pin: str = "locator") -> dict[str, Any]:
    """The locator of an input, also named in the report of the node."""
    locator = ctx.typed(pin, dict)
    ctx.attribute(pin, locators.describe(locator))
    return locator


def _optional(ctx: NodeContext, pin: str) -> Any:
    """The value of an optional input; None when nothing gives it."""
    return ctx.input(pin, None)


def _optional_locator(ctx: NodeContext) -> dict[str, Any] | None:
    return None if _optional(ctx, "locator") is None else _locator(ctx)


def _position(ctx: NodeContext) -> dict[str, Any] | None:
    position = _optional(ctx, "position")
    if position is not None and not isinstance(position, dict):
        raise NodeFailure("type_mismatch", "The input 'position' has a value of the wrong type.")
    return position


def _text(ctx: NodeContext) -> str | Secret:
    """The `value` of `web.fill` and `web.type`: a text or a secret."""
    value = ctx.input("value")
    if not isinstance(value, str | Secret):
        raise NodeFailure("type_mismatch", "The input 'value' has a value of the wrong type.")
    return value


def _strings(ctx: NodeContext, pin: str) -> list[str]:
    return [str(item) for item in ctx.typed(pin, list)]


# Navigation --------------------------------------------------------------------------------


@NODES.node("web.goto")
def goto(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    timing = actions.goto(
        _session(ctx), url, wait_until=ctx.typed("wait_until", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.expect_url")
def expect_url(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    _measured(ctx, actions.expect_url(_session(ctx), url, timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.reload")
def reload(ctx: NodeContext) -> str:
    wait_until = ctx.typed("wait_until", str)
    _measured(
        ctx, actions.reload(_session(ctx), wait_until=wait_until, timeout_ms=_timeout_ms(ctx))
    )
    return "then"


@NODES.node("web.back")
def back(ctx: NodeContext) -> str:
    wait_until = ctx.typed("wait_until", str)
    _measured(ctx, actions.back(_session(ctx), wait_until=wait_until, timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.forward")
def forward(ctx: NodeContext) -> str:
    wait_until = ctx.typed("wait_until", str)
    timing = actions.forward(_session(ctx), wait_until=wait_until, timeout_ms=_timeout_ms(ctx))
    _measured(ctx, timing)
    return "then"


# Pointer and keyboard ----------------------------------------------------------------------


@NODES.node("web.click")
def click(ctx: NodeContext) -> str:
    timing = actions.click(
        _session(ctx),
        _locator(ctx),
        button=ctx.typed("button", str),
        modifiers=_strings(ctx, "modifiers"),
        position=_position(ctx),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.dblclick")
def dblclick(ctx: NodeContext) -> str:
    timing = actions.dblclick(
        _session(ctx),
        _locator(ctx),
        button=ctx.typed("button", str),
        modifiers=_strings(ctx, "modifiers"),
        position=_position(ctx),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.hover")
def hover(ctx: NodeContext) -> str:
    timing = actions.hover(
        _session(ctx),
        _locator(ctx),
        modifiers=_strings(ctx, "modifiers"),
        position=_position(ctx),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.fill")
def fill(ctx: NodeContext) -> str:
    timing = actions.fill(
        _session(ctx),
        _locator(ctx),
        _text(ctx),
        sensitive=ctx.typed("sensitive", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.type")
def type_text(ctx: NodeContext) -> str:
    timing = actions.type_text(
        _session(ctx),
        _locator(ctx),
        _text(ctx),
        delay_ms=ctx.typed("delay_ms", int),
        sensitive=ctx.typed("sensitive", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.press")
def press(ctx: NodeContext) -> str:
    key = ctx.typed("key", str)
    ctx.attribute("key", key)
    timing = actions.press(_session(ctx), _optional_locator(ctx), key, timeout_ms=_timeout_ms(ctx))
    _measured(ctx, timing)
    return "then"


@NODES.node("web.focus")
def focus(ctx: NodeContext) -> str:
    _measured(ctx, actions.focus(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.drag_and_drop")
def drag_and_drop(ctx: NodeContext) -> str:
    timing = actions.drag_and_drop(
        _session(ctx), _locator(ctx, "source"), _locator(ctx, "target"), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.scroll")
def scroll(ctx: NodeContext) -> str:
    timing = actions.scroll(
        _session(ctx),
        _optional_locator(ctx),
        delta_x=ctx.typed("delta_x", int),
        delta_y=ctx.typed("delta_y", int),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


# Forms -------------------------------------------------------------------------------------


@NODES.node("web.check")
def check(ctx: NodeContext) -> str:
    _measured(ctx, actions.check(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.uncheck")
def uncheck(ctx: NodeContext) -> str:
    _measured(ctx, actions.uncheck(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.select")
def select(ctx: NodeContext) -> str:
    timing = actions.select(
        _session(ctx), _locator(ctx), _strings(ctx, "values"), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.upload_file")
def upload_file(ctx: NodeContext) -> str:
    timing = actions.upload_file(
        _session(ctx), _locator(ctx), ctx.typed("file", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.download")
def download(ctx: NodeContext) -> str:
    path, name, timing = actions.download(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx))
    ctx.set_output("path", str(path))
    ctx.set_output("file_name", name)
    ctx.set_output("size_bytes", path.stat().st_size)
    _measured(ctx, timing)
    return "then"


# Waits and assertions ----------------------------------------------------------------------


@NODES.node("web.wait_for")
def wait_for(ctx: NodeContext) -> str:
    timing = actions.wait_for(
        _session(ctx), _locator(ctx), state=ctx.typed("state", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_visible")
def assert_visible(ctx: NodeContext) -> str:
    timing = actions.assert_visible(
        _session(ctx),
        _locator(ctx),
        visible=ctx.typed("visible", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_text")
def assert_text(ctx: NodeContext) -> str:
    timing = actions.assert_text(
        _session(ctx),
        _locator(ctx),
        ctx.typed("expected", str),
        match=ctx.typed("match", str),
        ignore_case=ctx.typed("ignore_case", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_value")
def assert_value(ctx: NodeContext) -> str:
    timing = actions.assert_value(
        _session(ctx), _locator(ctx), ctx.typed("expected", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_checked")
def assert_checked(ctx: NodeContext) -> str:
    timing = actions.assert_checked(
        _session(ctx),
        _locator(ctx),
        checked=ctx.typed("checked", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_snapshot")
def assert_snapshot(ctx: NodeContext) -> str:
    timing = actions.assert_snapshot(
        _session(ctx), _locator(ctx), ctx.typed("expected", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


# Reading -----------------------------------------------------------------------------------


@NODES.node("web.get_text")
def get_text(ctx: NodeContext) -> str:
    text, timing = actions.get_text(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx))
    ctx.set_output("text", text)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_value")
def get_value(ctx: NodeContext) -> str:
    value, timing = actions.get_value(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx))
    ctx.set_output("value", value)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_attribute")
def get_attribute(ctx: NodeContext) -> str:
    value, timing = actions.get_attribute(
        _session(ctx), _locator(ctx), ctx.typed("name", str), timeout_ms=_timeout_ms(ctx)
    )
    ctx.set_output("value", value or "")
    ctx.set_output("found", value is not None)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.count")
def count(ctx: NodeContext) -> str:
    number, timing = actions.count(_session(ctx), _locator(ctx))
    ctx.set_output("count", number)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.screenshot")
def screenshot(ctx: NodeContext) -> str:
    image, timing = actions.screenshot(
        _session(ctx),
        scope=ctx.typed("scope", str),
        locator=_optional_locator(ctx),
        mask=ctx.typed("mask", list),
        timeout_ms=_timeout_ms(ctx),
    )
    # An image is the bytes of a PNG file.
    ctx.set_output("image", image)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.evaluate")
def evaluate(ctx: NodeContext) -> str:
    result, timing = actions.evaluate(
        _session(ctx),
        ctx.typed("expression", str),
        _optional(ctx, "argument"),
        timeout_ms=_timeout_ms(ctx),
    )
    ctx.set_output("result", result)
    _measured(ctx, timing)
    return "then"


# Pages and browser -------------------------------------------------------------------------


@NODES.node("web.new_page")
def new_page(ctx: NodeContext) -> str:
    url = _optional(ctx, "url")
    if url is not None and not isinstance(url, str):
        raise NodeFailure("type_mismatch", "The input 'url' has a value of the wrong type.")
    if url:
        ctx.attribute("url", url)
    index, timing = actions.new_page(_session(ctx), url, timeout_ms=_timeout_ms(ctx))
    ctx.set_output("page_index", index)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.switch_page")
def switch_page(ctx: NodeContext) -> str:
    """Wait for the page, which may not be open yet: a pop-up opens a moment after the
    click."""
    index, text = _optional(ctx, "page_index"), _optional(ctx, "url_or_title")
    limit = _timeout_ms(ctx)
    ends = time.monotonic() + limit / 1000
    late = WebTimeout(
        "web_timeout", f"No open page matched within {actions.seconds(limit)} seconds."
    )
    while (found := actions.find_page(_session(ctx), index=index, text=text)) is None:
        left = (ends - time.monotonic()) * 1000
        if left <= 0:
            raise late
        try:
            ctx.sleep(min(_PAGE_POLL_MS, left))
        except NodeTimeout:
            raise late from None
    ctx.set_output("page_index", found)
    return "then"


@NODES.node("web.close_page")
def close_page(ctx: NodeContext) -> str:
    _session(ctx).close_page()
    return "then"


@NODES.node("web.close_browser")
def close_browser(ctx: NodeContext) -> str:
    _session(ctx).close()
    return "then"


@NODES.node("web.set_viewport")
def set_viewport(ctx: NodeContext) -> str:
    actions.set_viewport(_session(ctx), ctx.typed("width", int), ctx.typed("height", int))
    return "then"


@NODES.node("web.emulate")
def emulate(ctx: NodeContext) -> str:
    color_scheme = _optional(ctx, "color_scheme")
    if color_scheme not in (None, "light", "dark"):
        raise NodeFailure("color_scheme_invalid", "The colour scheme must be light or dark.")
    _session(ctx).emulate(
        device=_optional(ctx, "device"),
        locale=_optional(ctx, "locale"),
        timezone=_optional(ctx, "timezone"),
        color_scheme=color_scheme,
    )
    return "then"


@NODES.node("web.dialog")
def dialog(ctx: NodeContext) -> str:
    choice = ctx.typed("action", str)
    if choice not in ("accept", "dismiss"):
        raise NodeFailure("action_invalid", "The action must be accept or dismiss.")
    # The message is known when the dialog comes, after this node: until then it is empty.
    ctx.set_output("message", "")
    actions.dialog(
        _session(ctx),
        accept=choice == "accept",
        prompt_text=_optional(ctx, "prompt_text"),
        seen=lambda message: ctx.set_output("message", message),
    )
    return "then"


# HTTP and codes ----------------------------------------------------------------------------


@NODES.node("web.request")
def request(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    status, body, headers = actions.request(
        _session(ctx),
        url,
        method=ctx.typed("method", str),
        headers=ctx.typed("headers", dict),
        body=_optional(ctx, "body"),
        expected_status=_optional(ctx, "expected_status"),
        timeout_ms=_timeout_ms(ctx),
    )
    ctx.set_output("status", status)
    ctx.set_output("body", body)
    ctx.set_output("headers", headers)
    return "then"


@NODES.node("web.totp")
def totp(ctx: NodeContext) -> str:
    code = actions.totp(
        ctx.typed("secret", Secret),
        at=time.time(),
        digits=ctx.typed("digits", int),
        period_s=ctx.typed("period_s", int),
    )
    ctx.set_output("code", code)
    return "then"
