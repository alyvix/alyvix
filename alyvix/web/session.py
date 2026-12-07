# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser of a run: one browser, one context, the pages of the context.

The browser starts when a step first needs it. Every page gets the timing script before its
own scripts run, and `WebSession.timed` measures an action on the clock of the browser. The
browser can record a video, the network log and a diagnostic trace of the run into a folder
of the run (`WebSession.record`).
"""

import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from playwright.sync_api import (
    APIRequestContext,
    Browser,
    BrowserContext,
    BrowserType,
    Error,
    Locator,
    Page,
    Playwright,
    Request,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as LibraryTimeout

from alyvix.flow import NodeFailure
from alyvix.web import details
from alyvix.web.browsers import ENGINES, use_browsers_dir
from alyvix.web.details import Watch, WatchedRequest
from alyvix.web.errors import WebFailure, WebTimeout

_LOG = logging.getLogger(__name__)

# The wait of a step that has no timeout of its own.
DEFAULT_TIMEOUT_MS: Final = 30_000
_START: Final = "window.__alyvix_timing.start()"
_END: Final = "([origin, until, level]) => window.__alyvix_timing.end(origin, until, level)"
_QUIET: Final = "pause => window.__alyvix_timing.quiet(pause)"
# The network is idle, and the DOM is stable, after this time without a request in flight or
# without a change.
_QUIET_S: Final = 0.5
# How long level full waits for them after the action of a step, at most and together.
_SETTLE_S: Final = 5.0
# How often that wait looks again.
_SETTLE_PAUSE_MS: Final = 50.0
# shortcut: the requests that end between the ends of two steps are counted up to this
# number; raise it when pages with more requests per step are measured at level network.
_REQUESTS_KEPT: Final = 1000
# What the browser library says when the binaries are not on the machine.
_NOT_INSTALLED: Final = "Executable doesn't exist"
_NETWORK_ERROR: Final = re.compile(r"net::(ERR_[A-Z0-9_]+)")
# How many elements there are, and how many of them show their text: a password field shows
# dots in its place.
_SHOWN: Final = (
    "elements => [elements.length, elements.filter("
    "e => !(e.localName === 'input' && e.type === 'password')).length]"
)

type Log = Callable[[str, str], None]


class _Launcher(Protocol):
    """The part of `BrowserType` that starts a browser."""

    def launch(self, *, headless: bool, chromium_sandbox: bool | None = None) -> Browser: ...


@dataclass(frozen=True)
class BrowserSettings:
    """How the browser of a run is started."""

    engine: str = "chromium"
    width: int = 1280
    height: int = 720
    device_scale_factor: float = 1.0
    locale: str = "en-US"
    timezone: str | None = None
    color_scheme: Literal["light", "dark"] | None = None
    headless: bool = True

    @classmethod
    def of_testcase(cls, browser: Mapping[str, Any], *, headless: bool = True) -> "BrowserSettings":
        """From `settings.browser` of a test case that follows its schema."""
        return cls(
            engine=browser["engine"],
            width=browser["viewport"]["width"],
            height=browser["viewport"]["height"],
            device_scale_factor=float(browser["device_scale_factor"]),
            locale=browser["locale"],
            timezone=browser.get("timezone"),
            color_scheme=browser.get("color_scheme"),
            headless=headless,
        )


@dataclass(frozen=True)
class Recording:
    """What the browser records during a run, into `folder`: a folder of the run that the
    caller removes when the run is over."""

    folder: Path
    video: bool = False
    network_log: bool = False
    trace: bool = False

    @property
    def network_log_file(self) -> Path:
        return self.folder / "network.har"

    @property
    def trace_file(self) -> Path:
        return self.folder / "trace.zip"


@dataclass(frozen=True)
class Timing:
    """How long an action took."""

    # On the clock of the program, around the action.
    wall_ms: float
    # On the clock of the browser. None when the page could not say it.
    browser_ms: float | None
    # True when the action ended in a new document: the measure is then the navigation
    # timing of that document.
    navigated: bool
    # What the detail level of the step collected, as named numbers (and URLs).
    details: Mapping[str, float | str] = field(default_factory=dict)
    # The requests that ended during the step and that a watch takes.
    watched: tuple[WatchedRequest, ...] = ()
    # How long the step went on after its action to collect details (level full): this time
    # is part of no measure.
    unmeasured_ms: float = 0.0


class WebSession:
    """Use it from one thread only: the thread that runs the test case."""

    def __init__(self, settings: BrowserSettings, *, log: Log | None = None) -> None:
        """`log` gets the lines for the log of the run, as (level, message)."""
        if settings.engine not in ENGINES:
            raise ValueError(f"unknown browser: {settings.engine}")
        self._settings = settings
        self._log = log
        self._library: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._active: Page | None = None
        self._sandbox = True
        # What a device preset adds to the settings: user agent, mobile, touch.
        self._device: dict[str, Any] = {}
        self._requests: APIRequestContext | None = None
        # The version of the browser that ran, kept after it closes.
        self._version: str | None = None
        # The detail level of the step that runs now (`none`, `basic`, `web_vitals`,
        # `network`, `full`): the caller of a step sets it before the step.
        self.detail_level = "basic"
        # The time left to the step that runs now, in milliseconds (None: no limit); the
        # caller of a step sets it before the step, as the detail level.
        self.remaining_ms: Callable[[], float | None] = lambda: None
        self._watches: dict[str, Watch] = {}
        # The requests that ended since the end of the last step.
        self._finished: list[Request] = []
        # The requests that have not ended yet, and since when none has been in flight
        # (on the clock of the program; minus infinity: since always).
        self._in_flight: set[Request] = set()
        self._idle_since = -math.inf
        # The elements that received a secret or a sensitive value, by page and by locator.
        self._covered: dict[Page, dict[str, Locator]] = {}
        self._recording: Recording | None = None
        self._last_opened: Page | None = None
        # What the run did that a recording must know; kept after the browser closes.
        self._covered_once = False
        self._revealed = False
        self._video_file: Path | None = None

    @property
    def started(self) -> bool:
        return self._context is not None

    @property
    def covered(self) -> bool:
        """True when an element received a secret or a sensitive value during the run."""
        return self._covered_once

    @property
    def revealed(self) -> bool:
        """True when, while a video was recorded, an element that shows its text received a
        secret or a sensitive value."""
        return self._revealed

    @property
    def video_file(self) -> Path | None:
        """The file of the recorded video, complete once the browser is closed; None when no
        video was recorded. With more than one page it is the video of the current page at
        the end of the run, or, when no page was open any more, of the page that opened
        last."""
        return self._video_file

    def _playwright(self) -> Playwright:
        """The browser library, started when it is first needed. Raises `Error`."""
        if self._library is None:
            use_browsers_dir()
            self._library = sync_playwright().start()
        return self._library

    def emulate(
        self,
        *,
        device: str | None = None,
        locale: str | None = None,
        timezone: str | None = None,
        color_scheme: Literal["light", "dark"] | None = None,
    ) -> None:
        """Change the settings of the browser context. The browser library fixes them when
        it makes the context, so they can change only before the browser starts.

        Raises `WebFailure`.
        """
        if self._context is not None:
            raise WebFailure(
                "browser_started",
                "The device, the language, the time zone and the colour scheme can change "
                "only before the browser opens its first page.",
            )
        changes: dict[str, Any] = {}
        if device is not None:
            try:
                preset = self._playwright().devices.get(device)
            except Error as error:
                raise _start_failure(error) from None
            if preset is None:
                raise WebFailure("device_unknown", "The browser does not know this device.")
            changes.update(
                width=preset["viewport"]["width"],
                height=preset["viewport"]["height"],
                device_scale_factor=float(preset["device_scale_factor"]),
            )
            self._device = {
                key: preset[key]
                for key in ("user_agent", "is_mobile", "has_touch")
                if key in preset
            }
        if locale is not None:
            changes["locale"] = locale
        if timezone is not None:
            changes["timezone"] = timezone
        if color_scheme is not None:
            changes["color_scheme"] = color_scheme
        self._settings = replace(self._settings, **changes)

    def record(self, recording: Recording) -> None:
        """Record what `recording` asks for from the start of the browser on. The browser
        library fixes it when it makes the context, so it is chosen before the browser starts.
        """
        if self._context is not None:
            raise ValueError("the recording is chosen before the browser starts")
        self._recording = recording

    def start(self) -> BrowserContext:
        """Start the browser, when it is not running yet."""
        if self._context is not None:
            return self._context
        settings = self._settings
        recording = self._recording
        options: dict[str, Any] = {}
        if recording is not None and recording.video:
            options.update(
                record_video_dir=recording.folder / "video",
                record_video_size={"width": settings.width, "height": settings.height},
            )
        if recording is not None and recording.network_log:
            # Without the bodies of the answers: they are large, and may hold what a user sees.
            options.update(record_har_path=recording.network_log_file, record_har_content="omit")
        try:
            launcher: BrowserType = getattr(self._playwright(), settings.engine)
            self._browser = self._launch(launcher)
            context = self._browser.new_context(
                viewport={"width": settings.width, "height": settings.height},
                device_scale_factor=settings.device_scale_factor,
                locale=settings.locale,
                timezone_id=settings.timezone,
                color_scheme=settings.color_scheme,
                **self._device,
                **options,
            )
            if recording is not None and recording.trace:
                context.tracing.start(screenshots=True, snapshots=True)
            context.add_init_script(_timing_script())
            context.on("page", self._opened)
            context.on("request", self._request_started)
            context.on("requestfinished", self._request_finished)
            context.on("requestfailed", self._request_ended)
        except Error as error:
            self.close()
            raise _start_failure(error) from None
        self._context = context
        self._version = self._browser.version
        mode = "headless" if settings.headless else "with a window"
        self._tell("info", f"Browser started: {settings.engine} {self._version}, {mode}.")
        return context

    def _launch(self, launcher: _Launcher) -> Browser:
        headless = self._settings.headless
        if self._settings.engine != "chromium":
            return launcher.launch(headless=headless)
        try:
            return launcher.launch(headless=headless, chromium_sandbox=True)
        except Error as error:
            if _NOT_INSTALLED in error.message:
                raise
            # Some places do not let the sandbox start: a container with the default system
            # call filter, a root user.
            _LOG.warning("the browser did not start with its sandbox: %s", error.message)
        browser = launcher.launch(headless=headless, chromium_sandbox=False)
        self._sandbox = False
        self._tell("warning", "The browser was started without its sandbox.")
        return browser

    def info(self) -> dict[str, Any] | None:
        """The browser of the run as `run.json` stores it, also after it was closed; None
        when it never started."""
        if self._version is None:
            return None
        settings = self._settings
        return {
            "engine": settings.engine,
            "version": self._version,
            "headless": settings.headless,
            "viewport": {"width": settings.width, "height": settings.height},
            "device_scale_factor": settings.device_scale_factor,
        }

    @property
    def sandboxed(self) -> bool:
        """False when the browser had to start without its sandbox."""
        return self._sandbox

    # Pages -----------------------------------------------------------------------------------

    @property
    def page(self) -> Page:
        """The current page. The browser starts when it is not running; a page is opened
        when there is none."""
        context = self.start()
        try:
            if self._active is None or self._active.is_closed():
                live = [page for page in context.pages if not page.is_closed()]
                self._active = live[-1] if live else context.new_page()
        except Error as error:
            raise _failure(error) from None
        return self._active

    def pages(self) -> list[Page]:
        """The open pages, in the order they were opened."""
        return [page for page in self.start().pages if not page.is_closed()]

    def activate(self, page: Page) -> None:
        """Make an open page the current one."""
        self._active = page

    def new_page(self) -> Page:
        """Open a new page and make it the current one."""
        context = self.start()
        try:
            self._active = context.new_page()
        except Error as error:
            raise _failure(error) from None
        return self._active

    def close_page(self) -> None:
        """Close the current page; the last open page becomes the current one. Nothing
        happens when no page is open."""
        if self._context is None:
            return
        try:
            live = self.pages()
            if not live:
                return
            current = self._active
            page = current if current is not None and not current.is_closed() else live[-1]
            self._active = None
            page.close()
        except Error as error:
            raise _failure(error) from None

    def requests(self) -> APIRequestContext:
        """The HTTP client of the run, apart from the browser: it has cookies of its own."""
        if self._requests is None:
            try:
                self._requests = self._playwright().request.new_context()
            except Error as error:
                raise _start_failure(error) from None
        return self._requests

    def _opened(self, page: Page) -> None:
        # A new tab or window, also one that the page opened: the flow goes on there.
        self._active = page
        self._last_opened = page

    def _current(self, context: BrowserContext) -> Page | None:
        """The current page as `page` chooses it, without opening one."""
        active = self._active
        if active is not None and not active.is_closed():
            return active
        live = [page for page in context.pages if not page.is_closed()]
        return live[-1] if live else None

    def _request_started(self, request: Request) -> None:
        self._in_flight.add(request)

    def _request_finished(self, request: Request) -> None:
        if len(self._finished) < _REQUESTS_KEPT:
            self._finished.append(request)
        self._request_ended(request)

    def _request_ended(self, request: Request) -> None:
        # The time the program hears of it: during a call to the browser, a moment after.
        self._in_flight.discard(request)
        if not self._in_flight:
            self._idle_since = time.monotonic()

    def cover(self, element: Locator, key: str) -> None:
        """Cover the elements of `element` in every later picture of its page: they received
        a secret or a sensitive value. `key` names the locator (`locators.describe`), so a step
        that runs again does not add it twice."""
        self._covered.setdefault(element.page, {})[key] = element
        self._covered_once = True

    def check_revealed(self, element: Locator, *, given: bool) -> None:
        """After a step that gives a secret or a sensitive value to `element`: while a video
        is recorded, note when the element shows its text. A password field shows dots; an
        element that cannot be checked counts as one that shows its text. `given` is False
        when the step failed: then an element that is not there received nothing. After a
        step that ended well, an element that is gone may have shown the value."""
        if self._recording is None or not self._recording.video or self._revealed:
            return
        try:
            total, shown = element.evaluate_all(_SHOWN)
        except Error as error:
            _LOG.info("a covered element could not be checked: %s", _said(error, True))
            self._revealed = True
            return
        self._revealed = shown > 0 or (total == 0 and given)

    def screenshot(
        self,
        page: Page,
        *,
        full_page: bool = False,
        element: Locator | None = None,
        mask: Sequence[Locator] = (),
        timeout_ms: float,
    ) -> bytes:
        """A PNG picture of a page, of its whole length, or of one element. The elements of
        `mask`, and those that received a secret or a sensitive value on this page, are covered
        by a box. A covered locator that finds nothing any more (the page went on to another
        document) covers nothing and does not stop the picture.

        Raises the errors of the browser library."""
        covered = [*mask, *self._covered.get(page, {}).values()]
        if element is not None:
            return element.screenshot(mask=covered, timeout=timeout_ms)
        return page.screenshot(full_page=full_page, mask=covered, timeout=timeout_ms)

    def run_screenshot(self, *, timeout_ms: float) -> bytes | None:
        """A PNG picture of the viewport of the current page, for the screenshots of a run. It
        never starts the browser or opens a page: None when there is no page. None too when
        the picture could not be taken, and the log of the run says so."""
        context = self._context
        page = None if context is None else self._current(context)
        if page is None:
            return None
        try:
            return self.screenshot(page, timeout_ms=timeout_ms)
        except Error as error:
            _LOG.warning("a screenshot of the run could not be taken: %s", error.message)
            self._tell("warning", "A screenshot of the run could not be taken.")
            return None

    def watch(self, watch: Watch) -> None:
        """From now on, give the requests that `watch` takes to the step during which they
        end. A watch takes the place of an earlier one with the same name."""
        self._watches[watch.name] = watch

    # Timing ----------------------------------------------------------------------------------

    def timed[T](
        self,
        action: Callable[[Page], T],
        *,
        until: str = "",
        private: bool = False,
        settle: bool = True,
    ) -> tuple[T, Timing]:
        """Run an action on the current page and measure it.

        `until` is the event a navigation of the action waits for (`domcontentloaded`,
        `load`): when the action ends in a new document, the measure is the time of that
        document until this event. Without it, or for another event, the measure ends when
        the action is over. `private` keeps what the library says about the action out of
        the log, but its first line: the rest repeats the values the action was given.

        The timing has the details of `detail_level`, and the watched requests that ended
        since the last step ended. At level `full` the step then waits until the network is
        idle and the DOM is stable (`_settle`); `settle=False` skips that wait, for an action
        whose timing nobody reads.

        Raises `WebTimeout` or `WebFailure`.
        """
        page = self.page
        origin = _evaluate(page, _START, None)
        started = time.monotonic()
        try:
            result = action(page)
        except LibraryTimeout as error:
            _LOG.info("a step in the browser timed out: %s", _said(error, private))
            raise WebTimeout(
                "web_timeout", "The browser did not finish this step in its time."
            ) from None
        except Error as error:
            raise _failure(error, private) from None
        wall_ms = (time.monotonic() - started) * 1000
        level = self.detail_level
        # Without the answer of start() nothing says which document the action began in.
        measure = None if origin is None else _evaluate(page, _END, [origin, until, level])
        settled, waited = self._settle(page, started) if settle and level == "full" else ({}, 0.0)
        finished, self._finished = self._finished, []
        found = details.network(finished) if level in details.NETWORK_LEVELS else {}
        found |= settled
        # shortcut: a watched request is a detail of the step during which it ended, which is
        # the step that sent it only when that step waits for the answer; give it to the step
        # that sent it when the recorder can add a detail to a span that has ended.
        watched = tuple(details.watched(finished, self._watches.values()))
        if isinstance(measure, dict):
            # The answer comes from the page: only a sane number is a measure.
            duration = details.number(measure.get("duration_ms"))
            if duration is not None:
                navigated = measure.get("navigated") is True
                found = {**details.page(level, navigated, measure.get("details")), **found}
                return result, Timing(wall_ms, duration, navigated, found, watched, waited)
        return result, Timing(wall_ms, None, False, found, watched, waited)

    def _settle(self, page: Page, started: float) -> tuple[dict[str, float], float]:
        """Wait until the network is idle and the DOM is stable, each for 500 ms, at most for
        5 seconds together and never beyond the time left to the step. Gives the times, on
        the clock of the program from `started` (the start of the step), of the end of the
        last request and of the last change of the DOM before that quiet time, and how long
        the wait took. A time whose wait did not end is left out."""
        begun = time.monotonic()
        left = self.remaining_ms()
        ends = begun + (_SETTLE_S if left is None else min(_SETTLE_S, left / 1000))
        # A page that closed never ends the requests it had in flight.
        for request in [request for request in self._in_flight if _page_closed(request)]:
            self._request_ended(request)
        found: dict[str, float] = {}
        while True:
            now = time.monotonic()
            if (
                "network_idle_ms" not in found
                and not self._in_flight
                and now - self._idle_since >= _QUIET_S
            ):
                found["network_idle_ms"] = _since(started, self._idle_since)
            if len(found) == 2 or now >= ends:
                break
            # The pause is spent in the page, so the library hears of the requests meanwhile.
            pause = min(_SETTLE_PAUSE_MS, (ends - now) * 1000)
            quiet = details.number(_evaluate(page, _QUIET, pause))
            if quiet is None:
                # The page cannot answer (closed, or a new document): nothing more to wait for.
                break
            if "dom_stable_ms" not in found and quiet >= _QUIET_S * 1000:
                found["dom_stable_ms"] = _since(started, time.monotonic() - quiet / 1000)
        return found, (time.monotonic() - begun) * 1000

    # End -------------------------------------------------------------------------------------

    def close(self) -> None:
        """Close the browser. Safe to call twice, and when the browser never started."""
        steps: list[Callable[[], None]] = []
        if self._context is not None:
            self._end_recording(self._context)
            # The network log and the video are complete when the context is closed.
            steps.append(self._context.close)
        if self._requests is not None:
            steps.append(self._requests.dispose)
        if self._browser is not None:
            steps.append(self._browser.close)
        if self._library is not None:
            steps.append(self._library.stop)
        self._context, self._browser, self._library, self._active = None, None, None, None
        self._requests = None
        self._finished = []
        self._in_flight.clear()
        self._idle_since = -math.inf
        self._covered = {}
        for step in steps:
            try:
                step()
            except Error as error:
                # Already gone: there is nothing left to close.
                _LOG.info("closing the browser: %s", error.message)

    def _end_recording(self, context: BrowserContext) -> None:
        recording = self._recording
        if recording is None:
            return
        try:
            if recording.trace:
                context.tracing.stop(path=recording.trace_file)
            if recording.video:
                page = self._current(context) or self._last_opened
                video = None if page is None else page.video
                self._video_file = None if video is None else video.path()
        except Error as error:
            # The file is missing then, and the run says that it could not be read.
            _LOG.warning("the recording of the run could not be ended: %s", error.message)

    def _tell(self, level: str, message: str) -> None:
        if self._log is not None:
            self._log(level, message)


def _timing_script() -> str:
    return resources.files("alyvix.web").joinpath("timing.js").read_text(encoding="utf-8")


def _since(started: float, moment: float) -> float:
    """The milliseconds from `started` to `moment`, both on the clock of the program; zero for
    a moment before the start."""
    return round(max(moment - started, 0.0) * 1000, 3)


def _page_closed(request: Request) -> bool:
    try:
        return request.frame.page.is_closed()
    except Error:
        # A request of a service worker has no frame, and no page.
        return False


def _evaluate(page: Page, expression: str, argument: object) -> Any:
    """What the page answers; None when it cannot answer (closed, or without the script)."""
    try:
        return page.evaluate(expression, argument)
    except Error:
        return None


def _said(error: Error, private: bool) -> str:
    """What the library says, for the log of the program."""
    return error.message.partition("\n")[0] if private else error.message


def _failure(error: Error, private: bool = False) -> NodeFailure:
    """The failure of a step, with a message that says nothing of the browser library."""
    _LOG.info("a step in the browser failed: %s", _said(error, private))
    network = _NETWORK_ERROR.search(error.message)
    if network is not None:
        return WebFailure("navigation_failed", f"The page could not be opened ({network[1]}).")
    if "has been closed" in error.message:
        return WebFailure("browser_closed", "The page or the browser was closed.")
    if "strict mode violation" in error.message:
        return WebFailure("locator_not_unique", "The locator finds more than one element.")
    return WebFailure("web_error", "The browser could not do this step.")


def _start_failure(error: Error) -> NodeFailure:
    _LOG.error("the browser did not start: %s", error.message)
    if _NOT_INSTALLED in error.message:
        return WebFailure(
            "browser_not_installed",
            "The browser is not installed. Install it with: alyvix browsers install",
        )
    return WebFailure("browser_start_failed", "The browser could not be started.")
