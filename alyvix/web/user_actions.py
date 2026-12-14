# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a user does in the pages of a browser session, for the recorder of test cases.

The actions come from the recorder of the browser library, on its event stream: no window of
the library opens, and no page script of the library is kept in this repository. The page
works as it does in the recorder of the library: the element under the mouse is marked and
shows its locator, a right click offers the actions on the element, and the assertion tools
have the dialogs of the library. This is an internal part of the library: its version is
pinned, and `tests/test_user_actions.py` fails when the function or the shape of its events
changes. `docs/browser-library-coverage.md` lists every internal part that is used, what breaks
when it changes, and the steps of an upgrade of the library.

The library tells the action and its selector, some of them half a second late, and nothing
about a navigation that an action caused. A small page script of our own (`user_actions.js`)
tells the rest: where the element was, whether it hides its text, and that the user ended the
recording; it also shows the bar with the assertion tools, because the library shows its
toolbar only together with its own window. The navigations come from the events of the pages.
"""

import json
import logging
import math
import sys
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib import resources
from itertools import pairwise
from typing import Any, Final

from playwright.sync_api import BrowserContext, Error, Frame, Page

from alyvix.web.actions import url_key
from alyvix.web.session import WebSession

_LOG = logging.getLogger(__name__)

_BINDING: Final = "__alyvix_recorder"
_SHOW_BAR: Final = "label => window.__alyvix_recorder_bar && window.__alyvix_recorder_bar(label)"
# A picture never shows the bar of the recording, nor what the library draws over the page.
_NO_BAR: Final = "x-alyvix-recorder, x-pw-glass { display: none !important; }"
# The same for a picture that covers secrets: the library draws the covers as it draws its
# marks, in an element that it adds for the picture, so only the elements that are there
# before the picture are hidden.
_TAG_MARKS: Final = """() => document.querySelectorAll('x-pw-glass').forEach(
    glass => glass.setAttribute('data-alyvix-recorder', ''))"""
_NO_MARKS: Final = (
    "x-alyvix-recorder, x-pw-glass[data-alyvix-recorder] { display: none !important; }"
)
# How many times the pick that makes the recorder of the library is asked to end.
_PRIME_ROUNDS: Final = 20
# The corner of the document of a frame in the viewport of the frame above it.
FRAME_CORNER: Final = """element => {
    const box = element.getBoundingClientRect();
    return [box.x + element.clientLeft, box.y + element.clientTop];
}"""
# The library keeps a click of the left button and a navigation of the address bar for this
# time before it tells them, to see whether more clicks or redirects follow.
_HELD_S: Final = 0.5
# A navigation is told this long after its last redirect: an action that the library held
# comes out first when it caused the navigation.
_NAVIGATION_SETTLE_S: Final = 0.8
# A navigation waits this long, at most, for a click that the page saw before it and that
# the library has not told yet: a busy machine tells a click later than the time above.
_CLICK_PATIENCE_S: Final = 3.0
_START_TIMEOUT_MS: Final = 15_000
_PICTURE_TIMEOUT_MS: Final = 5_000
# The picture of a target shows the page before the action: one that takes longer than
# this is too late for that, and it holds back the pictures that come after it.
_TARGET_PICTURE_TIMEOUT_MS: Final = 2_000
# How many targets and page events are remembered: an action is matched within a few events.
_KEPT: Final = 64
_NO_PAGE: Final = frozenset({"", "about:blank"})
_POINTER_EVENTS: Final = frozenset({"click", "auxclick", "contextmenu"})
# The DOM event that the library makes a click of, by the button of the click.
_CLICK_EVENTS: Final = {"left": "click", "middle": "auxclick", "right": "contextmenu"}
# The names of the library for what Alyvix records, and the Alyvix names.
_NAMES: Final = {
    "click": "click",
    "fill": "fill",
    "press": "press",
    "check": "check",
    "uncheck": "uncheck",
    "select": "select",
    "hover": "hover",
    "setInputFiles": "upload_file",
    "navigate": "goto",
    "openPage": "new_page",
    "closePage": "close_page",
    "assertVisible": "assert_visible",
    "assertText": "assert_text",
    "assertValue": "assert_value",
    "assertChecked": "assert_checked",
    "assertSnapshot": "assert_snapshot",
}
# The bits of the key modifiers in an action of the library.
_MODIFIERS: Final = ((1, "Alt"), (2, "Control"), (4, "Meta"), (8, "Shift"))
_TEXT_KINDS: Final = frozenset({"text", "label", "placeholder", "alt", "title"})
_ROLE_OPTIONS: Final = {
    "checked": "checked",
    "disabled": "disabled",
    "selected": "selected",
    "expanded": "expanded",
    "pressed": "pressed",
    "includeHidden": "include_hidden",
    "level": "level",
}
_SYSTEMS: Final = {"win32": "windows", "darwin": "macos"}
# The family of text rasterisation of each operating system, as a capture context names it.
FONT_RENDERING: Final = {"windows": "directwrite", "linux": "freetype", "macos": "coretext"}


@dataclass(frozen=True)
class Shot:
    """The page as it was just before an action."""

    png: bytes
    # The element of the action in the picture, in device pixels: x, y, width, height. None
    # when the page could not say where it was.
    rect: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class UserAction:
    """One thing that the user did, or that happened to a page.

    `name` is one of: `click`, `fill`, `press`, `check`, `uncheck`, `select`, `hover`,
    `upload_file`, `goto` (an address typed by the user), `reached` (a page arrived at an
    address), `new_page`, `close_page`, `assert_visible`, `assert_text`, `assert_value`,
    `assert_checked`, `assert_snapshot`.
    """

    name: str
    # The element, as a locator of a test case (`common.schema.json#/$defs/locator`).
    locator: Mapping[str, Any] | None = None
    # What else the action has: `url`, `text`, `key`, `options`, `button`, `click_count`,
    # `modifiers`, `position`, `checked`, `substring`, `file`.
    values: Mapping[str, Any] = field(default_factory=dict)
    # True: the action takes the place of the one before it (more text in the same field).
    updates: bool = False
    # True: the text went into a field that hides it. `values` does not have the text.
    hidden: bool = False
    shot: Shot | None = None


@dataclass
class _Target:
    """An element that the page script announced, and the picture taken then."""

    page: Page
    # False while the picture is being taken.
    ready: bool = False
    shot: Shot | None = None


@dataclass(frozen=True)
class _PageEvent:
    """A DOM event that the page script saw before the library made an action of it."""

    # When the message of the page came in: within a few milliseconds of the event.
    at: float
    page: Page
    type: str
    target: str
    detail: int
    key: str
    hidden: bool


@dataclass(frozen=True)
class _Told:
    """An event of the recorder of the library, and when it came in."""

    at: float
    page: Page | None
    updates: bool
    data: Mapping[str, Any]

    @property
    def typed(self) -> bool:
        """True for an address that the user opened."""
        return self.data.get("name") == "navigate"


@dataclass(frozen=True)
class _Navigation:
    """A page that went to an address at the moment `at`, and that has not been told yet."""

    page: Page
    url: str
    at: float


class _UnknownLocator(Exception):
    """A locator of the library that the rules below do not know."""


class _Wait:
    """The picture of an action is still being taken."""


_WAIT: Final = _Wait()


class UserActions:
    """Watches the pages of a session and tells what the user does, in the order it happened.

    Use it on the thread of the session. The browser library gives events only while the
    thread waits in it: call `wait` in a loop, and `stop` at the end. An object can start
    again after a stop, on the same browser.
    """

    def __init__(
        self,
        session: WebSession,
        tell: Callable[[UserAction], None],
        *,
        pictures: bool = True,
        start_label: str = "Start recording",
        end_label: str = "Finish recording",
    ) -> None:
        self._session = session
        self._tell = tell
        # False: no picture is taken for the actions. It can change between two recordings.
        self.pictures = pictures
        self._start_label = start_label
        self._end_label = end_label
        self._installed = False
        self._recording = False
        # True while the user still brings the page to where the recording begins.
        self._waiting = False
        # True when the user pressed the button of the bar to begin.
        self._pressed = False
        # True while something else uses the pages (the inspector): nothing is told.
        self._paused = False
        # True once the recorder of the library exists for this browser.
        self._primed = False
        self._left = False
        self._context: BrowserContext | None = None
        self._watched: set[Page] = set()
        self._targets: dict[str, _Target] = {}
        self._events: deque[_PageEvent] = deque(maxlen=_KEPT)
        self._told: deque[_Told] = deque()
        self._navigations: list[_Navigation] = []
        # When the last thing came in (`_now`).
        self._last = 0.0
        # The address that each page was last told to be at, as a key (`url_key`).
        self._at: dict[Page, str] = {}

    @property
    def left(self) -> bool:
        """True when the user ended the recording in the page, or closed the browser."""
        return self._left

    def start(self, url: str | None = None, *, wait_for_user: bool = False) -> None:
        """Start to watch. With `url`, the current page goes there first, and that is told
        as a `goto`. A page that does not load does not stop the recording.

        `wait_for_user`: nothing is told, the `goto` neither, until the user presses the
        button of the bar: what was done before is how the user prepared the page.

        Raises `WebFailure` when the browser cannot start, and the errors of the browser
        library when the recorder cannot."""
        context = self._session.start()
        self._context = context
        if not self._installed:
            context.expose_binding(_BINDING, self._from_page)
            context.add_init_script(_script())
            context.on("page", self._watch)
            self._installed = True
        page = self._session.page
        self._left = False
        self._pressed = False
        self._paused = False
        self._waiting = wait_for_user
        self._recording = True
        # What came in after the last recording is not a part of this one.
        self._told.clear()
        self._navigations.clear()
        for open_page in self._session.pages():
            self._watch(open_page)
        if url is not None:
            url = _address(url)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=_START_TIMEOUT_MS)
            except Error as error:
                _LOG.info("the first page of a recording did not load: %s", error.message)
            if not wait_for_user:
                self._tell(UserAction("goto", values={"url": url}, shot=self._picture(page, None)))
        self._prime()
        if wait_for_user:
            self._show_bar(self._start_label)
        else:
            self._begin(context)

    def _begin(self, context: BrowserContext) -> None:
        """From here on the actions of the user are told."""
        self._waiting = False
        context._sync(context._impl_obj._start_recording({"language": "jsonl"}, self))
        self._show_bar(self._end_label)

    def _prime(self) -> None:
        """Make the recorder of the library for this browser, in the form of its own
        recorder. The library keeps one recorder for a browser, in the form its first user
        asked for: a recording that asks first gets a smaller one, which marks no element
        and shows no locator. A pick of the page asks for the full one, so a pick is begun
        and ended at once."""
        if self._primed:
            return
        page = self._session.page
        pick = page._loop.create_task(page._impl_obj.pick_locator())
        for _ in range(_PRIME_ROUNDS):
            # The pick moves on only while the library has the thread.
            page.cancel_pick_locator()
            if pick.done():
                break
            page.wait_for_timeout(50)
        if pick.done():
            # Its end is expected: nothing has to hear of it.
            pick.exception()
        else:
            pick.cancel()
            _LOG.warning("the pick that makes the recorder of the browser did not end")
        self._primed = True

    def pause(self) -> None:
        """Stop to tell what the user does, for the time something else uses the pages; what
        was held back is told first. Nothing happens when no recording goes on."""
        if not self._recording or self._paused:
            return
        self._paused = True
        context = self._context
        if not self._waiting and context is not None:
            try:
                context._sync(context._impl_obj._stop_recording())
            except Error as error:
                _LOG.info("the recorder of a browser did not stop: %s", error.message)
        self._process(final=True)
        self._targets.clear()
        self._events.clear()

    def resume(self) -> None:
        """Tell again what the user does, after `pause`."""
        if not self._recording or not self._paused:
            return
        self._paused = False
        context = self._context
        if not self._waiting and context is not None and self._live_page() is not None:
            try:
                self._begin(context)
            except Error as error:
                _LOG.info("the recorder of a browser did not start: %s", error.message)

    def wait(self, milliseconds: float) -> bool:
        """Let the events of the next `milliseconds` come in and tell what is complete.
        False when the recording is over: the user left it, or no page is open any more."""
        page = self._live_page()
        if page is None:
            self._left = True
            return False
        try:
            page.wait_for_timeout(milliseconds)
        except Error as error:
            # The page closed during the wait; the next call looks for another one.
            _LOG.debug("a wait of the recording ended early: %s", error.message)
        context = self._context
        if self._pressed and not self._paused and context is not None:
            self._pressed = False
            try:
                self._begin(context)
            except Error as error:
                # The browser went away at this moment: the next call ends the recording.
                _LOG.info("the recorder of a browser did not start: %s", error.message)
        self._process(final=False)
        return not self._left

    def stop(self) -> None:
        """Stop to watch, and tell what was still held back."""
        if not self._recording:
            return
        context = self._context
        if context is not None and self._live_page() is not None:
            try:
                if not self._waiting and not self._paused:
                    context._sync(context._impl_obj._stop_recording())
                self._show_bar(None)
            except Error as error:
                _LOG.info("the recorder of a browser did not stop: %s", error.message)
        self._process(final=True)
        self._recording = False
        self._waiting = False
        self._paused = False
        self._targets.clear()
        self._events.clear()

    # The sink of the recorder of the library. Its method names are fixed by the library, and
    # it calls them where no call of the library is allowed: they only take notes.

    def action_added(self, page: Any, data: Any, code: str) -> None:
        self._note(data, page, code, updates=False)

    def action_updated(self, page: Any, data: Any, code: str) -> None:
        self._note(data, page, code, updates=True)

    def _note(self, raw: Any, page: Any, code: str, *, updates: bool) -> None:
        try:
            data = json.loads(code)
        except ValueError:
            _LOG.warning("an action of the recorder could not be read")
            return
        if isinstance(data, dict):
            if isinstance(raw, dict) and data.get("name") == "assertSnapshot":
                # The line of code leaves the snapshot out.
                data["ariaSnapshot"] = raw.get("ariaSnapshot")
            self._told.append(_Told(self._now(), self._page_of(page), updates, data))

    def _now(self) -> float:
        """The time of something that came in: never the same time twice, so that what came
        in keeps its order. The clock of Windows stands still for 16 ms on Python 3.12 and
        older, and a click and the navigation it causes are closer than that."""
        self._last = max(time.monotonic(), math.nextafter(self._last, math.inf))
        return self._last

    def _page_of(self, impl: Any) -> Page | None:
        return next((page for page in self._watched if page._impl_obj is impl), None)

    # Pages -----------------------------------------------------------------------------------

    def _watch(self, page: Page) -> None:
        if page in self._watched:
            return
        self._watched.add(page)
        page.on("framenavigated", lambda frame: self._navigated(page, frame))
        page.on("close", lambda closed: self._watched.discard(closed))
        if self._recording:
            for frame in page.frames:
                try:
                    frame.evaluate(_script())
                except Error as error:
                    _LOG.debug("a frame did not take the page script: %s", error.message)

    def _navigated(self, page: Page, frame: Frame) -> None:
        if not self._recording or self._waiting or self._paused:
            return
        if frame != page.main_frame:
            return
        # A picture that is not complete when its page leaves is given up: the browser may
        # never answer, and a late picture may show the next page.
        for target in self._targets.values():
            if target.page is page:
                target.ready = True
        if frame.url in _NO_PAGE:
            return
        self._navigations.append(_Navigation(page, frame.url, self._now()))
        _LOG.debug("a navigation came at %.3f", self._navigations[-1].at)

    def _live_page(self) -> Page | None:
        context = self._context
        if context is None:
            return None
        try:
            return next((page for page in context.pages if not page.is_closed()), None)
        except Error:
            return None

    def _show_bar(self, label: str | None) -> None:
        for page in list(self._watched):
            try:
                page.evaluate(_SHOW_BAR, label)
            except Error as error:
                _LOG.debug("a page did not change its recording bar: %s", error.message)

    def picture_style(self, page: Page) -> str:
        """The style for a picture of `page` that covers secrets: it hides the bar of the
        recording and what the library draws over the page now."""
        for frame in page.frames:
            try:
                frame.evaluate(_TAG_MARKS)
            except Error as error:
                _LOG.debug("a frame did not hide the marks of the recorder: %s", error.message)
        return _NO_MARKS

    # Messages of the page script -------------------------------------------------------------

    def _from_page(self, source: Mapping[str, Any], message: object) -> str | None:
        # Any script of the page can call this. The browser library gives an error back to the
        # page with the places of the files of this program, so no error leaves from here.
        try:
            return self._told_by_page(source, message)
        except Exception:
            _LOG.warning("a message of the page could not be used", exc_info=True)
            return None

    def _told_by_page(self, source: Mapping[str, Any], message: object) -> str | None:
        if not self._recording or not isinstance(message, dict):
            return None
        kind = message.get("kind")
        if kind == "hello":
            return self._start_label if self._waiting else self._end_label
        if kind == "button":
            # The one button of the bar: it begins a recording that waits, or ends one.
            if self._waiting:
                self._pressed = True
            else:
                self._left = True
        elif self._waiting or self._paused:
            return None
        elif kind == "target" and isinstance(message.get("id"), str):
            self._aim(source["page"], source["frame"], message["id"], message.get("rect"))
        elif kind == "event" and isinstance(message.get("target"), str):
            self._events.append(
                _PageEvent(
                    self._now(),
                    source["page"],
                    str(message.get("event", "")),
                    message["target"],
                    detail if type(detail := message.get("detail")) is int else 0,
                    str(message.get("key", "")),
                    message.get("hidden") is True,
                )
            )
        return None

    def _aim(self, page: Page, frame: Frame, target_id: str, rect: object) -> None:
        target = _Target(page)
        self._targets[target_id] = target
        while len(self._targets) > _KEPT:
            del self._targets[next(iter(self._targets))]
        if self.pictures:
            place = _in_picture(self._session, frame, rect)
            shot = self._picture(page, place, _TARGET_PICTURE_TIMEOUT_MS)
            # The page may have left meanwhile: this picture was given up then.
            if not target.ready:
                target.shot = shot
        target.ready = True

    def _picture(
        self,
        page: Page,
        rect: tuple[int, int, int, int] | None,
        timeout_ms: float = _PICTURE_TIMEOUT_MS,
    ) -> Shot | None:
        if not self.pictures:
            return None
        try:
            if not self._session.covers(page):
                return Shot(page.screenshot(style=_NO_BAR, timeout=timeout_ms), rect)
            # A recording can follow the steps of a run: what got a secret there is covered.
            # The covers are drawn where the marks are, so only the marks are hidden.
            style = self.picture_style(page)
            return Shot(self._session.screenshot(page, timeout_ms=timeout_ms, style=style), rect)
        except Error as error:
            _LOG.info("a picture of a recorded action could not be taken: %s", error.message)
            return None

    # From the notes to the actions -----------------------------------------------------------

    def _process(self, *, final: bool) -> None:
        """Tell the actions and the navigations that are complete, oldest first. `final`:
        nothing is held back any more."""
        while self._told:
            told = self._told[0]
            event = self._event_of(told.page, told.data)
            # A page that went away before the action is told first, but not the page whose
            # address the user typed: that navigation is the action itself.
            happened = self._happened(told, event)
            _LOG.debug(
                "the action %s came at %.3f and happened at %.3f, %s a page event",
                told.data.get("name"),
                told.at,
                happened,
                "without" if event is None else "with",
            )
            self._arrive(happened, skip=told.page if told.typed else None)
            action = self._action(told, event, final=final)
            if isinstance(action, _Wait):
                return
            self._told.popleft()
            if action is None:
                continue
            self._tell(action)
            if told.typed and told.page is not None:
                # The page that arrives at the typed address is told next, also when it was
                # at that address before.
                self._at.pop(told.page, None)
                self._arrive(time.monotonic(), only=told.page)
        settled = time.monotonic() - (0.0 if final else _NAVIGATION_SETTLE_S)
        self._arrive(settled, settled=True, patient=not final)

    @staticmethod
    def _happened(told: _Told, event: _PageEvent | None) -> float:
        """When the user did an action. The page says it for the actions it saw; of the
        others, the library holds some back."""
        if event is not None:
            return event.at
        held = told.typed or (
            told.data.get("name") == "click" and told.data.get("button") == "left"
        )
        return told.at - _HELD_S if held else told.at

    def _arrive(
        self,
        moment: float,
        *,
        skip: Page | None = None,
        only: Page | None = None,
        settled: bool = False,
        patient: bool = False,
    ) -> None:
        """Tell where the pages arrived with the navigations up to `moment`. The navigations
        of one page are one arrival, at the last address: no action was between them.
        `settled`: a page that navigated after `moment` too is still on its way.
        `patient`: so is a page whose navigation waits for a click."""
        moving = {step.page for step in self._navigations if settled and step.at > moment}
        if patient:
            moving |= {step.page for step in self._navigations if self._waits(step)}
        arrived: dict[Page, str] = {}
        kept: list[_Navigation] = []
        for step in self._navigations:
            takes = step.page is not skip and (only is None or step.page is only)
            if takes and step.at <= moment and step.page not in moving:
                arrived[step.page] = step.url
            else:
                kept.append(step)
        self._navigations = kept
        for page, url in arrived.items():
            self._reached(page, url)

    def _waits(self, step: _Navigation) -> bool:
        """True when the page saw a click before this navigation and the library has not
        told it yet: the click caused the navigation and is told first. The library tells
        no action for some clicks, so the navigation does not wait for long."""
        if time.monotonic() - step.at > _CLICK_PATIENCE_S:
            return False
        return any(
            event.page is step.page and event.type in _POINTER_EVENTS and event.at <= step.at
            for event in self._events
        )

    def _reached(self, page: Page, url: str) -> None:
        """Tell that a page arrived at an address."""
        key = url_key(url)
        if self._at.get(page) == key:
            # Only the hash changed, or the page loaded the same address again.
            return
        self._at[page] = key
        shot = None if page.is_closed() else self._picture(page, None)
        self._tell(UserAction("reached", values={"url": url}, shot=shot))

    def _action(
        self, told: _Told, event: _PageEvent | None, *, final: bool
    ) -> UserAction | _Wait | None:
        data = told.data
        name = _NAMES.get(str(data.get("name")))
        if name is None:
            _LOG.debug("an action of the recorder is not recorded: %s", data.get("name"))
            return None
        if name == "close_page" and self._live_page() is None:
            # The user closed the browser: that ends the recording, it is not a step.
            self._left = True
            return None
        if name in ("goto", "new_page", "close_page"):
            url = data.get("url")
            shown = isinstance(url, str) and url not in _NO_PAGE
            return UserAction(name, values={"url": url} if shown else {})
        selector = data.get("selector")
        tree = data.get("locator")
        if not isinstance(selector, str) or not isinstance(tree, dict):
            return None
        if name == "upload_file" and not data.get("files"):
            # The user emptied the field: there is no file to give.
            return None
        target = self._targets.get(event.target) if event is not None else self._last_target()
        if target is not None and not target.ready and not final:
            return _WAIT
        # An action without an event is made with a tool of the library (an assertion, or
        # an entry of the menu of a right click): the events that the page saw until now
        # were for that tool, and no later action is one of them.
        self._consume(event, told.page)
        # A text whose field is not known is taken for a hidden one: it is never written.
        hidden = name == "fill" and (event is None or event.hidden)
        return UserAction(
            name,
            to_locator(tree, selector),
            _values(name, data, hidden),
            updates=told.updates,
            hidden=hidden,
            shot=None if target is None else target.shot,
        )

    def _event_of(self, page: Page | None, data: Mapping[str, Any]) -> _PageEvent | None:
        """The DOM event that the library made this action of: the oldest one of the page
        that fits. The events come in the order of the actions."""
        name = data.get("name")
        for event in self._events:
            if event.page is not page:
                continue
            if name == "click":
                fits = event.type == _CLICK_EVENTS.get(str(data.get("button"))) and (
                    event.type == "contextmenu" or event.detail == data.get("clickCount")
                )
            elif name in ("check", "uncheck"):
                fits = event.type == "click" or (event.type == "keydown" and event.key == " ")
            elif name in ("fill", "select", "upload_file"):
                fits = event.type == "input"
            elif name == "press":
                fits = event.type == "keydown" and event.key == data.get("key")
            else:
                fits = False
            if fits:
                return event
        return None

    def _consume(self, event: _PageEvent | None, page: Page | None) -> None:
        """Forget `event` and the older events of its page: no later action is one of them.
        Without an event, every event of `page` is forgotten."""
        kept: list[_PageEvent] = []
        found = False
        for other in self._events:
            if other is event:
                found = True
            elif found or other.page is not page:
                kept.append(other)
        self._events.clear()
        self._events.extend(kept)

    def _last_target(self) -> _Target | None:
        """The newest target: what an assertion of the toolbar is about."""
        return next(reversed(self._targets.values()), None)


def _address(typed: str) -> str:
    """The address of the first page as the address bar of a browser takes it: without a
    scheme it is a site with TLS, and this machine itself without."""
    typed = typed.strip()
    if "://" in typed or typed.startswith(("about:", "data:")):
        return typed
    local = typed.startswith(("localhost", "127.0.0.1", "[::1]"))
    return f"{'http' if local else 'https'}://{typed}"


def capture_context(session: WebSession) -> dict[str, Any]:
    """How the pictures of a session are taken, as a definition screenshot stores it
    (`screenshots-index.schema.json#/$defs/captureContext`)."""
    settings = session.settings
    system = _SYSTEMS.get(sys.platform, "linux")
    context: dict[str, Any] = {
        "viewport": {"width": settings.width, "height": settings.height},
        "device_scale_factor": settings.device_scale_factor,
        "browser_engine": settings.engine,
        # A browser without a colour scheme of the test case is light.
        "color_scheme": settings.color_scheme or "light",
        "locale": settings.locale,
        "operating_system": system,
        "font_rendering": FONT_RENDERING[system],
    }
    info = session.info()
    if info is not None:
        context["browser_version"] = info["version"]
    return context


def to_locator(tree: Mapping[str, Any], selector: str) -> dict[str, Any]:
    """A locator of the library, as its `jsonl` language writes it, as a locator of a test
    case. A locator that the rules do not know becomes a `css` locator with the selector of
    the library, which the library reads as it is."""
    try:
        return _chain(tree)
    except _UnknownLocator:
        return {"strategy": "css", "value": selector}


def _chain(tree: object) -> dict[str, Any]:
    """The steps of a locator of the library, joined as child locators."""
    locators: list[dict[str, Any]] = []
    step = tree
    while step is not None:
        if not isinstance(step, dict):
            raise _UnknownLocator
        _add_step(locators, step.get("kind"), step.get("body"), step.get("options") or {})
        step = step.get("next")
    if not locators or locators[-1]["strategy"] == "frame":
        raise _UnknownLocator
    for parent, child in pairwise(locators):
        parent["locator"] = child
    return locators[0]


def _add_step(
    locators: list[dict[str, Any]], kind: object, body: object, options: Mapping[str, Any]
) -> None:
    exact = {"exact": True} if options.get("exact") is True else {}
    if kind == "default":
        value = _text(body)
        xpath = value.startswith(("xpath=", "//", "(//", ".."))
        locator: dict[str, Any] = {"strategy": "xpath" if xpath else "css", "value": value}
        for option, name in (("hasText", "has_text"), ("hasNotText", "has_not_text")):
            if option in options:
                locator[name] = _text(options[option])
        locators.append(locator)
    elif kind == "frame-locator":
        locators.append({"strategy": "frame", "value": _text(body)})
    elif kind == "role":
        locator = {"strategy": "role", "role": _text(body)}
        for option in ("name", "description"):
            if option in options:
                locator[option] = _text(options[option])
        if "name" in locator or "description" in locator:
            locator.update(exact)
        for attribute in options.get("attrs", []):
            role_option = _ROLE_OPTIONS.get(attribute.get("name"))
            if role_option is None:
                raise _UnknownLocator
            locator[role_option] = attribute["value"]
        locators.append(locator)
    elif kind in _TEXT_KINDS:
        locators.append({"strategy": kind, "name": _text(body), **exact})
    elif kind == "test-id":
        locators.append({"strategy": "test_id", "value": _text(body)})
    elif kind == "chain":
        locators.append(_chain(_inner(body)))
    else:
        _refine(_last(locators), kind, body)


def _refine(locator: dict[str, Any], kind: object, body: object) -> None:
    """A step of the library that narrows the locator before it."""
    if kind == "frame":
        # The element is a frame, and the next step is searched inside it.
        if set(locator) == {"strategy", "value"} and locator["strategy"] == "css":
            locator["strategy"] = "frame"
        else:
            _set(locator, "frame", True)
    elif kind == "first":
        _set(locator, "nth", 0)
    elif kind == "last":
        _set(locator, "nth", -1)
    elif kind == "nth":
        try:
            _set(locator, "nth", int(str(body)))
        except ValueError:
            raise _UnknownLocator from None
    elif kind == "visible":
        _set(locator, "visible", True)
    elif kind == "filter-visible":
        _set(locator, "visible", body == "true")
    elif kind in ("has-text", "has-not-text"):
        _set(locator, str(kind).replace("-", "_"), _text(body))
    elif kind in ("has", "hasNot", "and", "or"):
        _set(locator, {"hasNot": "has_not"}.get(str(kind), str(kind)), _chain(_inner(body)))
    else:
        raise _UnknownLocator


def _last(locators: list[dict[str, Any]]) -> dict[str, Any]:
    # A step that follows a frame is a locator of its own, never a change of the frame.
    if not locators or locators[-1]["strategy"] == "frame" or "frame" in locators[-1]:
        raise _UnknownLocator
    return locators[-1]


def _set(locator: dict[str, Any], name: str, value: object) -> None:
    # The order of two filters of one kind, or of a filter after an index, is not kept by a
    # locator of a test case.
    if name in locator or ("nth" in locator and name != "frame"):
        raise _UnknownLocator
    locator[name] = value


def _text(value: object) -> str:
    # A regular expression arrives as an empty object: the recorder does not make one.
    if not isinstance(value, str) or not value:
        raise _UnknownLocator
    return value


def _inner(body: object) -> object:
    try:
        return json.loads(_text(body))
    except ValueError:
        raise _UnknownLocator from None


def _values(name: str, data: Mapping[str, Any], hidden: bool) -> dict[str, Any]:
    """What an action has beside its element, with the names of `UserAction.values`."""
    values: dict[str, Any] = {}
    modifiers = [key for bit, key in _MODIFIERS if int(data.get("modifiers") or 0) & bit]
    if name == "click":
        values["button"] = data.get("button", "left")
        values["click_count"] = int(data.get("clickCount") or 1)
        values["modifiers"] = modifiers
        position = data.get("position")
        if isinstance(position, dict):
            values["position"] = {"x": position.get("x", 0), "y": position.get("y", 0)}
    elif name == "fill":
        if not hidden:
            values["text"] = str(data.get("text", ""))
    elif name == "press":
        values["key"] = "+".join([*modifiers, str(data.get("key", ""))])
    elif name == "select":
        values["options"] = [str(option) for option in data.get("options", [])]
    elif name == "hover":
        position = data.get("position")
        if isinstance(position, dict):
            values["position"] = {"x": position.get("x", 0), "y": position.get("y", 0)}
    elif name == "upload_file":
        # The library knows the names of the files, not their folders.
        values["file"] = str(data["files"][0])
    elif name == "assert_text":
        values["text"] = str(data.get("text", ""))
        values["substring"] = data.get("substring") is True
    elif name == "assert_value":
        values["text"] = str(data.get("value", ""))
    elif name == "assert_checked":
        values["checked"] = data.get("checked") is not False
    elif name == "assert_snapshot":
        values["text"] = str(data.get("ariaSnapshot") or "")
    return values


def _in_picture(
    session: WebSession, frame: Frame, rect: object
) -> tuple[int, int, int, int] | None:
    """A rectangle of the viewport of a frame, in CSS pixels, as a rectangle of a picture of
    the page, in device pixels. None when the frame does not say where it is."""
    if not (
        isinstance(rect, list) and len(rect) == 4 and all(type(n) in (int, float) for n in rect)
    ):
        return None
    x, y, width, height = (float(number) for number in rect)
    try:
        while frame.parent_frame is not None:
            corner = frame.frame_element().evaluate(FRAME_CORNER)
            x, y = x + corner[0], y + corner[1]
            frame = frame.parent_frame
    except Error as error:
        _LOG.debug("a frame did not say where it is: %s", error.message)
        return None
    scale = session.settings.device_scale_factor
    return (round(x * scale), round(y * scale), round(width * scale), round(height * scale))


def _script() -> str:
    return resources.files("alyvix.web").joinpath("user_actions.js").read_text(encoding="utf-8")
