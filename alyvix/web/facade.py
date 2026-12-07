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
from pathlib import Path
from typing import Any, Literal

from alyvix import spec
from alyvix.flow import NodeFailure, Secret
from alyvix.flow.code import detail_level, running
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


def upload_file(locator: Locator, file: str) -> None:
    checked = _locator(locator)
    _do(
        f"upload file {_target(checked)}",
        lambda session, limit: actions.upload_file(session, checked, file, timeout_ms=limit),
    )


def download(locator: Locator) -> tuple[Path, str]:
    """Click an element and wait for its download: the file, which the browser keeps until it
    closes, and the name the server suggested."""
    checked = _locator(locator)

    def act(session: WebSession, limit: float) -> tuple[tuple[Path, str], Timing]:
        path, name, timing = actions.download(session, checked, timeout_ms=limit)
        return (path, name), timing

    return _step(f"download {_target(checked)}", act)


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


def assert_text(
    locator: Locator, expected: str, *, match: str = "contains", ignore_case: bool = False
) -> None:
    checked = _locator(locator)
    _do(
        f"assert text {_target(checked)}",
        lambda session, limit: actions.assert_text(
            session, checked, expected, match=match, ignore_case=ignore_case, timeout_ms=limit
        ),
    )


def assert_value(locator: Locator, expected: str) -> None:
    checked = _locator(locator)
    _do(
        f"assert value {_target(checked)}",
        lambda session, limit: actions.assert_value(session, checked, expected, timeout_ms=limit),
    )


def assert_checked(locator: Locator, *, checked: bool = True) -> None:
    found = _locator(locator)
    _do(
        f"assert checked {_target(found)}",
        lambda session, limit: actions.assert_checked(
            session, found, checked=checked, timeout_ms=limit
        ),
    )


def assert_snapshot(locator: Locator, expected: str) -> None:
    checked = _locator(locator)
    _do(
        f"assert snapshot {_target(checked)}",
        lambda session, limit: actions.assert_snapshot(
            session, checked, expected, timeout_ms=limit
        ),
    )


# Reading -------------------------------------------------------------------------------------


def get_text(locator: Locator) -> str:
    checked = _locator(locator)
    return _step(
        f"get text {_target(checked)}",
        lambda session, limit: actions.get_text(session, checked, timeout_ms=limit),
    )


def get_value(locator: Locator) -> str:
    checked = _locator(locator)
    return _step(
        f"get value {_target(checked)}",
        lambda session, limit: actions.get_value(session, checked, timeout_ms=limit),
    )


def get_attribute(locator: Locator, name: str) -> str | None:
    """The value of an attribute of the element; None when it does not have it."""
    checked = _locator(locator)
    return _step(
        f"get attribute {_target(checked)}",
        lambda session, limit: actions.get_attribute(session, checked, name, timeout_ms=limit),
    )


def count(locator: Locator) -> int:
    """How many elements the locator finds now. It does not wait."""
    checked = _locator(locator)
    return _step(f"count {_target(checked)}", lambda session, _: actions.count(session, checked))


def screenshot(
    *, scope: str = "viewport", locator: Locator | None = None, mask: Sequence[Locator] = ()
) -> bytes:
    """A PNG picture of the viewport, of the full page or of one element."""
    checked = None if locator is None else _locator(locator)
    covered = [_locator(item) for item in mask]
    return _step(
        "screenshot",
        lambda session, limit: actions.screenshot(
            session, scope=scope, locator=checked, mask=covered, timeout_ms=limit
        ),
    )


def evaluate(expression: str, argument: object = None) -> Any:
    """Run a JavaScript expression in the page and give its result."""
    return _step(
        "evaluate",
        lambda session, limit: actions.evaluate(session, expression, argument, timeout_ms=limit),
    )


# Pages and browser ---------------------------------------------------------------------------


def new_page(url: str | None = None) -> int:
    """Open a new page, make it the current one and open `url` there. Gives its index."""
    return _step(
        "new page", lambda session, limit: actions.new_page(session, url, timeout_ms=limit)
    )


def switch_page(*, index: int | None = None, text: str | None = None) -> int:
    """Make an open page the current one: by its index, or by a part of its URL or title. It
    waits for a page that is not open yet. Gives its index."""
    ctx = running()
    return _step(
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
    actions.set_viewport(running().service(WebSession), width, height)


def emulate(
    *,
    device: str | None = None,
    locale: str | None = None,
    timezone: str | None = None,
    color_scheme: Literal["light", "dark"] | None = None,
) -> None:
    """Change the device, the language, the time zone or the colour scheme: only before the
    browser opens its first page."""
    running().service(WebSession).emulate(
        device=device, locale=locale, timezone=timezone, color_scheme=color_scheme
    )


def dialog(*, accept: bool = True, prompt_text: str | None = None) -> None:
    """Say what to do with the next dialog of the current page."""
    actions.dialog(
        running().service(WebSession),
        accept=accept,
        prompt_text=prompt_text,
        seen=lambda _: None,
    )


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
    return _step(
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


def _step[T](name: str, act: _Action[T]) -> T:
    """Run an action of the browser as a detail span of the code node that runs."""
    ctx = running()
    recorder = ctx.service(SpanRecorder)
    begun = recorder.begin_detail(ctx.position, name, node_limits=True)
    session = ctx.service(WebSession)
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
    _step(name, lambda session, limit: (None, act(session, limit)))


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
