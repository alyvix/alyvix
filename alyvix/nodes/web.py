# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Web nodes. Each one is an action of `alyvix.web.actions` on the browser of the run."""

import time
from datetime import datetime
from typing import Any

from alyvix.flow import NodeContext, NodeFailure, Secret
from alyvix.nodes.registry import Registry
from alyvix.web import Timing, WebSession, actions, locators

NODES = Registry()


def _timeout_ms(ctx: NodeContext) -> float:
    """The time the node may still wait, for the browser library."""
    return actions.time_left(ctx.remaining_ms())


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
    # After the watched requests: their start is on a clock that did not stop for this time.
    ctx.unmeasured(timing.unmeasured_ms)


def _session(ctx: NodeContext) -> WebSession:
    """The browser of the run, set to the detail level and the time left of this node."""
    session = ctx.service(WebSession)
    session.detail_level = ctx.detail_level
    session.remaining_ms = ctx.remaining_ms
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
    """The `value` of a node that gives a text to the page: a text or a secret."""
    value = ctx.input("value")
    if not isinstance(value, str | Secret):
        raise NodeFailure("type_mismatch", "The input 'value' has a value of the wrong type.")
    return value


def _strings(ctx: NodeContext, pin: str) -> list[str]:
    return [str(item) for item in ctx.typed(pin, list)]


def _optional_text(ctx: NodeContext, pin: str) -> str | None:
    text = _optional(ctx, pin)
    if text is not None and not isinstance(text, str):
        raise NodeFailure("type_mismatch", f"The input '{pin}' has a value of the wrong type.")
    return text


def _number(ctx: NodeContext, pin: str) -> float | None:
    number = _optional(ctx, pin)
    if number is not None and not isinstance(number, float):
        raise NodeFailure("type_mismatch", f"The input '{pin}' has a value of the wrong type.")
    return number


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
        follow_href=ctx.typed("follow_href", bool),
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


@NODES.node("web.tap")
def tap(ctx: NodeContext) -> str:
    timing = actions.tap(
        _session(ctx),
        _optional_locator(ctx),
        modifiers=_strings(ctx, "modifiers"),
        position=_position(ctx),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.blur")
def blur(ctx: NodeContext) -> str:
    _measured(ctx, actions.blur(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.select_text")
def select_text(ctx: NodeContext) -> str:
    _measured(ctx, actions.select_text(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.dispatch_event")
def dispatch_event(ctx: NodeContext) -> str:
    event = ctx.typed("event", str)
    ctx.attribute("event", event)
    event_init = _optional(ctx, "event_init")
    if event_init is not None and not isinstance(event_init, dict):
        raise NodeFailure("type_mismatch", "The properties of the event must be an object.")
    timing = actions.dispatch_event(
        _session(ctx), _locator(ctx), event, event_init, timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.key")
def key(ctx: NodeContext) -> str:
    pressed = ctx.typed("key", str)
    ctx.attribute("key", pressed)
    _measured(ctx, actions.key(_session(ctx), pressed, action=ctx.typed("action", str)))
    return "then"


@NODES.node("web.insert_text")
def insert_text(ctx: NodeContext) -> str:
    _measured(ctx, actions.insert_text(_session(ctx), _text(ctx)))
    return "then"


@NODES.node("web.mouse")
def mouse(ctx: NodeContext) -> str:
    timing = actions.mouse(
        _session(ctx),
        action=ctx.typed("action", str),
        position=_position(ctx),
        button=ctx.typed("button", str),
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


@NODES.node("web.clear")
def clear(ctx: NodeContext) -> str:
    _measured(ctx, actions.clear(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx)))
    return "then"


@NODES.node("web.set_checked")
def set_checked(ctx: NodeContext) -> str:
    timing = actions.set_checked(
        _session(ctx), _locator(ctx), ctx.typed("checked", bool), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.upload_file")
def upload_file(ctx: NodeContext) -> str:
    timing = actions.upload_file(
        _session(ctx),
        _locator(ctx),
        ctx.typed("file", str),
        chooser=ctx.typed("chooser", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.drop")
def drop(ctx: NodeContext) -> str:
    timing = actions.drop(
        _session(ctx),
        _locator(ctx),
        files=_strings(ctx, "files"),
        data=ctx.typed("data", dict),
        timeout_ms=_timeout_ms(ctx),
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
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_value")
def assert_value(ctx: NodeContext) -> str:
    timing = actions.assert_value(
        _session(ctx),
        _locator(ctx),
        ctx.typed("expected", str),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_values")
def assert_values(ctx: NodeContext) -> str:
    timing = actions.assert_values(
        _session(ctx),
        _locator(ctx),
        _strings(ctx, "expected"),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_state")
def assert_state(ctx: NodeContext) -> str:
    timing = actions.assert_state(
        _session(ctx),
        _locator(ctx),
        ctx.typed("state", str),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_count")
def assert_count(ctx: NodeContext) -> str:
    timing = actions.assert_count(
        _session(ctx),
        _locator(ctx),
        ctx.typed("expected", int),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_property")
def assert_property(ctx: NodeContext) -> str:
    timing = actions.assert_property(
        _session(ctx),
        _locator(ctx),
        ctx.typed("property", str),
        _optional_text(ctx, "expected"),
        name=_optional_text(ctx, "name"),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_js_property")
def assert_js_property(ctx: NodeContext) -> str:
    timing = actions.assert_js_property(
        _session(ctx),
        _locator(ctx),
        ctx.typed("name", str),
        ctx.input("expected"),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.assert_page")
def assert_page(ctx: NodeContext) -> str:
    timing = actions.assert_page(
        _session(ctx),
        ctx.typed("property", str),
        ctx.typed("expected", str),
        match=ctx.typed("match", str),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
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
        _session(ctx),
        _locator(ctx),
        ctx.typed("expected", str),
        negate=ctx.typed("negate", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.wait_for_load")
def wait_for_load(ctx: NodeContext) -> str:
    timing = actions.wait_for_load(
        _session(ctx), state=ctx.typed("state", str), timeout_ms=_timeout_ms(ctx)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.wait_for_function")
def wait_for_function(ctx: NodeContext) -> str:
    polling_ms = _optional(ctx, "polling_ms")
    if polling_ms is not None and not isinstance(polling_ms, int):
        raise NodeFailure("type_mismatch", "The input 'polling_ms' has a value of the wrong type.")
    result, timing = actions.wait_for_function(
        _session(ctx),
        ctx.typed("expression", str),
        _optional(ctx, "argument"),
        polling_ms=polling_ms,
        timeout_ms=_timeout_ms(ctx),
    )
    ctx.set_output("result", result)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.wait_for_request")
def wait_for_request(ctx: NodeContext) -> str:
    pattern = ctx.typed("url", str)
    ctx.attribute("url", pattern)
    url, status, timing = actions.wait_for_request(
        _session(ctx),
        pattern,
        method=ctx.typed("method", str),
        answered=ctx.typed("answered", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    ctx.set_output("url", url)
    ctx.set_output("status", status)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.wait_for_message")
def wait_for_message(ctx: NodeContext) -> str:
    message, timing = actions.wait_for_message(
        _session(ctx),
        ctx.typed("text", str),
        error=ctx.typed("error", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    ctx.set_output("message", message)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.wait_for_event")
def wait_for_event(ctx: NodeContext) -> str:
    event = ctx.typed("event", str)
    ctx.attribute("event", event)
    timing = actions.wait_for_event(_session(ctx), event, timeout_ms=_timeout_ms(ctx))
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


@NODES.node("web.get_state")
def get_state(ctx: NodeContext) -> str:
    state = ctx.typed("state", str)
    ctx.attribute("state", state)
    value, timing = actions.get_state(
        _session(ctx), _locator(ctx), state, timeout_ms=_timeout_ms(ctx)
    )
    ctx.set_output("value", value)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_html")
def get_html(ctx: NodeContext) -> str:
    html, timing = actions.get_html(
        _session(ctx), _optional_locator(ctx), timeout_ms=_timeout_ms(ctx)
    )
    ctx.set_output("html", html)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_page")
def get_page(ctx: NodeContext) -> str:
    (title, url), timing = actions.get_page(_session(ctx))
    ctx.set_output("title", title)
    ctx.set_output("url", url)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_box")
def get_box(ctx: NodeContext) -> str:
    box, timing = actions.get_box(_session(ctx), _locator(ctx), timeout_ms=_timeout_ms(ctx))
    ctx.set_output("box", box or {})
    ctx.set_output("found", box is not None)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.get_texts")
def get_texts(ctx: NodeContext) -> str:
    texts, timing = actions.get_texts(_session(ctx), _locator(ctx))
    ctx.set_output("texts", texts)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.pdf")
def pdf(ctx: NodeContext) -> str:
    path, timing = actions.pdf(
        _session(ctx),
        name=ctx.typed("name", str),
        paper=ctx.typed("paper", str),
        landscape=ctx.typed("landscape", bool),
        background=ctx.typed("background", bool),
    )
    ctx.set_output("path", str(path))
    ctx.set_output("size_bytes", path.stat().st_size)
    _measured(ctx, timing)
    return "then"


# Scripts and styles ------------------------------------------------------------------------


@NODES.node("web.add_script")
def add_script(ctx: NodeContext) -> str:
    timing = actions.add_script(
        _session(ctx), ctx.typed("script", str), every_document=ctx.typed("every_document", bool)
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.add_style")
def add_style(ctx: NodeContext) -> str:
    _measured(ctx, actions.add_style(_session(ctx), ctx.typed("css", str)))
    return "then"


@NODES.node("web.set_content")
def set_content(ctx: NodeContext) -> str:
    timing = actions.set_content(
        _session(ctx),
        ctx.typed("html", str),
        wait_until=ctx.typed("wait_until", str),
        timeout_ms=_timeout_ms(ctx),
    )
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
    found = actions.switch_page(
        _session(ctx),
        index=_optional(ctx, "page_index"),
        text=_optional(ctx, "url_or_title"),
        timeout_ms=_timeout_ms(ctx),
        wait=ctx.sleep,
    )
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
    username = _optional_text(ctx, "http_username")
    password = _optional(ctx, "http_password")
    if (username is None) != (password is None) or not isinstance(password, Secret | None):
        raise NodeFailure(
            "credentials_invalid",
            "The HTTP credentials need a user name and a password, and the password must be a "
            "secret.",
        )
    _session(ctx).emulate(
        device=_optional(ctx, "device"),
        locale=_optional(ctx, "locale"),
        timezone=_optional(ctx, "timezone"),
        color_scheme=color_scheme,
        user_agent=_optional_text(ctx, "user_agent"),
        http_credentials=None if username is None or password is None else (username, password),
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


@NODES.node("web.handle_overlay")
def handle_overlay(ctx: NodeContext) -> str:
    choice = ctx.typed("action", str)
    if choice not in ("add", "remove"):
        raise NodeFailure("action_invalid", "The action must be add or remove.")
    click = _optional(ctx, "click")
    times = _optional(ctx, "times")
    if times is not None and not isinstance(times, int):
        raise NodeFailure("type_mismatch", "The input 'times' has a value of the wrong type.")
    actions.handle_overlay(
        _session(ctx),
        _locator(ctx),
        remove=choice == "remove",
        click=None if click is None else _locator(ctx, "click"),
        times=times,
    )
    return "then"


# Context settings --------------------------------------------------------------------------


@NODES.node("web.set_geolocation")
def set_geolocation(ctx: NodeContext) -> str:
    actions.set_geolocation(
        _session(ctx),
        _number(ctx, "latitude"),
        _number(ctx, "longitude"),
        accuracy=_number(ctx, "accuracy"),
    )
    return "then"


@NODES.node("web.set_permissions")
def set_permissions(ctx: NodeContext) -> str:
    actions.set_permissions(
        _session(ctx), _strings(ctx, "permissions"), origin=_optional_text(ctx, "origin")
    )
    return "then"


@NODES.node("web.set_offline")
def set_offline(ctx: NodeContext) -> str:
    actions.set_offline(_session(ctx), ctx.typed("offline", bool))
    return "then"


@NODES.node("web.set_headers")
def set_headers(ctx: NodeContext) -> str:
    headers = ctx.typed("headers", dict)
    if not all(isinstance(value, str | Secret) for value in headers.values()):
        raise NodeFailure("type_mismatch", "The input 'headers' has a value of the wrong type.")
    actions.set_headers(_session(ctx), headers)
    return "then"


@NODES.node("web.emulate_media")
def emulate_media(ctx: NodeContext) -> str:
    actions.emulate_media(
        _session(ctx),
        media=_optional_text(ctx, "media"),
        color_scheme=_optional_text(ctx, "color_scheme"),
        reduced_motion=_optional_text(ctx, "reduced_motion"),
        forced_colors=_optional_text(ctx, "forced_colors"),
        contrast=_optional_text(ctx, "contrast"),
    )
    return "then"


@NODES.node("web.clock")
def clock(ctx: NodeContext) -> str:
    at = _optional(ctx, "time")
    duration_ms = _optional(ctx, "duration_ms")
    if not isinstance(at, datetime | None) or not isinstance(duration_ms, int | None):
        raise NodeFailure("type_mismatch", "An input of the clock has a value of the wrong type.")
    actions.clock(_session(ctx), ctx.typed("action", str), at=at, duration_ms=duration_ms)
    return "then"


# Cookies and storage -----------------------------------------------------------------------


@NODES.node("web.get_cookies")
def get_cookies(ctx: NodeContext) -> str:
    cookies, timing = actions.get_cookies(_session(ctx), _optional_text(ctx, "url"))
    ctx.set_output("cookies", cookies)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.add_cookie")
def add_cookie(ctx: NodeContext) -> str:
    name = ctx.typed("name", str)
    ctx.attribute("name", name)
    expires = _optional(ctx, "expires")
    if not isinstance(expires, datetime | None):
        raise NodeFailure("type_mismatch", "The input 'expires' has a value of the wrong type.")
    timing = actions.add_cookie(
        _session(ctx),
        name,
        _text(ctx),
        url=_optional_text(ctx, "url"),
        domain=_optional_text(ctx, "domain"),
        path=ctx.typed("path", str),
        expires=expires,
        http_only=ctx.typed("http_only", bool),
        secure=ctx.typed("secure", bool),
        same_site=_optional_text(ctx, "same_site"),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.clear_cookies")
def clear_cookies(ctx: NodeContext) -> str:
    timing = actions.clear_cookies(
        _session(ctx),
        name=_optional_text(ctx, "name"),
        domain=_optional_text(ctx, "domain"),
        path=_optional_text(ctx, "path"),
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("web.save_storage_state")
def save_storage_state(ctx: NodeContext) -> str:
    path, timing = actions.save_storage_state(_session(ctx), name=ctx.typed("name", str))
    ctx.set_output("path", str(path))
    _measured(ctx, timing)
    return "then"


@NODES.node("web.load_storage_state")
def load_storage_state(ctx: NodeContext) -> str:
    _measured(ctx, actions.load_storage_state(_session(ctx), ctx.typed("file", str)))
    return "then"


@NODES.node("web.get_storage")
def get_storage(ctx: NodeContext) -> str:
    items, timing = actions.get_storage(_session(ctx), ctx.typed("kind", str))
    ctx.set_output("items", items)
    _measured(ctx, timing)
    return "then"


@NODES.node("web.set_storage")
def set_storage(ctx: NodeContext) -> str:
    name = ctx.typed("name", str)
    ctx.attribute("name", name)
    timing = actions.set_storage(_session(ctx), name, _text(ctx), kind=ctx.typed("kind", str))
    _measured(ctx, timing)
    return "then"


@NODES.node("web.clear_storage")
def clear_storage(ctx: NodeContext) -> str:
    timing = actions.clear_storage(
        _session(ctx), kind=ctx.typed("kind", str), name=_optional_text(ctx, "name")
    )
    _measured(ctx, timing)
    return "then"


# Network -----------------------------------------------------------------------------------


@NODES.node("web.route")
def route(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    body = _optional(ctx, "body")
    if not isinstance(body, str | Secret | None):
        raise NodeFailure("type_mismatch", "The input 'body' has a value of the wrong type.")
    actions.route(
        _session(ctx),
        url,
        action=ctx.typed("action", str),
        status=ctx.typed("status", int),
        body="" if body is None else body,
        content_type=_optional_text(ctx, "content_type"),
        headers=ctx.typed("headers", dict),
        error=ctx.typed("error", str),
    )
    return "then"


@NODES.node("web.unroute")
def unroute(ctx: NodeContext) -> str:
    actions.unroute(_session(ctx), _optional_text(ctx, "url"))
    return "then"


@NODES.node("web.route_from_har")
def route_from_har(ctx: NodeContext) -> str:
    actions.route_from_har(
        _session(ctx), ctx.typed("file", str), not_found=ctx.typed("not_found", str)
    )
    return "then"


@NODES.node("web.route_web_socket")
def route_web_socket(ctx: NodeContext) -> str:
    url = ctx.typed("url", str)
    ctx.attribute("url", url)
    actions.route_web_socket(_session(ctx), url, reply=_optional_text(ctx, "reply"))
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
