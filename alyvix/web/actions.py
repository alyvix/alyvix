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
import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Dialog, Error, Frame, Locator, Page, Request, expect
from playwright.sync_api import TimeoutError as LibraryTimeout

from alyvix.flow import NodeTimeout, Secret
from alyvix.web.details import Watch
from alyvix.web.errors import WebFailure, WebTimeout
from alyvix.web.locators import describe, resolve
from alyvix.web.session import DEFAULT_TIMEOUT_MS, Timing, WebSession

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


def _url_key(url: str) -> str:
    """A URL without its hash and without a final slash on its path, as Alyvix 4 compares
    them. The scheme and the host do not depend on the case of their letters."""
    parts = urlsplit(url.strip())
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _url_pattern(pattern: str) -> Callable[[str], bool]:
    """True for the URLs that a pattern takes. A `*` stands for any text; the hash and a
    final slash are not compared."""
    wanted = re.compile(".*".join(re.escape(part) for part in _url_key(pattern).split("*")))
    return lambda url: wanted.fullmatch(_url_key(url)) is not None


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
    here = _url_key(page.url)
    # The answer comes from the page, whose scripts may have changed `URL`.
    if not isinstance(href, str) or not href or _url_key(href) == here:
        target.click(timeout=left(), **options)
        return
    moved: list[object] = []

    def requested(request: Request) -> None:
        if request.is_navigation_request() and request.frame == page.main_frame:
            moved.append(request)

    def navigated(frame: Frame) -> None:
        # A new URL in the same document, as a single page application does it; a change of
        # the hash alone may be the menu.
        if frame == page.main_frame and _url_key(frame.url) != here:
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


def upload_file(
    session: WebSession, locator: LocatorJson, file: str, *, timeout_ms: float
) -> Timing:
    """Give a file of this machine to a file input."""
    path = Path(file)
    if not file or not path.is_file():
        raise WebFailure("file_not_found", "The file to upload was not found.")
    _, timing = _on_element(
        session,
        locator,
        lambda target: target.set_input_files(path, timeout=timeout_ms),
        timeout_ms=timeout_ms,
    )
    return timing


def download(
    session: WebSession, locator: LocatorJson, *, timeout_ms: float
) -> tuple[Path, str, Timing]:
    """Click an element and wait for the download it starts. Gives the file, which the
    browser keeps until it closes, and the name the server suggested."""

    def act(page: Page) -> tuple[Path, str]:
        with page.expect_download(timeout=timeout_ms) as started:
            resolve(page, locator).click(timeout=timeout_ms)
        # shortcut: the library has no time limit for the end of a download; a download that
        # never ends keeps the step waiting. Cancel it from a timer if that is ever seen.
        return started.value.path(), started.value.suggested_filename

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


def _assert(
    session: WebSession,
    locator: LocatorJson,
    check: Callable[[Locator], None],
    failed: str,
) -> Timing:
    """Wait until an assertion on the element is true; else fail with `failed`."""
    try:
        _, timing = session.timed(lambda page: check(resolve(page, locator)))
    except AssertionError:
        # What the library says holds texts of the page: it stays out of the log too.
        raise WebFailure("assertion_failed", failed) from None
    return timing


def assert_visible(
    session: WebSession, locator: LocatorJson, *, visible: bool = True, timeout_ms: float
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: expect(target).to_be_visible(visible=visible, timeout=timeout_ms),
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
    timeout_ms: float,
) -> Timing:
    """`match` is `contains`, `equals` or `pattern` (a regular expression found anywhere in
    the text). Spaces are compared as the page shows them: runs of white space are one."""
    if match == "contains":
        return _assert(
            session,
            locator,
            lambda target: expect(target).to_contain_text(
                expected, ignore_case=ignore_case, timeout=timeout_ms
            ),
            "The text of the element does not contain the expected text.",
        )
    if match == "equals":
        return _assert(
            session,
            locator,
            lambda target: expect(target).to_have_text(
                expected, ignore_case=ignore_case, timeout=timeout_ms
            ),
            "The text of the element is not the expected text.",
        )
    if match != "pattern":
        raise WebFailure("match_invalid", "The text match must be contains, equals or pattern.")
    try:
        pattern = re.compile(expected, re.IGNORECASE if ignore_case else 0)
    except re.error:
        raise WebFailure(
            "pattern_invalid", "The expected text is not a valid regular expression."
        ) from None
    return _assert(
        session,
        locator,
        lambda target: expect(target).to_have_text(pattern, timeout=timeout_ms),
        "The text of the element does not match the pattern.",
    )


def assert_value(
    session: WebSession, locator: LocatorJson, expected: str, *, timeout_ms: float
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: expect(target).to_have_value(expected, timeout=timeout_ms),
        "The value of the field is not the expected one.",
    )


def assert_checked(
    session: WebSession, locator: LocatorJson, *, checked: bool = True, timeout_ms: float
) -> Timing:
    return _assert(
        session,
        locator,
        lambda target: expect(target).to_be_checked(checked=checked, timeout=timeout_ms),
        "The element is not checked." if checked else "The element is checked.",
    )


def assert_snapshot(
    session: WebSession, locator: LocatorJson, expected: str, *, timeout_ms: float
) -> Timing:
    """`expected` is an accessibility snapshot in the YAML form of the browser library."""
    return _assert(
        session,
        locator,
        lambda target: expect(target).to_match_aria_snapshot(expected, timeout=timeout_ms),
        "The accessibility tree of the element does not match the snapshot.",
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
