# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The actions of the browser. The web nodes and the scripts of a user call the same code.

An action that waits takes `timeout_ms`, the time that is left to the step. An action on the
page returns the `Timing` of `WebSession.timed`. Every action raises `WebFailure` or
`WebTimeout`, with a message for the user.
"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import math
import re
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal, cast
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import (
    Dialog,
    Error,
    Frame,
    Locator,
    Page,
    Request,
    Route,
    WebSocketRoute,
    expect,
)
from playwright.sync_api import TimeoutError as LibraryTimeout

from alyvix.flow import NodeTimeout, Secret, masker
from alyvix.web.details import Watch
from alyvix.web.errors import WebFailure, WebTimeout
from alyvix.web.locators import describe, resolve
from alyvix.web.session import DEFAULT_TIMEOUT_MS, Seen, Timing, WebSession

_LOG = logging.getLogger(__name__)

type LocatorJson = Mapping[str, Any]
type Event = Literal["domcontentloaded", "load", "networkidle"]

# The events a navigation can wait for, as the browser library names them.
_WAIT_UNTIL: Final[dict[str, Event]] = {
    "domcontentloaded": "domcontentloaded",
    "load": "load",
    "networkidle": "networkidle",
}
_BUTTONS: Final[dict[str, Literal["left", "middle", "right"]]] = {
    "left": "left",
    "middle": "middle",
    "right": "right",
}
_MODIFIERS: Final[dict[str, Literal["Alt", "Control", "ControlOrMeta", "Meta", "Shift"]]] = {
    "Alt": "Alt",
    "Control": "Control",
    "ControlOrMeta": "ControlOrMeta",
    "Meta": "Meta",
    "Shift": "Shift",
}
_STATES: Final[dict[str, Literal["attached", "detached", "hidden", "visible"]]] = {
    "visible": "visible",
    "hidden": "hidden",
    "attached": "attached",
    "detached": "detached",
}
_METHODS: Final = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
# The states of `assert_state`: the assertion of the library, and the state in a message.
_ASSERTED_STATES: Final = {
    "enabled": ("to_be_enabled", "enabled"),
    "disabled": ("to_be_disabled", "disabled"),
    "editable": ("to_be_editable", "editable"),
    "hidden": ("to_be_hidden", "hidden"),
    "focused": ("to_be_focused", "focused"),
    "empty": ("to_be_empty", "empty"),
    "attached": ("to_be_attached", "attached to the page"),
    "in_viewport": ("to_be_in_viewport", "in the viewport"),
}
# The properties of `assert_property`: the assertion of the library, whether it takes the
# name of the property, and the property in a message.
_PROPERTIES: Final = {
    "attribute": ("to_have_attribute", True, "attribute"),
    "class": ("to_have_class", False, "class"),
    "contains_class": ("to_contain_class", False, "class"),
    "css": ("to_have_css", True, "style"),
    "id": ("to_have_id", False, "id"),
    "role": ("to_have_role", False, "role"),
    "accessible_name": ("to_have_accessible_name", False, "accessible name"),
    "accessible_description": ("to_have_accessible_description", False, "accessible description"),
    "accessible_error_message": (
        "to_have_accessible_error_message",
        False,
        "accessible error message",
    ),
}
# The states that `get_state` reads.
_READ_STATES: Final = ("visible", "hidden", "enabled", "disabled", "editable", "checked")
_STORAGES: Final = ("local", "session")
_SAME_SITE: Final[dict[str, Literal["Lax", "None", "Strict"]]] = {
    "Lax": "Lax",
    "None": "None",
    "Strict": "Strict",
}
# The events of a page that `wait_for_event` waits for. The requests, the answers and the
# messages have waits of their own; a dialog would stay open while it is waited for.
_EVENTS: Final = (
    "close",
    "crash",
    "domcontentloaded",
    "download",
    "filechooser",
    "frameattached",
    "framedetached",
    "framenavigated",
    "load",
    "popup",
    "websocket",
    "worker",
)
# The network errors that a route can give in place of an answer.
_ABORT_ERRORS: Final = (
    "aborted",
    "accessdenied",
    "addressunreachable",
    "blockedbyclient",
    "blockedbyresponse",
    "connectionaborted",
    "connectionclosed",
    "connectionfailed",
    "connectionrefused",
    "connectionreset",
    "internetdisconnected",
    "namenotresolved",
    "timedout",
    "failed",
)
# What `emulate_media` changes, and the values each one takes.
_MEDIA_FEATURES: Final = {
    "media": ("screen", "print"),
    "color_scheme": ("light", "dark", "no-preference"),
    "reduced_motion": ("reduce", "no-preference"),
    "forced_colors": ("active", "none"),
    "contrast": ("more", "no-preference"),
}
_CLOCK_ACTIONS: Final = (
    "install",
    "fast_forward",
    "run_for",
    "pause_at",
    "resume",
    "set_fixed_time",
    "set_system_time",
)
# How often a wait looks again at what the pages did.
_SEEN_POLL_MS: Final = 50.0
_PAPERS: Final = ("Letter", "Legal", "Tabloid", "Ledger", "A0", "A1", "A2", "A3", "A4", "A5", "A6")
# How often `switch_page` looks again for a page that is not open yet.
_PAGE_POLL_MS: Final = 100.0
# How long a click with `follow_href` waits for the link to start a navigation by itself,
# and how often it looks.
_PROBE_MS: Final = 500.0
_PROBE_POLL_MS: Final = 20.0
# The absolute address of the link of an element: the element itself or its closest
# `a[href]`. Empty when there is nothing to follow: no link, an anchor of the same document,
# a script, a scheme other than http and https, or a link inside a frame, which does not
# open in the page.
_HREF: Final = """element => {
    const link = element.closest('a[href]');
    const href = link ? link.getAttribute('href').trim() : '';
    if (!href || href.startsWith('#') || window !== window.top) {
        return '';
    }
    try {
        const url = new URL(href, document.baseURI);
        return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : '';
    } catch (error) {
        return '';
    }
}"""
# The reason the script of `evaluate` gives when the time of the step is over.
_LATE: Final = "alyvix: the time of the step is over"
# The library has no time limit for a script: the expression of the user runs inside a
# function that gives up when the time of the step is over. A function is called with the
# argument; the value of any other expression is the result, as the library does it.
_SCRIPT: Final = (
    "async ([argument, limit]) => {{\n"
    "const value = (\n{expression}\n);\n"
    "const result = typeof value === 'function' ? value(argument) : value;\n"
    "let timer;\n"
    "const late = new Promise((_, reject) => {{\n"
    "    timer = setTimeout(() => reject(new Error('" + _LATE + "')), limit);\n"
    "}});\n"
    "try {{ return await Promise.race([result, late]); }} finally {{ clearTimeout(timer); }}\n"
    "}}"
)


def seconds(timeout_ms: float) -> str:
    """A time for a message: the time left to a node is a little less than its timeout."""
    return f"{max(round(timeout_ms / 1000, 1), 0.1):g}"


def time_left(remaining_ms: float | None) -> float:
    """The `timeout_ms` of an action, from the time that is left to its node (None: no
    limit, so the default wait)."""
    if remaining_ms is None:
        return DEFAULT_TIMEOUT_MS
    if remaining_ms <= 0:
        raise WebTimeout("web_timeout", "There was no time left for this step.")
    # For the library, zero means "no limit".
    return max(remaining_ms, 1.0)


def _event(wait_until: str) -> Event:
    event = _WAIT_UNTIL.get(wait_until)
    if event is None:
        raise WebFailure("wait_until_invalid", "The step waits for an event that is not known.")
    return event


def _on_element[T](
    session: WebSession,
    locator: LocatorJson,
    act: Callable[[Locator], T],
    *,
    timeout_ms: float,
    late: str = "",
    private: bool = False,
    sensitive_text: str = "",
    until: str = "",
) -> tuple[T, Timing]:
    """Run an action on the elements a locator finds in the current page, and measure it.
    `late` is the message of a timeout. `private` says that the action gives the elements a
    secret or a sensitive value: they are covered in the pictures of the page from now on,
    also when the action fails half way; `sensitive_text` is that value when it is not a
    secret. `until` is as in `WebSession.timed`."""

    def run(page: Page) -> T:
        target = resolve(page, locator)
        if private:
            session.cover(target, describe(locator), sensitive_text)
        return act(target)

    try:
        return session.timed(run, private=private, until=until)
    except WebTimeout:
        raise WebTimeout(
            "web_timeout",
            late or f"The element was not found or not ready within {seconds(timeout_ms)} seconds.",
        ) from None


def _give(
    session: WebSession,
    target: Locator,
    private: bool,
    timeout_ms: float,
    give: Callable[[float], None],
) -> None:
    """Give a value to an element with `give`, which takes the time it has. A secret or a
    sensitive value is given only after the element was made to show dots in place of its
    text; both waits share `timeout_ms`."""
    if not private:
        give(timeout_ms)
        return
    ends = time.monotonic() + timeout_ms / 1000
    session.hide_text(target, timeout_ms)
    # For the library, zero means "no limit".
    give(max((ends - time.monotonic()) * 1000, 1.0))


def _reveal(value: str | Secret) -> str:
    """The text of a value, at the moment it is given to the browser."""
    return value.reveal() if isinstance(value, Secret) else value


# Navigation --------------------------------------------------------------------------------


def goto(
    session: WebSession, url: str, *, wait_until: str = "domcontentloaded", timeout_ms: float
) -> Timing:
    """Open a URL in the current page and wait for an event of the new document."""
    event = _event(wait_until)
    if not url:
        raise WebFailure("url_empty", "The step has no address to open.")
    return _navigate(
        session,
        lambda page: page.goto(url, wait_until=event, timeout=timeout_ms),
        event,
        timeout_ms,
    )


def reload(
    session: WebSession, *, wait_until: str = "domcontentloaded", timeout_ms: float
) -> Timing:
    """Load the current page again."""
    event = _event(wait_until)
    return _navigate(
        session, lambda page: page.reload(wait_until=event, timeout=timeout_ms), event, timeout_ms
    )


def back(session: WebSession, *, wait_until: str = "domcontentloaded", timeout_ms: float) -> Timing:
    """Go to the previous page of the history. Without one, nothing happens."""
    event = _event(wait_until)
    return _navigate(
        session, lambda page: page.go_back(wait_until=event, timeout=timeout_ms), event, timeout_ms
    )


def forward(
    session: WebSession, *, wait_until: str = "domcontentloaded", timeout_ms: float
) -> Timing:
    """Go to the next page of the history. Without one, nothing happens."""
    event = _event(wait_until)
    return _navigate(
        session,
        lambda page: page.go_forward(wait_until=event, timeout=timeout_ms),
        event,
        timeout_ms,
    )


def _navigate(
    session: WebSession, act: Callable[[Page], object], event: Event, timeout_ms: float
) -> Timing:
    """Run a navigation of the current page; it is measured up to `event`."""
    try:
        _, timing = session.timed(act, until=event)
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The page did not finish loading within {seconds(timeout_ms)} seconds."
        ) from None
    return timing


def url_key(url: str) -> str:
    """A URL without its hash and without a final slash on its path, as Alyvix 4 compares
    them. The scheme and the host do not depend on the case of their letters."""
    parts = urlsplit(url.strip())
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _url_pattern(pattern: str) -> Callable[[str], bool]:
    """True for the URLs that a pattern takes. A `*` stands for any text; the hash and a
    final slash are not compared."""
    wanted = re.compile(".*".join(re.escape(part) for part in url_key(pattern).split("*")))
    return lambda url: wanted.fullmatch(url_key(url)) is not None


def expect_url(session: WebSession, url: str, *, timeout_ms: float) -> Timing:
    """Wait until the current page is at a URL. In `url`, a `*` stands for any text; the
    hash and a final slash are not compared."""
    if not url:
        raise WebFailure("url_empty", "The step has no address to wait for.")
    reached = _url_pattern(url)
    try:
        _, timing = session.timed(
            lambda page: page.wait_for_url(
                reached, wait_until="domcontentloaded", timeout=timeout_ms
            ),
            until="domcontentloaded",
        )
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The page did not reach the URL within {seconds(timeout_ms)} seconds."
        ) from None
    return timing


# Pointer and keyboard ----------------------------------------------------------------------


def _pointer(
    button: str | None, modifiers: Sequence[str], position: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The options of a pointer action. `position` is relative to the top left corner of the
    element, in CSS pixels."""
    options: dict[str, Any] = {}
    if button is not None:
        if button not in _BUTTONS:
            raise WebFailure("button_invalid", "The mouse button must be left, middle or right.")
        options["button"] = _BUTTONS[button]
    if any(key not in _MODIFIERS for key in modifiers):
        raise WebFailure(
            "modifier_invalid",
            "A key modifier is not known: use Alt, Control, ControlOrMeta, Meta or Shift.",
        )
    if modifiers:
        options["modifiers"] = [_MODIFIERS[key] for key in modifiers]
    if position is not None:
        x, y = position.get("x"), position.get("y")
        if not all(isinstance(n, int | float) and not isinstance(n, bool) for n in (x, y)):
            raise WebFailure("position_invalid", "The position needs a number x and a number y.")
        options["position"] = {"x": x, "y": y}
    return options


def click(
    session: WebSession,
    locator: LocatorJson,
    *,
    button: str = "left",
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
    follow_href: bool = False,
    timeout_ms: float,
) -> Timing:
    """Click an element. With `follow_href`, when the element is a link (or inside one) and
    the click starts no navigation within a short probe, as a link that opens a menu in place
    of its page, the page then goes to the address of the link, as `goto` does. The measure is
    then the one of that navigation."""
    options = _pointer(button, modifiers, position)
    if not follow_href:
        _, timing = _on_element(
            session,
            locator,
            lambda target: target.click(timeout=timeout_ms, **options),
            timeout_ms=timeout_ms,
        )
        return timing
    _, timing = _on_element(
        session,
        locator,
        lambda target: _click_and_follow(target, options, timeout_ms),
        timeout_ms=timeout_ms,
        late=(
            "The element was not found, or the page of its link did not load, within "
            f"{seconds(timeout_ms)} seconds."
        ),
        until="domcontentloaded",
    )
    return timing


def _click_and_follow(target: Locator, options: Mapping[str, Any], timeout_ms: float) -> None:
    """Click, then open the link of the element when the click did not start a navigation
    (or a pop-up, or a change of the URL) within the probe. The address is read before the
    click, which may remove the element. Every wait shares `timeout_ms`."""
    ends = time.monotonic() + timeout_ms / 1000

    def left() -> float:
        # For the library, zero means "no limit".
        return max((ends - time.monotonic()) * 1000, 1.0)

    page = target.page
    href = target.evaluate(_HREF, timeout=timeout_ms)
    here = url_key(page.url)
    # The answer comes from the page, whose scripts may have changed `URL`.
    if not isinstance(href, str) or not href or url_key(href) == here:
        target.click(timeout=left(), **options)
        return
    moved: list[object] = []

    def requested(request: Request) -> None:
        if request.is_navigation_request() and request.frame == page.main_frame:
            moved.append(request)

    def navigated(frame: Frame) -> None:
        # A new URL in the same document, as a single page application does it; a change of
        # the hash alone may be the menu.
        if frame == page.main_frame and url_key(frame.url) != here:
            moved.append(frame)

    def opened(popup: Page) -> None:
        moved.append(popup)

    page.on("request", requested)
    page.on("framenavigated", navigated)
    page.on("popup", opened)
    try:
        target.click(timeout=left(), **options)
        probe_ends = min(time.monotonic() + _PROBE_MS / 1000, ends)
        while not moved and (wait := (probe_ends - time.monotonic()) * 1000) > 0:
            # The events of the page come in while the library waits.
            page.wait_for_timeout(min(wait, _PROBE_POLL_MS))
    finally:
        page.remove_listener("request", requested)
        page.remove_listener("framenavigated", navigated)
        page.remove_listener("popup", opened)
    if not moved:
        page.goto(href, wait_until="domcontentloaded", timeout=left())


def dblclick(
    session: WebSession,
    locator: LocatorJson,
    *,
    button: str = "left",
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
    timeout_ms: float,
) -> Timing:
    options = _pointer(button, modifiers, position)
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.dblclick(timeout=timeout_ms, **options),
        timeout_ms=timeout_ms,
    )
    return timing


def hover(
    session: WebSession,
    locator: LocatorJson,
    *,
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
    timeout_ms: float,
) -> Timing:
    options = _pointer(None, modifiers, position)
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.hover(timeout=timeout_ms, **options),
        timeout_ms=timeout_ms,
    )
    return timing


def fill(
    session: WebSession,
    locator: LocatorJson,
    value: str | Secret,
    *,
    sensitive: bool = False,
    timeout_ms: float,
) -> Timing:
    """Replace the content of a field. A secret, or a value marked as sensitive, stays out
    of the log."""
    private = sensitive or isinstance(value, Secret)
    _, timing = _on_element(
        session,
        locator,
        lambda target: _give(
            session,
            target,
            private,
            timeout_ms,
            lambda left: target.fill(_reveal(value), timeout=left),
        ),
        timeout_ms=timeout_ms,
        private=private,
        sensitive_text=value if sensitive and isinstance(value, str) else "",
    )
    return timing


def type_text(
    session: WebSession,
    locator: LocatorJson,
    value: str | Secret,
    *,
    delay_ms: int = 0,
    sensitive: bool = False,
    timeout_ms: float,
) -> Timing:
    """Type a text key by key, with a pause of `delay_ms` after each key."""
    if delay_ms < 0:
        raise WebFailure("delay_invalid", "The pause between two keys cannot be negative.")
    private = sensitive or isinstance(value, Secret)
    _, timing = _on_element(
        session,
        locator,
        lambda target: _give(
            session,
            target,
            private,
            timeout_ms,
            lambda left: target.press_sequentially(_reveal(value), delay=delay_ms, timeout=left),
        ),
        timeout_ms=timeout_ms,
        private=private,
        sensitive_text=value if sensitive and isinstance(value, str) else "",
    )
    return timing


def press(
    session: WebSession, locator: LocatorJson | None, key: str, *, timeout_ms: float
) -> Timing:
    """Press a key or a combination such as `Control+A`: on an element, or on the page where
    the focus is."""
    if not key:
        raise WebFailure("key_empty", "The step has no key to press.")
    if locator is None:
        _, timing = session.timed(lambda page: page.keyboard.press(key))
        return timing
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.press(key, timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def focus(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    _, timing = _on_element(
        session, locator, lambda target: target.focus(timeout=timeout_ms), timeout_ms=timeout_ms
    )
    return timing


def drag_and_drop(
    session: WebSession, source: LocatorJson, target: LocatorJson, *, timeout_ms: float
) -> Timing:
    try:
        _, timing = session.timed(
            lambda page: resolve(page, source).drag_to(resolve(page, target), timeout=timeout_ms)
        )
    except WebTimeout:
        raise WebTimeout(
            "web_timeout",
            f"The elements were not found or not ready within {seconds(timeout_ms)} seconds.",
        ) from None
    return timing


def scroll(
    session: WebSession,
    locator: LocatorJson | None,
    *,
    delta_x: int = 0,
    delta_y: int = 0,
    timeout_ms: float,
) -> Timing:
    """Scroll an element into view; without an element, scroll the page by a distance in CSS
    pixels."""
    if locator is None:
        _, timing = session.timed(
            lambda page: page.evaluate(
                "([left, top]) => window.scrollBy({ left, top, behavior: 'instant' })",
                [delta_x, delta_y],
            )
        )
        return timing
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.scroll_into_view_if_needed(timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def tap(
    session: WebSession,
    locator: LocatorJson | None,
    *,
    modifiers: Sequence[str] = (),
    position: Mapping[str, Any] | None = None,
    timeout_ms: float,
) -> Timing:
    """Touch an element; without one, touch the page at `position` (CSS pixels from the top
    left corner of the viewport). The page needs a touch screen: a device that has one."""
    options = _pointer(None, modifiers, position)

    def touch(act: Callable[[], None]) -> None:
        try:
            act()
        except Error as error:
            if "hasTouch" not in error.message:
                raise
            raise WebFailure(
                "touch_not_enabled",
                "The page has no touch screen: emulate a device that has one first.",
            ) from None

    if locator is not None:
        _, timing = _on_element(
            session,
            locator,
            lambda target: touch(lambda: target.tap(timeout=timeout_ms, **options)),
            timeout_ms=timeout_ms,
        )
        return timing
    if position is None or modifiers:
        raise WebFailure(
            "position_invalid", "A touch on the page needs a position and no key modifiers."
        )
    point = options["position"]
    _, timing = session.timed(
        lambda page: touch(lambda: page.touchscreen.tap(point["x"], point["y"]))
    )
    return timing


def clear(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    """Empty a field."""
    _, timing = _on_element(
        session, locator, lambda target: target.clear(timeout=timeout_ms), timeout_ms=timeout_ms
    )
    return timing


def blur(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    """Take the keyboard focus away from an element."""
    _, timing = _on_element(
        session, locator, lambda target: target.blur(timeout=timeout_ms), timeout_ms=timeout_ms
    )
    return timing


def select_text(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    """Select the whole text of an element."""
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.select_text(timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def dispatch_event(
    session: WebSession,
    locator: LocatorJson,
    event: str,
    event_init: Mapping[str, Any] | None = None,
    *,
    timeout_ms: float,
) -> Timing:
    """Send a DOM event (`click`, `input`, `dragstart`, ...) to an element, with the
    properties of `event_init`."""
    if not event:
        raise WebFailure("event_empty", "The step has no event to send.")
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.dispatch_event(
            event, None if event_init is None else dict(event_init), timeout=timeout_ms
        ),
        timeout_ms=timeout_ms,
    )
    return timing


def key(session: WebSession, key: str, *, action: str = "down") -> Timing:
    """Hold a key down, or let it go up, on the page where the focus is."""
    if not key:
        raise WebFailure("key_empty", "The step has no key to press.")
    if action not in ("down", "up"):
        raise WebFailure("action_invalid", "The action must be down or up.")
    _, timing = session.timed(
        lambda page: page.keyboard.down(key) if action == "down" else page.keyboard.up(key)
    )
    return timing


def insert_text(session: WebSession, text: str | Secret) -> Timing:
    """Give a text to the element where the focus is, as one input, without key events. A
    secret is refused: this action does not know the field, so it cannot hide the value."""
    if not isinstance(text, str):
        raise WebFailure(
            "secret_refused",
            "A secret cannot be given by Insert text: give it to its field with Fill or Type.",
        )
    _, timing = session.timed(lambda page: page.keyboard.insert_text(text))
    return timing


def mouse(
    session: WebSession,
    *,
    action: str,
    position: Mapping[str, Any] | None = None,
    button: str = "left",
) -> Timing:
    """The mouse of the page: move it to `position` (CSS pixels from the top left corner of
    the viewport), press or release a button where it is, or click at `position`."""
    if action not in ("move", "down", "up", "click"):
        raise WebFailure("action_invalid", "The action must be move, down, up or click.")
    options = _pointer(button, (), position)
    if action in ("move", "click") and position is None:
        raise WebFailure("position_invalid", "Moving and clicking the mouse need a position.")
    pressed = options["button"]

    def act(page: Page) -> None:
        if action == "down":
            page.mouse.down(button=pressed)
        elif action == "up":
            page.mouse.up(button=pressed)
        else:
            point = options["position"]
            if action == "move":
                page.mouse.move(point["x"], point["y"])
            else:
                page.mouse.click(point["x"], point["y"], button=pressed)

    _, timing = session.timed(act)
    return timing


# Page pictures and coordinates (vision) --------------------------------------------------


def page_picture(session: WebSession, *, timeout_ms: float, style: str | None = None) -> bytes:
    """A lossless PNG picture of the viewport of the current page for a vision search, in the
    pixels of the device: `device_scale_factor` pixels for each CSS pixel. The elements that
    got a secret or a sensitive value are covered, as in every picture. `style` is a style
    sheet that the page has only for the picture. It is not a step of its own: it has no
    timing."""
    try:
        return session.screenshot(session.page, timeout_ms=timeout_ms, style=style)
    except LibraryTimeout:
        raise WebTimeout(
            "web_timeout", f"The picture was not taken within {seconds(timeout_ms)} seconds."
        ) from None
    except Error as error:
        _LOG.info("a picture of the page could not be taken: %s", error.message)
        raise WebFailure("picture_failed", "The picture of the page could not be taken.") from None


def _css_point(session: WebSession, point: tuple[float, float]) -> tuple[float, float]:
    """A point of a page picture, in its pixels, as a point of the viewport in CSS pixels,
    where the mouse of the browser works: the picture has `device_scale_factor` pixels for
    each CSS pixel."""
    scale = session.settings.device_scale_factor
    return point[0] / scale, point[1] / scale


def click_at(
    session: WebSession,
    point: tuple[float, float],
    *,
    button: str = "left",
    count: int = 1,
    modifiers: Sequence[str] = (),
) -> Timing:
    """Click `count` times at a point of a page picture (its pixels), with the key modifiers
    held down."""
    options = _pointer(button, modifiers, None)
    if count < 1:
        raise WebFailure("count_invalid", "The number of clicks must be one or more.")
    x, y = _css_point(session, point)
    held = options.get("modifiers", [])

    def act(page: Page) -> None:
        for key in held:
            page.keyboard.down(key)
        try:
            page.mouse.click(x, y, button=options["button"], click_count=count)
        finally:
            for key in reversed(held):
                page.keyboard.up(key)

    _, timing = session.timed(act)
    return timing


def move_to(session: WebSession, point: tuple[float, float]) -> Timing:
    """Move the mouse to a point of a page picture (its pixels)."""
    x, y = _css_point(session, point)
    _, timing = session.timed(lambda page: page.mouse.move(x, y))
    return timing


def drag(
    session: WebSession,
    from_point: tuple[float, float],
    to_point: tuple[float, float],
    *,
    button: str = "left",
) -> Timing:
    """Press a mouse button at a point of a page picture, move to another and release it."""
    pressed = _pointer(button, (), None)["button"]
    start = _css_point(session, from_point)
    end = _css_point(session, to_point)

    def act(page: Page) -> None:
        page.mouse.move(*start)
        page.mouse.down(button=pressed)
        page.mouse.move(*end)
        page.mouse.up(button=pressed)

    _, timing = session.timed(act)
    return timing


# Marks the element that has the keyboard focus, so that the pictures can cover it. Gives the
# mark, or an empty text when the focus is on no element.
_MARK_FOCUSED: Final = """mark => {
    const element = document.activeElement;
    if (!element || element === document.body || element === document.documentElement) {
        return '';
    }
    if (!element.hasAttribute('data-alyvix-typed')) {
        element.setAttribute('data-alyvix-typed', mark);
    }
    return element.getAttribute('data-alyvix-typed');
}"""


def type_keys(
    session: WebSession,
    text: str | Secret | None = None,
    key: str | None = None,
    *,
    delay_ms: int = 0,
    sensitive: bool = False,
    timeout_ms: float,
) -> Timing:
    """Type a text key by key where the keyboard focus is, then press `key` (a key or a
    combination such as `Control+A`). A secret, or a text marked as sensitive, stays out of
    the log, and the element that has the focus is covered in every later picture of its
    page (a frame is covered as a whole); it is made to show dots before it gets the text."""
    if text is None and not key:
        raise WebFailure("keys_empty", "The step has no text to type and no key to press.")
    if delay_ms < 0:
        raise WebFailure("delay_invalid", "The pause between two keys cannot be negative.")
    private = text is not None and (sensitive or isinstance(text, Secret))

    def act(page: Page) -> None:
        if text is not None:
            if private:
                session.keep_private(_reveal(text))
                mark = page.evaluate(_MARK_FOCUSED, secrets.token_hex(8))
                if isinstance(mark, str) and mark:
                    target = page.locator(f'[data-alyvix-typed="{mark}"]')
                    session.cover(target, f"typed {mark}")
                    session.hide_text(target, timeout_ms)
            page.keyboard.type(_reveal(text), delay=delay_ms)
        if key:
            page.keyboard.press(key)

    _, timing = session.timed(act, private=private)
    return timing


# Forms -------------------------------------------------------------------------------------


def check(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    _, timing = _on_element(
        session, locator, lambda target: target.check(timeout=timeout_ms), timeout_ms=timeout_ms
    )
    return timing


def uncheck(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> Timing:
    _, timing = _on_element(
        session, locator, lambda target: target.uncheck(timeout=timeout_ms), timeout_ms=timeout_ms
    )
    return timing


def select(
    session: WebSession, locator: LocatorJson, values: Sequence[str], *, timeout_ms: float
) -> Timing:
    """Choose the options of a drop-down list whose value or label is one of `values`."""
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.select_option(list(values), timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def set_checked(
    session: WebSession, locator: LocatorJson, checked: bool, *, timeout_ms: float
) -> Timing:
    """Check or uncheck a checkbox or a radio button, as `checked` says."""
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.set_checked(checked, timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def upload_file(
    session: WebSession,
    locator: LocatorJson,
    file: str,
    *,
    chooser: bool = False,
    timeout_ms: float,
) -> Timing:
    """Give a file to a file input: a file of the assets of the test case, by its name, or a
    file that a step of this run wrote (`download`, `pdf`), by its path. With `chooser`, the
    element is a button that opens the file chooser of the page: it is clicked, and the file
    goes to the chooser."""
    found = session.input_file(file)

    def give(target: Locator) -> None:
        if not chooser:
            target.set_input_files(found, timeout=timeout_ms)
            return
        with target.page.expect_file_chooser(timeout=timeout_ms) as opened:
            target.click(timeout=timeout_ms)
        opened.value.set_files(found, timeout=timeout_ms)

    _, timing = _on_element(session, locator, give, timeout_ms=timeout_ms)
    return timing


def drop(
    session: WebSession,
    locator: LocatorJson,
    *,
    files: Sequence[str] = (),
    data: Mapping[str, str] | None = None,
    timeout_ms: float,
) -> Timing:
    """Drop files (as `upload_file` finds them) or data (by its media type, `text/plain`) on
    an element, as when they are dragged from outside the page."""
    if not files and not data:
        raise WebFailure("drop_empty", "The step has no file and no data to drop.")
    payloads = [session.input_file(file) for file in files]
    dropped: dict[str, Any] = {"files": payloads} if payloads else {}
    if data:
        dropped["data"] = dict(data)
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.drop(cast(Any, dropped), timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def download(
    session: WebSession, locator: LocatorJson, *, timeout_ms: float
) -> tuple[Path, str, Timing]:
    """Click an element and wait for the download it starts. Gives the file, in the working
    folder of the session until the browser closes, and the name the server suggested."""

    def act(page: Page) -> tuple[Path, str]:
        with page.expect_download(timeout=timeout_ms) as started:
            resolve(page, locator).click(timeout=timeout_ms)
        # shortcut: the library has no time limit for the end of a download; a download that
        # never ends keeps the step waiting. Cancel it from a timer if that is ever seen.
        name = started.value.suggested_filename
        path = session.new_file(name)
        started.value.save_as(path)
        return path, name

    try:
        (path, name), timing = session.timed(act)
    except WebTimeout:
        raise WebTimeout(
            "web_timeout",
            f"The element was not found or no download started within {seconds(timeout_ms)} "
            "seconds.",
        ) from None
    return path, name, timing


# Waits and assertions ----------------------------------------------------------------------


def wait_for(
    session: WebSession, locator: LocatorJson, *, state: str = "visible", timeout_ms: float
) -> Timing:
    """Wait until the element is visible, hidden, attached or detached."""
    if state not in _STATES:
        raise WebFailure(
            "state_invalid", "The state must be visible, hidden, attached or detached."
        )
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.wait_for(state=_STATES[state], timeout=timeout_ms),
        timeout_ms=timeout_ms,
        late=f"The element was not {state} within {seconds(timeout_ms)} seconds.",
    )
    return timing


def wait_for_load(session: WebSession, *, state: str = "load", timeout_ms: float) -> Timing:
    """Wait until the current document reached a state of its loading: `domcontentloaded`,
    `load` or `networkidle`."""
    event = _event(state)
    try:
        _, timing = session.timed(lambda page: page.wait_for_load_state(event, timeout=timeout_ms))
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The page did not reach {state} within {seconds(timeout_ms)} seconds."
        ) from None
    return timing


def wait_for_function(
    session: WebSession,
    expression: str,
    argument: object = None,
    *,
    polling_ms: float | None = None,
    timeout_ms: float,
) -> tuple[Any, Timing]:
    """Wait until a JavaScript expression of the page gives a value that is true, and give
    that value. A function is called with `argument`. Without `polling_ms` the page checks
    at every frame it draws."""
    if not expression.strip():
        raise WebFailure("expression_empty", "The step has no script to run.")
    if polling_ms is not None and not (math.isfinite(polling_ms) and polling_ms > 0):
        raise WebFailure("polling_invalid", "The time between two checks must be more than 0.")

    def act(page: Page) -> Any:
        handle = page.wait_for_function(
            expression,
            arg=argument,
            polling="raf" if polling_ms is None else polling_ms,
            timeout=timeout_ms,
        )
        try:
            return handle.json_value()
        finally:
            handle.dispose()

    try:
        return session.timed(act)
    except WebTimeout:
        raise WebTimeout(
            "web_timeout",
            f"The script did not give a true value within {seconds(timeout_ms)} seconds.",
        ) from None


def _wait_seen(
    session: WebSession,
    kind: Literal["request", "response", "console", "error"],
    takes: Callable[[Seen], bool],
    late: str,
    timeout_ms: float,
) -> tuple[Seen, Timing]:
    """Wait for something of `kind` that `takes` accepts: also one that happened since the
    step before this one started, so the answer to a click is found after the click."""
    ends = time.monotonic() + timeout_ms / 1000

    def act(page: Page) -> Seen:
        while True:
            found = next((item for item in session.seen(kind) if takes(item)), None)
            if found is not None:
                return found
            left = (ends - time.monotonic()) * 1000
            if left <= 0:
                raise WebTimeout("web_timeout", late)
            # The events of the page come in while the library waits.
            page.wait_for_timeout(min(left, _SEEN_POLL_MS))

    return session.timed(act)


def wait_for_request(
    session: WebSession,
    url: str,
    *,
    method: str = "any",
    answered: bool = True,
    timeout_ms: float,
) -> tuple[str, int, Timing]:
    """Wait until the page sends a request whose URL matches `url` (as in `expect_url`), or,
    with `answered`, until it gets the answer. Gives the URL and the status of the answer (0
    for a request). A request of the step before counts."""
    if not url:
        raise WebFailure("url_empty", "The step has no URL pattern to wait for.")
    if method != "any" and method not in _METHODS:
        raise WebFailure(
            "method_invalid", f"The method must be any or one of {', '.join(_METHODS)}."
        )
    matches = _url_pattern(url)
    found, timing = _wait_seen(
        session,
        "response" if answered else "request",
        lambda item: matches(item.text) and method in ("any", item.method),
        f"No {'answer' if answered else 'request'} matched within {seconds(timeout_ms)} seconds.",
        timeout_ms,
    )
    # The URL goes to the report: a token in its query stays masked.
    return masker(session.private_texts)(found.text), found.status, timing


def wait_for_message(
    session: WebSession, text: str = "", *, error: bool = False, timeout_ms: float
) -> tuple[str, Timing]:
    """Wait until a page writes a console message that holds `text` (any message when it is
    empty), or, with `error`, until a script of a page fails with such a message. Gives the
    message. A message of the step before counts."""
    found, timing = _wait_seen(
        session,
        "error" if error else "console",
        lambda item: text in item.text,
        f"No {'error' if error else 'message'} of the page came within {seconds(timeout_ms)} "
        "seconds.",
        timeout_ms,
    )
    return found.text, timing


def wait_for_event(session: WebSession, event: str, *, timeout_ms: float) -> Timing:
    """Wait for the next event of the current page (`popup`, `download`, `framenavigated`,
    ...)."""
    if event not in _EVENTS:
        raise WebFailure("event_invalid", f"The event must be one of {', '.join(_EVENTS)}.")
    try:
        _, timing = session.timed(lambda page: page.wait_for_event(event, timeout=timeout_ms))
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The event {event} did not come within {seconds(timeout_ms)} seconds."
        ) from None
    return timing


def _assert(
    session: WebSession,
    locator: LocatorJson | None,
    check: Callable[[Any], None],
    failed: str,
) -> Timing:
    """Wait until an assertion on the element, or on the page without a locator, is true;
    else fail with `failed`. `check` gets the assertions of the library (`expect`)."""
    try:
        _, timing = session.timed(
            lambda page: check(expect(page if locator is None else resolve(page, locator)))
        )
    except AssertionError:
        # What the library says holds texts of the page: it stays out of the log too.
        raise WebFailure("assertion_failed", failed) from None
    return timing


def _expected(assertions: Any, name: str, negate: bool) -> Callable[..., None]:
    """The assertion `name` of the library (`to_be_enabled`), or its negative form."""
    found: Callable[..., None] = getattr(assertions, f"not_{name}" if negate else name)
    return found


def assert_visible(
    session: WebSession, locator: LocatorJson, *, visible: bool = True, timeout_ms: float
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: target.to_be_visible(visible=visible, timeout=timeout_ms),
        f"The element did not become visible within {seconds(timeout_ms)} seconds."
        if visible
        else f"The element was still visible after {seconds(timeout_ms)} seconds.",
    )


def assert_text(
    session: WebSession,
    locator: LocatorJson,
    expected: str,
    *,
    match: str = "contains",
    ignore_case: bool = False,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """`match` is `contains`, `equals` or `pattern` (a regular expression found anywhere in
    the text). Spaces are compared as the page shows them: runs of white space are one. With
    `negate` the text must not match."""
    if match == "contains":
        return _assert(
            session,
            locator,
            lambda target: _expected(target, "to_contain_text", negate)(
                expected, ignore_case=ignore_case, timeout=timeout_ms
            ),
            "The text of the element contains the text it must not contain."
            if negate
            else "The text of the element does not contain the expected text.",
        )
    if match == "equals":
        return _assert(
            session,
            locator,
            lambda target: _expected(target, "to_have_text", negate)(
                expected, ignore_case=ignore_case, timeout=timeout_ms
            ),
            "The text of the element is the text it must not be."
            if negate
            else "The text of the element is not the expected text.",
        )
    if match != "pattern":
        raise WebFailure("match_invalid", "The text match must be contains, equals or pattern.")
    pattern = _pattern(expected, ignore_case)
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_have_text", negate)(pattern, timeout=timeout_ms),
        "The text of the element matches the pattern it must not match."
        if negate
        else "The text of the element does not match the pattern.",
    )


def _pattern(expected: str, ignore_case: bool = False) -> re.Pattern[str]:
    try:
        return re.compile(expected, re.IGNORECASE if ignore_case else 0)
    except re.error:
        raise WebFailure(
            "pattern_invalid", "The expected text is not a valid regular expression."
        ) from None


def assert_value(
    session: WebSession,
    locator: LocatorJson,
    expected: str,
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_have_value", negate)(expected, timeout=timeout_ms),
        "The value of the field is the one it must not be."
        if negate
        else "The value of the field is not the expected one.",
    )


def assert_values(
    session: WebSession,
    locator: LocatorJson,
    expected: Sequence[str],
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """The options that a drop-down list with more than one choice has selected, in order."""
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_have_values", negate)(
            list(expected), timeout=timeout_ms
        ),
        "The selected values of the field are the ones they must not be."
        if negate
        else "The selected values of the field are not the expected ones.",
    )


def assert_checked(
    session: WebSession, locator: LocatorJson, *, checked: bool = True, timeout_ms: float
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: target.to_be_checked(checked=checked, timeout=timeout_ms),
        "The element is not checked." if checked else "The element is checked.",
    )


def assert_snapshot(
    session: WebSession,
    locator: LocatorJson,
    expected: str,
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """`expected` is an accessibility snapshot in the YAML form of the browser library."""
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_match_aria_snapshot", negate)(
            expected, timeout=timeout_ms
        ),
        "The accessibility tree of the element matches the snapshot it must not match."
        if negate
        else "The accessibility tree of the element does not match the snapshot.",
    )


def assert_state(
    session: WebSession,
    locator: LocatorJson,
    state: str,
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """Wait until the element is enabled, disabled, editable, hidden, focused, empty,
    attached or in the viewport; with `negate`, until it is not."""
    if state not in _ASSERTED_STATES:
        raise WebFailure(
            "state_invalid",
            "The state must be enabled, disabled, editable, hidden, focused, empty, attached "
            "or in_viewport.",
        )
    name, shown = _ASSERTED_STATES[state]
    return _assert(
        session,
        locator,
        lambda target: _expected(target, name, negate)(timeout=timeout_ms),
        f"The element was still {shown} after {seconds(timeout_ms)} seconds."
        if negate
        else f"The element did not become {shown} within {seconds(timeout_ms)} seconds.",
    )


def assert_count(
    session: WebSession,
    locator: LocatorJson,
    expected: int,
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """Wait until the locator finds `expected` elements; with `negate`, another number."""
    if expected < 0:
        raise WebFailure("count_invalid", "The number of elements cannot be negative.")
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_have_count", negate)(expected, timeout=timeout_ms),
        f"The locator still found {expected} elements after {seconds(timeout_ms)} seconds."
        if negate
        else f"The locator did not find {expected} elements within {seconds(timeout_ms)} seconds.",
    )


def assert_property(
    session: WebSession,
    locator: LocatorJson,
    property: str,
    expected: str | None,
    *,
    name: str | None = None,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """Wait until a property of the element has the expected text: an attribute or a style
    (named by `name`), the class (all of it, or `contains_class`: some of its names), the
    id, the role, or the accessible name, description or error message. An attribute without
    `expected` must only be there. With `negate` the property must not have the text."""
    if property not in _PROPERTIES:
        raise WebFailure(
            "property_invalid",
            f"The property must be one of {', '.join(_PROPERTIES)}.",
        )
    assertion, named, shown = _PROPERTIES[property]
    if named and not name:
        raise WebFailure("name_empty", f"The step has no name of the {shown}.")
    if expected is None and property != "attribute":
        raise WebFailure("expected_missing", "The step has no expected text.")
    arguments: list[Any] = [name] if named else []
    if expected is not None:
        # The library checks that a role is one it knows.
        arguments.append(expected)
    return _assert(
        session,
        locator,
        lambda target: _expected(target, assertion, negate)(*arguments, timeout=timeout_ms),
        f"The {shown} of the element is the one it must not be."
        if negate
        else f"The {shown} of the element is not the expected one.",
    )


def assert_js_property(
    session: WebSession,
    locator: LocatorJson,
    name: str,
    expected: object,
    *,
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """Wait until a JavaScript property of the element (`value`, `checked`, `dataset`) has
    the expected value, compared as JSON values are; with `negate`, another value."""
    if not name:
        raise WebFailure("name_empty", "The step has no name of the property.")
    return _assert(
        session,
        locator,
        lambda target: _expected(target, "to_have_js_property", negate)(
            name, expected, timeout=timeout_ms
        ),
        "The JavaScript property of the element is the value it must not be."
        if negate
        else "The JavaScript property of the element is not the expected value.",
    )


def assert_page(
    session: WebSession,
    property: str,
    expected: str,
    *,
    match: str = "equals",
    negate: bool = False,
    timeout_ms: float,
) -> Timing:
    """Wait until the title or the URL of the current page is the expected text, or matches
    it (`match` is `pattern`: a regular expression found anywhere); with `negate`, until it
    is not."""
    if property not in ("title", "url"):
        raise WebFailure("property_invalid", "The property must be title or url.")
    if match not in ("equals", "pattern"):
        raise WebFailure("match_invalid", "The match must be equals or pattern.")
    wanted: str | re.Pattern[str] = expected if match == "equals" else _pattern(expected)
    shown = "title" if property == "title" else "URL"
    return _assert(
        session,
        None,
        lambda target: _expected(target, f"to_have_{property}", negate)(wanted, timeout=timeout_ms),
        f"The {shown} of the page is the one it must not be."
        if negate
        else f"The {shown} of the page is not the expected one.",
    )


# Reading -----------------------------------------------------------------------------------


def get_text(session: WebSession, locator: LocatorJson, *, timeout_ms: float) -> tuple[str, Timing]:
    """The text of the element as the page shows it."""
    return _on_element(
        session,
        locator,
        lambda target: target.inner_text(timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )


def get_value(
    session: WebSession, locator: LocatorJson, *, timeout_ms: float
) -> tuple[str, Timing]:
    return _on_element(
        session,
        locator,
        lambda target: target.input_value(timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )


def get_attribute(
    session: WebSession, locator: LocatorJson, name: str, *, timeout_ms: float
) -> tuple[str | None, Timing]:
    """The value of an attribute; None when the element does not have it."""
    if not name:
        raise WebFailure("name_empty", "The step has no attribute name.")
    return _on_element(
        session,
        locator,
        lambda target: target.get_attribute(name, timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )


def count(session: WebSession, locator: LocatorJson) -> tuple[int, Timing]:
    """How many elements the locator finds now. It does not wait."""
    return session.timed(lambda page: resolve(page, locator).count())


def get_state(
    session: WebSession, locator: LocatorJson, state: str, *, timeout_ms: float
) -> tuple[bool, Timing]:
    """True when the element is visible, hidden, enabled, disabled, editable or checked
    now. `visible` and `hidden` do not wait for the element; the others wait until it is in
    the page."""
    if state not in _READ_STATES:
        raise WebFailure(
            "state_invalid",
            "The state must be visible, hidden, enabled, disabled, editable or checked.",
        )

    def read(target: Locator) -> bool:
        match state:
            case "visible":
                return target.is_visible()
            case "hidden":
                return target.is_hidden()
            case "enabled":
                return target.is_enabled(timeout=timeout_ms)
            case "disabled":
                return target.is_disabled(timeout=timeout_ms)
            case "editable":
                return target.is_editable(timeout=timeout_ms)
            case _:
                return target.is_checked(timeout=timeout_ms)

    return _on_element(session, locator, read, timeout_ms=timeout_ms)


def get_html(
    session: WebSession, locator: LocatorJson | None, *, timeout_ms: float
) -> tuple[str, Timing]:
    """The HTML inside the element; without one, the HTML of the whole document."""
    if locator is None:
        return session.timed(lambda page: page.content())
    return _on_element(
        session,
        locator,
        lambda target: target.inner_html(timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )


def get_page(session: WebSession) -> tuple[tuple[str, str], Timing]:
    """The title and the URL of the current page."""
    return session.timed(lambda page: (_title(page), page.url))


def get_box(
    session: WebSession, locator: LocatorJson, *, timeout_ms: float
) -> tuple[dict[str, float] | None, Timing]:
    """Where the element is: `x`, `y` (from the top left corner of the viewport), `width` and
    `height`, in CSS pixels. None when it is not visible."""

    def read(target: Locator) -> dict[str, float] | None:
        box = target.bounding_box(timeout=timeout_ms)
        if box is None:
            return None
        return {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]}

    return _on_element(session, locator, read, timeout_ms=timeout_ms)


def get_texts(session: WebSession, locator: LocatorJson) -> tuple[list[str], Timing]:
    """The text of each element the locator finds now, as the page shows it. It does not
    wait."""
    return session.timed(lambda page: resolve(page, locator).all_inner_texts())


def screenshot(
    session: WebSession,
    *,
    scope: str = "viewport",
    locator: LocatorJson | None = None,
    mask: Sequence[LocatorJson] = (),
    timeout_ms: float,
) -> tuple[bytes, Timing]:
    """A PNG picture of the viewport, of the full page or of one element. The elements of
    `mask`, and those that received a secret or a sensitive value, are covered by a box."""
    if scope not in ("viewport", "full_page", "element"):
        raise WebFailure("scope_invalid", "The scope must be viewport, full_page or element.")
    if scope == "element" and locator is None:
        raise WebFailure("locator_missing", "A picture of an element needs a locator.")

    def act(page: Page) -> bytes:
        return session.screenshot(
            page,
            full_page=scope == "full_page",
            element=resolve(page, locator) if scope == "element" and locator is not None else None,
            mask=[resolve(page, item) for item in mask],
            timeout_ms=timeout_ms,
        )

    try:
        return session.timed(act)
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The picture was not taken within {seconds(timeout_ms)} seconds."
        ) from None


def evaluate(
    session: WebSession, expression: str, argument: object = None, *, timeout_ms: float
) -> tuple[Any, Timing]:
    """Run a JavaScript expression in the page and give its result. When the expression is
    a function, it is called with `argument`; a promise is awaited."""
    if not expression.strip():
        raise WebFailure("expression_empty", "The step has no script to run.")
    script = _SCRIPT.format(expression=expression)

    def act(page: Page) -> Any:
        try:
            return page.evaluate(script, [argument, timeout_ms])
        except Error as error:
            if _LATE in error.message:
                raise WebTimeout(
                    "web_timeout",
                    f"The script did not finish within {seconds(timeout_ms)} seconds.",
                ) from None
            raise

    return session.timed(act)


def pdf(
    session: WebSession,
    *,
    name: str = "page.pdf",
    paper: str = "A4",
    landscape: bool = False,
    background: bool = False,
) -> tuple[Path, Timing]:
    """Print the current page as a PDF file, in the working folder of the session until the
    browser closes. Only Chromium without a window can print."""
    settings = session.settings
    if settings.engine != "chromium" or not settings.headless:
        raise WebFailure(
            "pdf_not_supported", "Only Chromium without a window (headless) can make a PDF."
        )
    if paper not in _PAPERS:
        raise WebFailure("paper_invalid", f"The paper must be one of {', '.join(_PAPERS)}.")
    path = session.new_file(name if name.lower().endswith(".pdf") else name + ".pdf")
    _, timing = session.timed(
        lambda page: page.pdf(
            path=path, format=paper, landscape=landscape, print_background=background
        )
    )
    return path, timing


# Scripts and styles ------------------------------------------------------------------------


def add_script(session: WebSession, script: str, *, every_document: bool = False) -> Timing:
    """Run a script in the current document, as a `script` element; with `every_document`,
    in every document that the pages open from now on, before their own scripts."""
    if not script.strip():
        raise WebFailure("script_empty", "The step has no script.")

    def act(page: Page) -> None:
        if every_document:
            page.context.add_init_script(script)
        else:
            page.add_script_tag(content=script).dispose()

    _, timing = session.timed(act)
    return timing


def add_style(session: WebSession, css: str) -> Timing:
    """Add a style sheet to the current document, as a `style` element."""
    if not css.strip():
        raise WebFailure("style_empty", "The step has no style.")
    _, timing = session.timed(lambda page: page.add_style_tag(content=css).dispose())
    return timing


def set_content(
    session: WebSession, html: str, *, wait_until: str = "load", timeout_ms: float
) -> Timing:
    """Replace the document of the current page with `html`, and wait for an event of it."""
    event = _event(wait_until)
    try:
        _, timing = session.timed(
            lambda page: page.set_content(html, wait_until=event, timeout=timeout_ms)
        )
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The page did not finish loading within {seconds(timeout_ms)} seconds."
        ) from None
    return timing


# Pages and browser -------------------------------------------------------------------------


def new_page(
    session: WebSession, url: str | None = None, *, timeout_ms: float
) -> tuple[int, Timing | None]:
    """Open a new page, make it the current one and open `url` there. Gives the index of
    the page among the open pages, and the timing of the navigation."""
    page = session.new_page()
    timing = None if not url else goto(session, url, timeout_ms=timeout_ms)
    return session.pages().index(page), timing


def find_page(
    session: WebSession, *, index: int | None = None, text: str | None = None
) -> int | None:
    """Make an open page the current one: the page at `index` (from 0, in the order the
    pages opened), or the first page whose URL or title holds `text`. Gives its index; None
    when there is no such page."""
    pages = session.pages()
    if index is not None and text is None:
        found = index if 0 <= index < len(pages) else None
    elif text is not None and index is None:
        found = next(
            (
                number
                for number, page in enumerate(pages)
                if text in page.url or text in _title(page)
            ),
            None,
        )
    else:
        raise WebFailure(
            "page_choice_invalid", "Give the index of the page or a part of its URL or title."
        )
    if found is not None:
        session.activate(pages[found])
    return found


def switch_page(
    session: WebSession,
    *,
    index: int | None = None,
    text: str | None = None,
    timeout_ms: float,
    wait: Callable[[float], None],
) -> int:
    """As `find_page`, but wait up to `timeout_ms` for the page, which may not be open yet: a
    pop-up opens a moment after the click. `wait` pauses for some milliseconds between two
    looks; it may raise `NodeTimeout` when the step has no time left."""
    ends = time.monotonic() + timeout_ms / 1000
    late = WebTimeout("web_timeout", f"No open page matched within {seconds(timeout_ms)} seconds.")
    while (found := find_page(session, index=index, text=text)) is None:
        left = (ends - time.monotonic()) * 1000
        if left <= 0:
            raise late
        try:
            wait(min(_PAGE_POLL_MS, left))
        except NodeTimeout:
            raise late from None
    return found


def _title(page: Page) -> str:
    try:
        return page.title()
    except Error:
        # The page is between two documents: it has no title now.
        return ""


def set_viewport(session: WebSession, width: int, height: int) -> None:
    """Change the size of the current page, in CSS pixels."""
    if width <= 0 or height <= 0:
        raise WebFailure("size_invalid", "The width and the height must be more than zero.")
    session.timed(
        lambda page: page.set_viewport_size({"width": width, "height": height}), settle=False
    )


def dialog(
    session: WebSession,
    *,
    accept: bool = True,
    prompt_text: str | None = None,
    seen: Callable[[str], None],
) -> None:
    """Say what to do with the next dialog of the current page (alert, confirm, prompt,
    before unload). `seen` gets its message when it comes. Without this, the browser
    library dismisses every dialog."""

    def answer(opened: Dialog) -> None:
        seen(opened.message)
        try:
            if accept:
                opened.accept(prompt_text)
            else:
                opened.dismiss()
        except Error as error:
            # It runs inside the event loop of the library: an error must not leave it.
            _LOG.info("a dialog could not be answered: %s", error.message)

    session.timed(lambda page: page.once("dialog", answer), settle=False)


def handle_overlay(
    session: WebSession,
    locator: LocatorJson,
    *,
    remove: bool = False,
    click: LocatorJson | None = None,
    times: int | None = None,
) -> None:
    """From now on, when the element of `locator` (a banner, a dialog of the site) shows up
    in the current page before an action, click `click` (the element itself when it is None)
    and go on with the action; at most `times` times. With `remove`, stop doing it."""
    if times is not None and times < 1:
        raise WebFailure("times_invalid", "The number of times must be one or more.")

    def act(page: Page) -> None:
        overlay = resolve(page, locator)
        if remove:
            page.remove_locator_handler(overlay)
            return

        def handle(found: Locator) -> None:
            target = found if click is None else resolve(page, click)
            try:
                target.click(timeout=time_left(session.remaining_ms()))
            except (Error, WebTimeout) as error:
                # It runs inside an action of the library: the action goes on, and fails in
                # its own time when the element stays.
                _LOG.info("an element that showed up could not be clicked: %s", error)

        page.add_locator_handler(overlay, handle, times=times)

    session.timed(act, settle=False)


# Context settings --------------------------------------------------------------------------


def set_geolocation(
    session: WebSession,
    latitude: float | None,
    longitude: float | None,
    *,
    accuracy: float | None = None,
) -> None:
    """The position that the pages get from the browser, in degrees, and its accuracy in
    metres. Without a latitude and a longitude the pages get no position. The pages see it
    only with the permission `geolocation`."""
    if latitude is None and longitude is None:
        session.timed(lambda page: page.context.set_geolocation(None), settle=False)
        return
    if (
        latitude is None
        or longitude is None
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
        or (accuracy is not None and not accuracy >= 0)
    ):
        raise WebFailure(
            "position_invalid",
            "The position needs a latitude from -90 to 90 and a longitude from -180 to 180; "
            "the accuracy cannot be negative.",
        )
    where = {"latitude": latitude, "longitude": longitude}
    if accuracy is not None:
        where["accuracy"] = accuracy
    session.timed(lambda page: page.context.set_geolocation(cast(Any, where)), settle=False)


def set_permissions(
    session: WebSession, permissions: Sequence[str], *, origin: str | None = None
) -> None:
    """The permissions that the pages have (`geolocation`, `notifications`, `camera`, ...),
    for every site or only for `origin`, in place of those given before. An empty list
    takes every permission back."""

    def act(page: Page) -> None:
        page.context.clear_permissions()
        if not permissions:
            return
        try:
            page.context.grant_permissions(list(permissions), origin=origin)
        except Error as error:
            if "Unknown permission" not in error.message:
                raise
            raise WebFailure(
                "permission_invalid", "The browser does not know one of the permissions."
            ) from None

    session.timed(act, settle=False)


def set_offline(session: WebSession, offline: bool) -> None:
    """Cut the pages off the network, or connect them again."""
    session.timed(lambda page: page.context.set_offline(offline), settle=False)


def set_headers(session: WebSession, headers: Mapping[str, str | Secret]) -> None:
    """The headers that every request of the pages carries from now on, in place of those
    given before. A secret value is masked in the network log and in the trace."""
    private = False
    for value in headers.values():
        if isinstance(value, Secret):
            session.keep_private(value.reveal())
            private = True
    session.timed(
        lambda page: page.context.set_extra_http_headers(
            {name: _reveal(value) for name, value in headers.items()}
        ),
        private=private,
        settle=False,
    )


def emulate_media(session: WebSession, **features: str | None) -> None:
    """The media features of CSS that the current page sees: `media` (`screen`, `print`),
    `color_scheme`, `reduced_motion`, `forced_colors` and `contrast`. A feature that is None
    stays as it is."""
    given = {name: value for name, value in features.items() if value is not None}
    for name, value in given.items():
        allowed = _MEDIA_FEATURES.get(name)
        if allowed is None or value not in allowed:
            raise WebFailure(
                "media_invalid", "A media feature, or its value, is not one the browser knows."
            )
    session.timed(lambda page: page.emulate_media(**cast(Any, given)), settle=False)


def clock(
    session: WebSession,
    action: str,
    *,
    at: datetime | None = None,
    duration_ms: int | None = None,
) -> None:
    """The clock of the pages: `install` a clock that the test drives (at `at`, else now),
    `fast_forward` or `run_for` it by `duration_ms` (`run_for` also fires every timer on the
    way), `pause_at` a time, `resume` it, or fix the time the pages read (`set_fixed_time`,
    `set_system_time`)."""
    if action not in _CLOCK_ACTIONS:
        raise WebFailure(
            "action_invalid", f"The clock action must be one of {', '.join(_CLOCK_ACTIONS)}."
        )
    if action in ("fast_forward", "run_for") and (duration_ms is None or duration_ms < 0):
        raise WebFailure("duration_invalid", "The clock needs a duration of zero or more.")
    if action in ("pause_at", "set_fixed_time", "set_system_time") and at is None:
        raise WebFailure("time_missing", "The clock needs a time.")

    def act(page: Page) -> None:
        driven = page.context.clock
        match action:
            case "install":
                driven.install(time=at)
            case "fast_forward":
                driven.fast_forward(cast(int, duration_ms))
            case "run_for":
                driven.run_for(cast(int, duration_ms))
            case "resume":
                driven.resume()
            case "pause_at":
                driven.pause_at(cast(datetime, at))
            case "set_fixed_time":
                driven.set_fixed_time(cast(datetime, at))
            case _:
                driven.set_system_time(cast(datetime, at))

    session.timed(act, settle=False)


# Cookies and storage -----------------------------------------------------------------------


def get_cookies(session: WebSession, url: str | None = None) -> tuple[dict[str, Secret], Timing]:
    """The cookies that the browser sends to `url`, else to the current page (or every
    cookie, when the page has no web address yet), by name. Their values are secrets: they
    are credentials, so no report shows them."""

    def act(page: Page) -> dict[str, Secret]:
        address = url or page.url
        found = page.context.cookies(address if address.startswith("http") else None)
        return {cookie["name"]: Secret(cookie["value"]) for cookie in found}

    return session.timed(act)


def add_cookie(
    session: WebSession,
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
) -> Timing:
    """Give the browser a cookie, for `url`, or for `domain` and `path`, else for the current
    page. A secret value is masked in the network log and in the trace."""
    if not name:
        raise WebFailure("name_empty", "The cookie has no name.")
    if same_site is not None and same_site not in _SAME_SITE:
        raise WebFailure("same_site_invalid", "The same site rule must be Strict, Lax or None.")
    private = isinstance(value, Secret)
    if isinstance(value, Secret):
        session.keep_private(value.reveal())

    def act(page: Page) -> None:
        cookie: dict[str, Any] = {"name": name, "value": _reveal(value)}
        if domain:
            cookie.update(domain=domain, path=path)
        else:
            cookie["url"] = url or page.url
        if expires is not None:
            cookie["expires"] = expires.timestamp()
        cookie.update(httpOnly=http_only, secure=secure)
        if same_site is not None:
            cookie["sameSite"] = _SAME_SITE[same_site]
        page.context.add_cookies([cast(Any, cookie)])

    _, timing = session.timed(act, private=private)
    return timing


def clear_cookies(
    session: WebSession,
    *,
    name: str | None = None,
    domain: str | None = None,
    path: str | None = None,
) -> Timing:
    """Remove the cookies of the browser: those with this name, domain and path, or all."""
    _, timing = session.timed(
        lambda page: page.context.clear_cookies(name=name, domain=domain, path=path)
    )
    return timing


def save_storage_state(
    session: WebSession, *, name: str = "storage-state.json"
) -> tuple[Path, Timing]:
    """Write the cookies and the local storage of the browser into a file of the working
    folder of the session, for `load_storage_state`. The file goes away when the browser
    closes; it holds credentials, so it is given as a path and never as a value."""
    path = session.new_file(name)
    _, timing = session.timed(lambda page: page.context.storage_state(path=path))
    return path, timing


def load_storage_state(session: WebSession, file: str) -> Timing:
    """Give the browser the cookies and the local storage of a file that `save_storage_state`
    wrote, or of a file of the assets of the test case, in place of its own."""
    try:
        state = json.loads(session.input_file(file)["buffer"])
    except ValueError:
        state = None
    if not isinstance(state, dict):
        raise WebFailure("file_invalid", "The file is not a storage state of the browser.")
    _, timing = session.timed(lambda page: page.context.set_storage_state(cast(Any, state)))
    return timing


def get_storage(session: WebSession, kind: str = "local") -> tuple[dict[str, Secret], Timing]:
    """The items of the local or of the session storage of the current page, by name. Their
    values are secrets: they often hold credentials, so no report shows them."""
    if kind not in _STORAGES:
        raise WebFailure("storage_invalid", "The storage must be local or session.")
    return session.timed(
        lambda page: {item["name"]: Secret(item["value"]) for item in _storage(page, kind).items()}
    )


def set_storage(
    session: WebSession, name: str, value: str | Secret, *, kind: str = "local"
) -> Timing:
    """Write an item of the local or of the session storage of the current page. A secret
    value is masked in the trace."""
    if kind not in _STORAGES:
        raise WebFailure("storage_invalid", "The storage must be local or session.")
    if not name:
        raise WebFailure("name_empty", "The item has no name.")
    if isinstance(value, Secret):
        session.keep_private(value.reveal())
    _, timing = session.timed(
        lambda page: _storage(page, kind).set_item(name, _reveal(value)),
        private=isinstance(value, Secret),
    )
    return timing


def clear_storage(session: WebSession, *, kind: str = "local", name: str | None = None) -> Timing:
    """Remove an item of the local or of the session storage of the current page; without a
    name, every item."""
    if kind not in _STORAGES:
        raise WebFailure("storage_invalid", "The storage must be local or session.")

    def act(page: Page) -> None:
        storage = _storage(page, kind)
        if name:
            storage.remove_item(name)
        else:
            storage.clear()

    _, timing = session.timed(act)
    return timing


def _storage(page: Page, kind: str) -> Any:
    return page.local_storage if kind == "local" else page.session_storage


# Network -----------------------------------------------------------------------------------


def route(
    session: WebSession,
    url: str,
    *,
    action: str = "fulfill",
    status: int = 200,
    body: str | Secret = "",
    content_type: str | None = None,
    headers: Mapping[str, str] | None = None,
    error: str = "failed",
) -> None:
    """From now on, answer the requests of the pages whose URL matches `url` (as in
    `expect_url`): `fulfill` them with `status`, `body`, `content_type` and `headers`,
    `abort` them with the network `error`, or `continue` them to the server with `headers`
    added. Only texts of the test case are sent: never a file of the machine. A secret body
    is masked in the trace."""
    if not url:
        raise WebFailure("url_empty", "The route has no URL pattern.")
    if action not in ("fulfill", "abort", "continue"):
        raise WebFailure("action_invalid", "The action must be fulfill, abort or continue.")
    if not 100 <= status <= 599:
        raise WebFailure("status_invalid", "The status must be from 100 to 599.")
    if error not in _ABORT_ERRORS:
        raise WebFailure("error_invalid", f"The error must be one of {', '.join(_ABORT_ERRORS)}.")
    if isinstance(body, Secret):
        session.keep_private(body.reveal())
    added = dict(headers or {})

    def answer(held: Route) -> None:
        try:
            if action == "abort":
                held.abort(error)
            elif action == "fulfill":
                held.fulfill(
                    status=status, body=_reveal(body), content_type=content_type, headers=added
                )
            else:
                held.continue_(headers={**held.request.headers, **added} if added else None)
        except Error as failure:
            # It runs inside the event loop of the library: an error must not leave it.
            _LOG.info("a route could not answer a request: %s", failure.message.partition("\n")[0])

    session.timed(lambda page: session.route(url, _url_pattern(url), answer), settle=False)


def unroute(session: WebSession, url: str | None = None) -> None:
    """Remove the route of `url`; without one, every route, also a network log of
    `route_from_har`."""
    session.timed(lambda page: session.unroute(url or None), settle=False)


def route_from_har(session: WebSession, file: str, *, not_found: str = "abort") -> None:
    """From now on, answer the requests of the pages from a network log (HAR) of the assets
    of the test case, with its answers inside it. A request that the log does not hold is
    aborted, or, with `not_found` `fallback`, goes to the server."""
    if not_found not in ("abort", "fallback"):
        raise WebFailure("not_found_invalid", "Not found must be abort or fallback.")
    data = session.asset(file)
    try:
        log = json.loads(data)
    except ValueError:
        log = None
    if not isinstance(log, dict) or not isinstance(log.get("log"), dict):
        raise WebFailure("har_invalid", "The file is not a network log (HAR).")
    # An answer of the log may name a file beside it: it could be any file of the machine.
    if '"_file"' in json.dumps(log):
        raise WebFailure(
            "har_invalid",
            "The network log names files outside of it: only a log with its answers inside "
            "can be used.",
        )
    path = session.new_file(file)
    path.write_bytes(data)
    behaviour: Literal["abort", "fallback"] = "abort" if not_found == "abort" else "fallback"
    session.timed(
        lambda page: page.context.route_from_har(path, not_found=behaviour, update=False),
        settle=False,
    )


def route_web_socket(session: WebSession, url: str, *, reply: str | None = None) -> None:
    """From now on, the web sockets that the pages open to a URL that matches `url` do not
    reach the server: each message of the page gets `reply` as an answer, or, without a
    reply, the socket closes at once. It holds until the browser closes."""
    if not url:
        raise WebFailure("url_empty", "The route has no URL pattern.")

    def connected(socket: WebSocketRoute) -> None:
        try:
            if reply is None:
                socket.close()
            else:
                socket.on_message(lambda _: socket.send(reply))
        except Error as failure:
            _LOG.info("a web socket route failed: %s", failure.message.partition("\n")[0])

    session.timed(
        lambda page: page.context.route_web_socket(_url_pattern(url), connected), settle=False
    )


def watch_request(
    session: WebSession,
    name: str,
    url_pattern: str,
    *,
    method: str = "any",
    warning_ms: float | None = None,
    critical_ms: float | None = None,
) -> None:
    """From now on, the requests of the browser whose URL matches `url_pattern` (as in
    `expect_url`) and whose method is `method` are a detail named `name` of the step during
    which they end, with these limits."""
    if not name:
        raise WebFailure("name_empty", "The watched request has no name.")
    if not url_pattern:
        raise WebFailure("url_empty", "The watched request has no URL pattern.")
    if method != "any" and method not in _METHODS:
        raise WebFailure(
            "method_invalid", f"The method must be any or one of {', '.join(_METHODS)}."
        )
    for limit in (warning_ms, critical_ms):
        if limit is not None and not (math.isfinite(limit) and limit >= 0):
            raise WebFailure("limit_invalid", "A limit must be a number of zero or more.")
    session.watch(Watch(name, _url_pattern(url_pattern), method, warning_ms, critical_ms))


# HTTP and codes ----------------------------------------------------------------------------


def request(
    session: WebSession,
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: str | None = None,
    expected_status: int | None = None,
    timeout_ms: float,
) -> tuple[int, str, dict[str, str]]:
    """Make an HTTP call apart from the browser, with the cookies of the HTTP client of the
    run. Gives the status, the body as text and the headers of the answer."""
    if method not in _METHODS:
        raise WebFailure("method_invalid", f"The method must be one of {', '.join(_METHODS)}.")
    if not url:
        raise WebFailure("url_empty", "The step has no address to call.")
    try:
        response = session.requests().fetch(
            url,
            method=method,
            headers=dict(headers or {}),
            data=body,
            fail_on_status_code=False,
            timeout=timeout_ms,
        )
    except LibraryTimeout:
        raise WebTimeout(
            "web_timeout", f"The server did not answer within {seconds(timeout_ms)} seconds."
        ) from None
    except Error as error:
        # The rest of what the library says repeats the headers of the request.
        _LOG.info("an HTTP request failed: %s", error.message.partition("\n")[0])
        raise WebFailure("request_failed", "The HTTP request could not be made.") from None
    try:
        status, text, answer = response.status, response.text(), response.headers
    except Error as error:
        _LOG.info("the answer of an HTTP request could not be read: %s", error.message)
        raise WebFailure("request_failed", "The answer of the server could not be read.") from None
    finally:
        response.dispose()
    if expected_status is not None and status != expected_status:
        raise WebFailure(
            "status_unexpected",
            f"The server answered with the status {status}, not {expected_status}.",
        )
    return status, text, answer


def totp(secret: Secret, *, at: float, digits: int = 6, period_s: int = 30) -> Secret:
    """The time-based one-time password (RFC 6238, HMAC-SHA1) of a base32 secret at the Unix
    time `at`."""
    if not 6 <= digits <= 8:
        raise WebFailure("digits_invalid", "The code must have 6, 7 or 8 digits.")
    if period_s < 1:
        raise WebFailure("period_invalid", "The period must be one second or more.")
    text = secret.reveal().replace(" ", "").upper()
    try:
        key = base64.b32decode(text + "=" * (-len(text) % 8))
    except binascii.Error:
        raise WebFailure("secret_invalid", "The secret is not a valid base32 text.") from None
    counter = int(at // period_s).to_bytes(8, "big")
    digest = hmac.new(key, counter, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return Secret(str(number % 10**digits).zfill(digits))
