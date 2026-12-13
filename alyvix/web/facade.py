# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser for the code of a code node (`from alyvix import web`).

Each action is the function of `actions.py` that its web node calls, on the browser of the
run, with the time that is left to the code node. An action whose node is measured is a span
of kind `detail` inside the code node, named after the action and its target (`click "Sign
in"`), and measured on the clock of the browser as the node is. A failure raises
`WebFailure` or `WebTimeout`, with the message the node would give.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from playwright.sync_api import Page

from alyvix import spec
from alyvix.flow import NodeFailure, Secret
from alyvix.flow.code import apart, detail_level, running
from alyvix.perf.recorder import SpanRecorder
from alyvix.web import actions
from alyvix.web.errors import WebFailure
from alyvix.web.session import Timing, WebSession

type Locator = Mapping[str, Any]
type _Action[T] = Callable[[WebSession, float], tuple[T, Timing | None]]

_LOCATOR = "common.schema.json#/$defs/locator"


# Locators ------------------------------------------------------------------------------------


def role(role: str, name: str | None = None, *, exact: bool | None = None) -> dict[str, Any]:
    """The element with an accessibility role (`button`, `link`, ...) and a name."""
    made: dict[str, Any] = {"strategy": "role", "role": role}
    if name is not None:
        made["name"] = name
    return made | _exact(exact)


def text(name: str, *, exact: bool | None = None) -> dict[str, Any]:
    """The element that shows a text."""
    return {"strategy": "text", "name": name} | _exact(exact)


def label(name: str, *, exact: bool | None = None) -> dict[str, Any]:
    """The field of a label."""
    return {"strategy": "label", "name": name} | _exact(exact)


def placeholder(name: str, *, exact: bool | None = None) -> dict[str, Any]:
    """The field that shows this placeholder."""
    return {"strategy": "placeholder", "name": name} | _exact(exact)


def alt(name: str, *, exact: bool | None = None) -> dict[str, Any]:
    """The image with this alternative text."""
    return {"strategy": "alt", "name": name} | _exact(exact)


def title(name: str, *, exact: bool | None = None) -> dict[str, Any]:
    """The element with this title."""
    return {"strategy": "title", "name": name} | _exact(exact)


def test_id(value: str) -> dict[str, Any]:
    """The element with this test id (`data-testid`)."""
    return {"strategy": "test_id", "value": value}


def css(selector: str) -> dict[str, Any]:
    return {"strategy": "css", "value": selector}


def xpath(path: str) -> dict[str, Any]:
    return {"strategy": "xpath", "value": path}


def _exact(exact: bool | None) -> dict[str, Any]:
    return {} if exact is None else {"exact": exact}


# Navigation ----------------------------------------------------------------------------------


def goto(url: str, *, wait_until: str = "domcontentloaded") -> None:
    _do(
        f"goto {url.partition('://')[2] or url}",
        lambda session, limit: actions.goto(session, url, wait_until=wait_until, timeout_ms=limit),
    )


def expect_url(url: str) -> None:
    _do(
        f"expect url {url}",
        lambda session, limit: actions.expect_url(session, url, timeout_ms=limit),
    )


def reload(*, wait_until: str = "domcontentloaded") -> None:
    _do(
        "reload",
        lambda session, limit: actions.reload(session, wait_until=wait_until, timeout_ms=limit),
    )


def back(*, wait_until: str = "domcontentloaded") -> None:
    _do(
        "back",
        lambda session, limit: actions.back(session, wait_until=wait_until, timeout_ms=limit),
    )


def forward(*, wait_until: str = "domcontentloaded") -> None:
    _do(
        "forward",
        lambda session, limit: actions.forward(session, wait_until=wait_until, timeout_ms=limit),
    )


# Pointer and keyboard ------------------------------------------------------------------------


def click(
    locator: Locator,
    *,
    button: str = "left",
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
    follow_href: bool = False,
) -> None:
    """With `follow_href`, a link whose click starts no navigation (it opens a menu) is then
    opened as `goto` does."""
    checked = _locator(locator)
    _do(
        f"click {_target(checked)}",
        lambda session, limit: actions.click(
            session,
            checked,
            button=button,
            modifiers=modifiers,
            position=position,
            follow_href=follow_href,
            timeout_ms=limit,
        ),
    )


def dblclick(
    locator: Locator,
    *,
    button: str = "left",
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
) -> None:
    checked = _locator(locator)
    _do(
        f"dblclick {_target(checked)}",
        lambda session, limit: actions.dblclick(
            session,
            checked,
            button=button,
            modifiers=modifiers,
            position=position,
            timeout_ms=limit,
        ),
    )


def hover(
    locator: Locator, *, modifiers: Sequence[str] = (), position: Mapping[str, Any] | None = None
) -> None:
    checked = _locator(locator)
    _do(
        f"hover {_target(checked)}",
        lambda session, limit: actions.hover(
            session, checked, modifiers=modifiers, position=position, timeout_ms=limit
        ),
    )


def fill(locator: Locator, value: str | Secret, *, sensitive: bool = False) -> None:
    """Replace the content of a field. A secret is typed without a Reveal secret step."""
    checked = _locator(locator)
    _do(
        f"fill {_target(checked)}",
        lambda session, limit: actions.fill(
            session, checked, value, sensitive=sensitive, timeout_ms=limit
        ),
    )


def type_text(
    locator: Locator, value: str | Secret, *, delay_ms: int = 0, sensitive: bool = False
) -> None:
    """Type a text key by key: the node `web.type`."""
    checked = _locator(locator)
    _do(
        f"type {_target(checked)}",
        lambda session, limit: actions.type_text(
            session, checked, value, delay_ms=delay_ms, sensitive=sensitive, timeout_ms=limit
        ),
    )


def press(key: str, locator: Locator | None = None) -> None:
    """Press a key or a combination such as `Control+A`: on an element, or on the page where
    the focus is."""
    checked = None if locator is None else _locator(locator)
    _do(
        f"press {key}",
        lambda session, limit: actions.press(session, checked, key, timeout_ms=limit),
    )


def focus(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"focus {_target(checked)}",
        lambda session, limit: actions.focus(session, checked, timeout_ms=limit),
    )


def drag_and_drop(source: Locator, target: Locator) -> None:
    start, end = _locator(source), _locator(target)
    _do(
        f"drag {_target(start)} to {_target(end)}",
        lambda session, limit: actions.drag_and_drop(session, start, end, timeout_ms=limit),
    )


def scroll(locator: Locator | None = None, *, delta_x: int = 0, delta_y: int = 0) -> None:
    """Scroll an element into view; without one, scroll the page by a distance."""
    checked = None if locator is None else _locator(locator)
    _do(
        "scroll" if checked is None else f"scroll {_target(checked)}",
        lambda session, limit: actions.scroll(
            session, checked, delta_x=delta_x, delta_y=delta_y, timeout_ms=limit
        ),
    )


def tap(
    locator: Locator | None = None,
    *,
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
) -> None:
    """Touch an element, or the page at `position`. The page needs a touch screen."""
    checked = None if locator is None else _locator(locator)
    _do(
        "tap" if checked is None else f"tap {_target(checked)}",
        lambda session, limit: actions.tap(
            session, checked, modifiers=modifiers, position=position, timeout_ms=limit
        ),
    )


def blur(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"blur {_target(checked)}",
        lambda session, limit: actions.blur(session, checked, timeout_ms=limit),
    )


def select_text(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"select text {_target(checked)}",
        lambda session, limit: actions.select_text(session, checked, timeout_ms=limit),
    )


def dispatch_event(
    locator: Locator, event: str, event_init: Mapping[str, Any] | None = None
) -> None:
    """Send a DOM event to an element, with the properties of `event_init`."""
    checked = _locator(locator)
    _do(
        f"dispatch {event} {_target(checked)}",
        lambda session, limit: actions.dispatch_event(
            session, checked, event, event_init, timeout_ms=limit
        ),
    )


def key(key: str, *, action: str = "down") -> None:
    """Hold a key down, or let it go up."""
    _do(f"key {action} {key}", lambda session, _: actions.key(session, key, action=action))


def insert_text(text: str) -> None:
    """Give a text to the element that has the focus, without key events. It takes no
    secret: give a secret with `fill` or `type_text`."""
    _do("insert text", lambda session, _: actions.insert_text(session, text))


def mouse(action: str, *, position: Mapping[str, Any] | None = None, button: str = "left") -> None:
    """Move the mouse of the page, press or release a button, or click at `position`."""
    _do(
        f"mouse {action}",
        lambda session, _: actions.mouse(session, action=action, position=position, button=button),
    )


# Forms ---------------------------------------------------------------------------------------


def check(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"check {_target(checked)}",
        lambda session, limit: actions.check(session, checked, timeout_ms=limit),
    )


def uncheck(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"uncheck {_target(checked)}",
        lambda session, limit: actions.uncheck(session, checked, timeout_ms=limit),
    )


def select(locator: Locator, values: Sequence[str]) -> None:
    checked = _locator(locator)
    _do(
        f"select {_target(checked)}",
        lambda session, limit: actions.select(session, checked, values, timeout_ms=limit),
    )


def clear(locator: Locator) -> None:
    checked = _locator(locator)
    _do(
        f"clear {_target(checked)}",
        lambda session, limit: actions.clear(session, checked, timeout_ms=limit),
    )


def set_checked(locator: Locator, checked: bool) -> None:
    found = _locator(locator)
    _do(
        f"set checked {_target(found)}",
        lambda session, limit: actions.set_checked(session, found, checked, timeout_ms=limit),
    )


def upload_file(locator: Locator, file: str | Path, *, chooser: bool = False) -> None:
    """Give a file to a file input: a file of the test case by its name, or a file that this
    run wrote (`download`, `pdf`). With `chooser`, the element opens a file chooser."""
    checked = _locator(locator)
    _do(
        f"upload file {_target(checked)}",
        lambda session, limit: actions.upload_file(
            session, checked, str(file), chooser=chooser, timeout_ms=limit
        ),
    )


def drop(
    locator: Locator,
    *,
    files: Sequence[str | Path] = (),
    data: Mapping[str, str] | None = None,
) -> None:
    """Drop files (as `upload_file` finds them) or data by its media type on an element."""
    checked = _locator(locator)
    _do(
        f"drop {_target(checked)}",
        lambda session, limit: actions.drop(
            session, checked, files=[str(file) for file in files], data=data, timeout_ms=limit
        ),
    )


def download(locator: Locator) -> tuple[Path, str]:
    """Click an element and wait for its download: the file, which the browser keeps until it
    closes, and the name the server suggested."""
    checked = _locator(locator)

    def act(session: WebSession, limit: float) -> tuple[tuple[Path, str], Timing]:
        path, name, timing = actions.download(session, checked, timeout_ms=limit)
        return (path, name), timing

    return step(f"download {_target(checked)}", act)


# Waits and assertions ------------------------------------------------------------------------


def wait_for(locator: Locator, *, state: str = "visible") -> None:
    checked = _locator(locator)
    _do(
        f"wait for {_target(checked)}",
        lambda session, limit: actions.wait_for(session, checked, state=state, timeout_ms=limit),
    )


def assert_visible(locator: Locator, *, visible: bool = True) -> None:
    checked = _locator(locator)
    _do(
        f"assert visible {_target(checked)}",
        lambda session, limit: actions.assert_visible(
            session, checked, visible=visible, timeout_ms=limit
        ),
    )


def wait_for_load(*, state: str = "load") -> None:
    _do(
        f"wait for {state}",
        lambda session, limit: actions.wait_for_load(session, state=state, timeout_ms=limit),
    )


def wait_for_function(
    expression: str, argument: object = None, *, polling_ms: float | None = None
) -> Any:
    """Wait until a JavaScript expression of the page gives a true value, and give it."""
    return step(
        "wait for function",
        lambda session, limit: actions.wait_for_function(
            session, expression, argument, polling_ms=polling_ms, timeout_ms=limit
        ),
    )


def wait_for_request(url: str, *, method: str = "any", answered: bool = True) -> tuple[str, int]:
    """Wait until the page sends a request to a URL pattern, or gets its answer: the URL and
    the status of the answer (0 for a request). A request of the step before counts."""

    def act(session: WebSession, limit: float) -> tuple[tuple[str, int], Timing]:
        found, status, timing = actions.wait_for_request(
            session, url, method=method, answered=answered, timeout_ms=limit
        )
        return (found, status), timing

    return step(f"wait for request {url}", act)


def wait_for_message(text: str = "", *, error: bool = False) -> str:
    """Wait until a page writes a console message, or fails with an error, that holds `text`.
    A message of the step before counts."""
    return step(
        "wait for message",
        lambda session, limit: actions.wait_for_message(
            session, text, error=error, timeout_ms=limit
        ),
    )


def wait_for_event(event: str) -> None:
    """Wait for the next event of the page (`popup`, `download`, ...)."""
    _do(
        f"wait for event {event}",
        lambda session, limit: actions.wait_for_event(session, event, timeout_ms=limit),
    )


def assert_text(
    locator: Locator,
    expected: str,
    *,
    match: str = "contains",
    ignore_case: bool = False,
    negate: bool = False,
) -> None:
    checked = _locator(locator)
    _do(
        f"assert text {_target(checked)}",
        lambda session, limit: actions.assert_text(
            session,
            checked,
            expected,
            match=match,
            ignore_case=ignore_case,
            negate=negate,
            timeout_ms=limit,
        ),
    )


def assert_value(locator: Locator, expected: str, *, negate: bool = False) -> None:
    checked = _locator(locator)
    _do(
        f"assert value {_target(checked)}",
        lambda session, limit: actions.assert_value(
            session, checked, expected, negate=negate, timeout_ms=limit
        ),
    )


def assert_values(locator: Locator, expected: Sequence[str], *, negate: bool = False) -> None:
    checked = _locator(locator)
    _do(
        f"assert values {_target(checked)}",
        lambda session, limit: actions.assert_values(
            session, checked, expected, negate=negate, timeout_ms=limit
        ),
    )


def assert_state(locator: Locator, state: str, *, negate: bool = False) -> None:
    """Wait until the element is enabled, disabled, editable, hidden, focused, empty,
    attached or in the viewport; with `negate`, until it is not."""
    checked = _locator(locator)
    _do(
        f"assert {state} {_target(checked)}",
        lambda session, limit: actions.assert_state(
            session, checked, state, negate=negate, timeout_ms=limit
        ),
    )


def assert_count(locator: Locator, expected: int, *, negate: bool = False) -> None:
    checked = _locator(locator)
    _do(
        f"assert count {_target(checked)}",
        lambda session, limit: actions.assert_count(
            session, checked, expected, negate=negate, timeout_ms=limit
        ),
    )


def assert_property(
    locator: Locator,
    property: str,
    expected: str | None = None,
    *,
    name: str | None = None,
    negate: bool = False,
) -> None:
    """An attribute or a style (named by `name`), the class, the id, the role or an
    accessible text of the element. An attribute without `expected` must only be there."""
    checked = _locator(locator)
    _do(
        f"assert {property} {_target(checked)}",
        lambda session, limit: actions.assert_property(
            session, checked, property, expected, name=name, negate=negate, timeout_ms=limit
        ),
    )


def assert_js_property(
    locator: Locator, name: str, expected: object, *, negate: bool = False
) -> None:
    checked = _locator(locator)
    _do(
        f"assert property {name} {_target(checked)}",
        lambda session, limit: actions.assert_js_property(
            session, checked, name, expected, negate=negate, timeout_ms=limit
        ),
    )


def assert_page(
    property: str, expected: str, *, match: str = "equals", negate: bool = False
) -> None:
    """The title or the URL of the page is `expected`, or matches it as a pattern."""
    _do(
        f"assert page {property}",
        lambda session, limit: actions.assert_page(
            session, property, expected, match=match, negate=negate, timeout_ms=limit
        ),
    )


def assert_checked(locator: Locator, *, checked: bool = True) -> None:
    found = _locator(locator)
    _do(
        f"assert checked {_target(found)}",
        lambda session, limit: actions.assert_checked(
            session, found, checked=checked, timeout_ms=limit
        ),
    )


def assert_snapshot(locator: Locator, expected: str, *, negate: bool = False) -> None:
    checked = _locator(locator)
    _do(
        f"assert snapshot {_target(checked)}",
        lambda session, limit: actions.assert_snapshot(
            session, checked, expected, negate=negate, timeout_ms=limit
        ),
    )


# Reading -------------------------------------------------------------------------------------


def get_text(locator: Locator) -> str:
    checked = _locator(locator)
    return step(
        f"get text {_target(checked)}",
        lambda session, limit: actions.get_text(session, checked, timeout_ms=limit),
    )


def get_value(locator: Locator) -> str:
    checked = _locator(locator)
    return step(
        f"get value {_target(checked)}",
        lambda session, limit: actions.get_value(session, checked, timeout_ms=limit),
    )


def get_attribute(locator: Locator, name: str) -> str | None:
    """The value of an attribute of the element; None when it does not have it."""
    checked = _locator(locator)
    return step(
        f"get attribute {_target(checked)}",
        lambda session, limit: actions.get_attribute(session, checked, name, timeout_ms=limit),
    )


def count(locator: Locator) -> int:
    """How many elements the locator finds now. It does not wait."""
    checked = _locator(locator)
    return step(f"count {_target(checked)}", lambda session, _: actions.count(session, checked))


def screenshot(
    *, scope: str = "viewport", locator: Locator | None = None, mask: Sequence[Locator] = ()
) -> bytes:
    """A PNG picture of the viewport, of the full page or of one element."""
    checked = None if locator is None else _locator(locator)
    covered = [_locator(item) for item in mask]
    return step(
        "screenshot",
        lambda session, limit: actions.screenshot(
            session, scope=scope, locator=checked, mask=covered, timeout_ms=limit
        ),
    )


def evaluate(expression: str, argument: object = None) -> Any:
    """Run a JavaScript expression in the page and give its result."""
    return step(
        "evaluate",
        lambda session, limit: actions.evaluate(session, expression, argument, timeout_ms=limit),
    )


def get_state(locator: Locator, state: str) -> bool:
    """True when the element is visible, hidden, enabled, disabled, editable or checked."""
    checked = _locator(locator)
    return step(
        f"get {state} {_target(checked)}",
        lambda session, limit: actions.get_state(session, checked, state, timeout_ms=limit),
    )


def get_html(locator: Locator | None = None) -> str:
    """The HTML inside an element, or of the whole page."""
    checked = None if locator is None else _locator(locator)
    return step(
        "get html" if checked is None else f"get html {_target(checked)}",
        lambda session, limit: actions.get_html(session, checked, timeout_ms=limit),
    )


def get_page() -> tuple[str, str]:
    """The title and the URL of the page."""
    return step("get page", lambda session, _: actions.get_page(session))


def raw_page() -> Page:
    """The current page of the run as the object of the browser library itself, for what this
    module has no function for. Its actions, navigations, assertions and waits are measured
    one by one like the functions of this module (see `library_hook`); what it only reads is
    part of the time of the code node."""
    return _session().page


def get_box(locator: Locator) -> dict[str, float] | None:
    """Where the element is in the viewport (`x`, `y`) and its size (`width`, `height`), in
    CSS pixels; None when it is not visible."""
    checked = _locator(locator)
    return step(
        f"get box {_target(checked)}",
        lambda session, limit: actions.get_box(session, checked, timeout_ms=limit),
    )


def get_texts(locator: Locator) -> list[str]:
    """The text of every element the locator finds now. It does not wait."""
    checked = _locator(locator)
    return step(
        f"get texts {_target(checked)}", lambda session, _: actions.get_texts(session, checked)
    )


def pdf(
    *, name: str = "page.pdf", paper: str = "A4", landscape: bool = False, background: bool = False
) -> Path:
    """Print the page into a PDF file that the browser keeps until it closes. Only Chromium
    without a window can do it."""
    return step(
        "pdf",
        lambda session, _: actions.pdf(
            session, name=name, paper=paper, landscape=landscape, background=background
        ),
    )


# Scripts and styles --------------------------------------------------------------------------


def add_script(script: str, *, every_document: bool = False) -> None:
    """Run a script in the page; with `every_document`, in every document opened from now
    on."""
    _do(
        "add script",
        lambda session, _: actions.add_script(session, script, every_document=every_document),
    )


def add_style(css: str) -> None:
    _do("add style", lambda session, _: actions.add_style(session, css))


def set_content(html: str, *, wait_until: str = "load") -> None:
    """Replace the document of the page with an HTML text."""
    _do(
        "set content",
        lambda session, limit: actions.set_content(
            session, html, wait_until=wait_until, timeout_ms=limit
        ),
    )


# Pages and browser ---------------------------------------------------------------------------


def new_page(url: str | None = None) -> int:
    """Open a new page, make it the current one and open `url` there. Gives its index."""
    return step("new page", lambda session, limit: actions.new_page(session, url, timeout_ms=limit))


def switch_page(*, index: int | None = None, text: str | None = None) -> int:
    """Make an open page the current one: by its index, or by a part of its URL or title. It
    waits for a page that is not open yet. Gives its index."""
    ctx = running()
    return step(
        "switch page",
        lambda session, limit: (
            actions.switch_page(session, index=index, text=text, timeout_ms=limit, wait=ctx.sleep),
            None,
        ),
    )


def close_page() -> None:
    _do("close page", lambda session, _: session.close_page())


def close_browser() -> None:
    _do("close browser", lambda session, _: session.close())


def set_viewport(width: int, height: int) -> None:
    actions.set_viewport(_session(), width, height)


def emulate(
    *,
    device: str | None = None,
    locale: str | None = None,
    timezone: str | None = None,
    color_scheme: Literal["light", "dark"] | None = None,
    user_agent: str | None = None,
    http_credentials: tuple[str, Secret] | None = None,
) -> None:
    """Change the device, the language, the time zone, the colour scheme, the user agent or
    the HTTP credentials (a user name and a secret password): only before the browser opens
    its first page."""
    if http_credentials is not None and not isinstance(http_credentials[1], Secret):
        raise WebFailure(
            "credentials_invalid", "The password of the HTTP credentials must be a secret."
        )
    _session().emulate(
        device=device,
        locale=locale,
        timezone=timezone,
        color_scheme=color_scheme,
        user_agent=user_agent,
        http_credentials=http_credentials,
    )


def dialog(*, accept: bool = True, prompt_text: str | None = None) -> None:
    """Say what to do with the next dialog of the current page."""
    actions.dialog(
        _session(),
        accept=accept,
        prompt_text=prompt_text,
        seen=lambda _: None,
    )


def handle_overlay(
    locator: Locator,
    *,
    remove: bool = False,
    click: Locator | None = None,
    times: int | None = None,
) -> None:
    """When an element (a banner, a dialog of the site) shows up before an action, click it,
    or `click`, then go on with the action; at most `times` times. With `remove`, stop."""
    actions.handle_overlay(
        _session(),
        _locator(locator),
        remove=remove,
        click=None if click is None else _locator(click),
        times=times,
    )


# Context settings ----------------------------------------------------------------------------


def set_geolocation(
    latitude: float | None, longitude: float | None, *, accuracy: float | None = None
) -> None:
    """The position that the pages get, in degrees; None and None take it away."""
    actions.set_geolocation(_session(), latitude, longitude, accuracy=accuracy)


def set_permissions(permissions: Sequence[str], *, origin: str | None = None) -> None:
    """The permissions that the pages have, in place of those given before."""
    actions.set_permissions(_session(), permissions, origin=origin)


def set_offline(offline: bool = True) -> None:
    actions.set_offline(_session(), offline)


def set_headers(headers: Mapping[str, str | Secret]) -> None:
    """The headers that every request of the pages carries, in place of those given before.
    A secret value stays out of the network log and of the trace."""
    actions.set_headers(_session(), headers)


def emulate_media(
    *,
    media: str | None = None,
    color_scheme: str | None = None,
    reduced_motion: str | None = None,
    forced_colors: str | None = None,
    contrast: str | None = None,
) -> None:
    """The media features of CSS that the page sees. None keeps a feature as it is."""
    actions.emulate_media(
        _session(),
        media=media,
        color_scheme=color_scheme,
        reduced_motion=reduced_motion,
        forced_colors=forced_colors,
        contrast=contrast,
    )


def clock(action: str, *, at: datetime | None = None, duration_ms: int | None = None) -> None:
    """Drive the clock of the pages: install, fast_forward, run_for, pause_at, resume,
    set_fixed_time or set_system_time."""
    actions.clock(_session(), action, at=at, duration_ms=duration_ms)


# Cookies and storage -------------------------------------------------------------------------


def get_cookies(url: str | None = None) -> dict[str, Secret]:
    """The cookies that the browser sends to `url`, or to the page, by name. The values are
    secrets: reveal one with `.reveal()` only where it is needed."""
    return step("get cookies", lambda session, _: actions.get_cookies(session, url))


def add_cookie(
    name: str,
    value: str | Secret,
    *,
    url: str | None = None,
    domain: str | None = None,
    path: str = "/",
    expires: datetime | None = None,
    http_only: bool = False,
    secure: bool = False,
    same_site: str | None = None,
) -> None:
    """Give the browser a cookie, for `url`, for `domain` and `path`, or for the page."""
    _do(
        f"add cookie {name}",
        lambda session, _: actions.add_cookie(
            session,
            name,
            value,
            url=url,
            domain=domain,
            path=path,
            expires=expires,
            http_only=http_only,
            secure=secure,
            same_site=same_site,
        ),
    )


def clear_cookies(
    *, name: str | None = None, domain: str | None = None, path: str | None = None
) -> None:
    _do(
        "clear cookies",
        lambda session, _: actions.clear_cookies(session, name=name, domain=domain, path=path),
    )


def save_storage_state(*, name: str = "storage-state.json") -> Path:
    """Write the cookies and the local storage into a file that the browser keeps until it
    closes, for `load_storage_state`."""
    return step(
        "save storage state", lambda session, _: actions.save_storage_state(session, name=name)
    )


def load_storage_state(file: str | Path) -> None:
    """Give the browser the cookies and the local storage of a file of `save_storage_state`
    or of the test case."""
    _do("load storage state", lambda session, _: actions.load_storage_state(session, str(file)))


def get_storage(kind: str = "local") -> dict[str, Secret]:
    """The items of the local or of the session storage of the page. The values are secrets."""
    return step(f"get {kind} storage", lambda session, _: actions.get_storage(session, kind))


def set_storage(name: str, value: str | Secret, *, kind: str = "local") -> None:
    _do(
        f"set {kind} storage {name}",
        lambda session, _: actions.set_storage(session, name, value, kind=kind),
    )


def clear_storage(*, kind: str = "local", name: str | None = None) -> None:
    _do(
        f"clear {kind} storage",
        lambda session, _: actions.clear_storage(session, kind=kind, name=name),
    )


# Network -------------------------------------------------------------------------------------


def route(
    url: str,
    *,
    action: str = "fulfill",
    status: int = 200,
    body: str | Secret = "",
    content_type: str | None = None,
    headers: Mapping[str, str] | None = None,
    error: str = "failed",
) -> None:
    """Answer the requests to a URL pattern in place of the server, abort them, or send them
    on with more headers."""
    actions.route(
        _session(),
        url,
        action=action,
        status=status,
        body=body,
        content_type=content_type,
        headers=headers,
        error=error,
    )


def unroute(url: str | None = None) -> None:
    """Remove the route of a URL pattern, or every route."""
    actions.unroute(_session(), url)


def route_from_har(file: str, *, not_found: str = "abort") -> None:
    """Answer the requests from a network log (HAR) of the test case."""
    actions.route_from_har(_session(), file, not_found=not_found)


def route_web_socket(url: str, *, reply: str | None = None) -> None:
    """Keep the web sockets to a URL pattern away from the server."""
    actions.route_web_socket(_session(), url, reply=reply)


# HTTP and codes ------------------------------------------------------------------------------


def request(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: str | None = None,
    expected_status: int | None = None,
) -> tuple[int, str, dict[str, str]]:
    """An HTTP call apart from the browser: the status, the body and the headers of the
    answer."""
    return step(
        f"request {url.partition('://')[2] or url}",
        lambda session, limit: (
            actions.request(
                session,
                url,
                method=method,
                headers=headers,
                body=body,
                expected_status=expected_status,
                timeout_ms=limit,
            ),
            None,
        ),
    )


def totp(secret: Secret, *, digits: int = 6, period_s: int = 30) -> Secret:
    """The one-time password of a base32 secret now (RFC 6238)."""
    return actions.totp(secret, at=time.time(), digits=digits, period_s=period_s)


# The step of an action -----------------------------------------------------------------------


def _session() -> WebSession:
    """The browser of the run, for the code that runs now. Raises `WebFailure` in code that
    starts the browser library itself: its thread and its browser are its own."""
    ctx = running()
    if apart():
        raise WebFailure(
            "browser_apart",
            "This code starts the browser library itself, so it works with a browser of its "
            "own. The functions of alyvix.web work with the browser of the run: use them in "
            "another code node.",
        )
    return ctx.service(WebSession)


def step[T](name: str, act: _Action[T]) -> T:
    """Run an action of the browser as a detail span of the code node that runs. The steps of
    `alyvix.cv` on the page run here too."""
    ctx = running()
    session = _session()
    recorder = ctx.service(SpanRecorder)
    begun = recorder.begin_detail(ctx.position, name, node_limits=True)
    session.detail_level = detail_level()
    session.remaining_ms = ctx.remaining_ms
    try:
        value, timing = act(session, actions.time_left(ctx.remaining_ms()))
    except NodeFailure as failure:
        if begun:
            recorder.end_detail(ctx.position, failure=failure)
        raise
    except BaseException:
        if begun:
            recorder.end_detail(ctx.position, failed=True)
        raise
    if timing is None:
        if begun:
            recorder.end_detail(ctx.position)
        return value
    # The wait of level full ends neither the detail nor the code node.
    ctx.unmeasured(timing.unmeasured_ms)
    if begun:
        recorder.end_detail(ctx.position, browser_ms=timing.browser_ms, attributes=timing.details)
    # A watched request is a measure of its own, under the span of the code node.
    for request in timing.watched:
        ctx.detail(
            request.name,
            request.started_at,
            request.duration_ms,
            warning_ms=request.warning_ms,
            critical_ms=request.critical_ms,
        )
    return value


def _do(name: str, act: Callable[[WebSession, float], Timing | None]) -> None:
    """An action that gives nothing but its timing."""
    step(name, lambda session, limit: (None, act(session, limit)))


def _locator(locator: Locator) -> dict[str, Any]:
    """A locator of the code, checked as a locator of a test case is."""
    made = dict(locator) if isinstance(locator, Mapping) else None
    if made is None or not spec.validator_for(_LOCATOR).is_valid(made):
        raise WebFailure(
            "locator_invalid",
            "The locator is not valid: make it with web.role, web.text, web.css or another "
            "locator function.",
        )
    return made


def _target(locator: Mapping[str, Any]) -> str:
    """The locator in the name of a span: its name or its value, else its strategy."""
    for key in ("name", "value", "role"):
        if isinstance(locator.get(key), str):
            return f'"{locator[key]}"'
    return str(locator["strategy"])
