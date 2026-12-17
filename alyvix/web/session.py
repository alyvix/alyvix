# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser of a run: one browser, one context, the pages of the context.

The browser starts when a step first needs it, or ahead of the flow (`WebSession.warm_up`).
Every page gets the timing script before its
own scripts run, and `WebSession.timed` measures an action on the clock of the browser. The
browser can record a video, the network log and a diagnostic trace of the run into a folder
of the run (`WebSession.record`). The files that steps write (a download, a PDF, a storage
state) are in a working folder of the session, which goes away when the browser closes.
"""

import base64
import logging
import math
import mimetypes
import re
import shutil
import struct
import tempfile
import time
import weakref
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from playwright.sync_api import (
    APIRequestContext,
    Browser,
    BrowserContext,
    BrowserType,
    ConsoleMessage,
    Error,
    FilePayload,
    HttpCredentials,
    Locator,
    Page,
    Playwright,
    Request,
    Response,
    Route,
    ScreencastFrame,
    ScreencastSize,
    WebError,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as LibraryTimeout

from alyvix.flow import MIN_MASKED_CHARACTERS, NodeFailure, Secret, masker
from alyvix.web import details
from alyvix.web.browsers import ENGINES, use_browsers_dir
from alyvix.web.details import Watch, WatchedRequest
from alyvix.web.errors import WebFailure, WebTimeout

_LOG = logging.getLogger(__name__)

# The wait of a step that has no timeout of its own.
DEFAULT_TIMEOUT_MS: Final = 30_000
_START: Final = "window.__alyvix_timing.start()"
LIBRARY_DID_NOT_START: Final = (
    "The browser could not be started: the browser library does not start on this computer. "
    "A system library that it needs is probably missing; on Linux it is often libatomic1 "
    "(Debian, Ubuntu) or libatomic (Red Hat and others). Install it, then try again."
)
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
# The folder of a browser in the path of the missing file, which that error names.
_ENGINE_FOLDER: Final = re.compile(r"[\\/](chromium|firefox|webkit)(?:_[a-z_]+)?-\d+[\\/]")
_NETWORK_ERROR: Final = re.compile(r"net::(ERR_[A-Z0-9_]+)")
# Makes an element show dots in place of its text, as a password field does.
DOTS: Final = "element => element.style.setProperty('-webkit-text-security', 'disc', 'important')"
# How many places of a document show one of `texts` in clear: a field that holds it, or a text
# of the page, that does not show dots in its place. What a document does not draw as a text
# (a script, a style) is not counted.
SHOWN: Final = """texts => {
    const dotted = element => {
        if (element.localName === 'input' && element.type === 'password') {
            return true;
        }
        const security = getComputedStyle(element).webkitTextSecurity;
        return security !== undefined && security !== 'none';
    };
    const holds = text => texts.some(secret => text.includes(secret));
    const undrawn = ['script', 'style', 'noscript', 'template', 'title', 'textarea'];
    let shown = 0;
    for (const field of document.querySelectorAll('input, textarea')) {
        if (holds(field.value) && !dotted(field)) {
            shown += 1;
        }
    }
    const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
        const parent = walker.currentNode.parentElement;
        if (parent && !undrawn.includes(parent.localName)
                && holds(walker.currentNode.data) && !dotted(parent)) {
            shown += 1;
        }
    }
    return shown;
}"""

# The line of the run log for a test case that accepts every certificate.
_UNCHECKED: Final = "The certificates of the sites are not checked: the test case says so."
# How many messages of the pages the run log takes, and how long one may be.
_PAGE_MESSAGES: Final = 200
_PAGE_MESSAGE_CHARACTERS: Final = 500
# The level in the run log of a console message, by its type; every other type is `info`.
_CONSOLE_LEVELS: Final = {"error": "warning", "warning": "warning", "debug": "debug"}
# What a file name of a step may not hold on Windows, Linux or macOS.
_NOT_IN_NAMES: Final = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
_NOT_FOUND: Final = "The file was not found among the files of the test case or of this run."

type Log = Callable[[str, str], None]
# The bytes of a file of the assets of the test case (`assets/files/<name>`), by its name;
# None when there is no such file.
type Assets = Callable[[str], bytes | None]
# The entry of a definition screenshot in `assets/screenshots/index.json`, by its id; None
# when the test case has no such screenshot.
type Definitions = Callable[[str], Mapping[str, Any] | None]
# The quality of the frames of the screencast, from 0 to 100. A frame is only compared with
# what a lossless picture already showed.
_FRAME_QUALITY: Final = 90


@dataclass(frozen=True)
class Frame:
    """A frame of the screencast of a page: the picture of the page changed at `at_ms`
    (milliseconds since the epoch, on the clock of the browser) and became `jpeg`."""

    at_ms: float
    jpeg: bytes


class Frames:
    """The frames of the screencast of a page, while a vision step watches it. A frame is
    not masked as a picture is: it stays in memory and is never stored or shown.

    The browser library gives a frame only while it waits: `wait` lets it."""

    def __init__(self, page: Page) -> None:
        self._page = page
        # Oldest first. The owner of the watch drops the ones it needs no more.
        self.taken: list[Frame] = []

    def take(self, frame: ScreencastFrame) -> None:
        self.taken.append(Frame(frame["timestamp"], frame["data"]))

    def wait(self, milliseconds: float) -> None:
        """Let the frames of the next `milliseconds` come in."""
        try:
            self._page.wait_for_timeout(milliseconds)
        except Error as error:
            # A page that closed gives no frame; the next picture of the watch says so.
            _LOG.info("the frames of a page could not be waited for: %s", error.message)


# How long a run waits for the first picture of the video of a page that just opened, and how
# often it asks Chromium to draw the page again meanwhile.
FIRST_PICTURE_MS: Final = 1500
REDRAW_EVERY_MS: Final = 300

# How a video ends. The recorder of the browser library gives the last picture once more, one
# second after it was taken, when the page closes within that second. The program that writes
# the file then keeps that picture for as long as the middle one of the last three pauses
# between pictures, counted in pictures of the video (25 a second).
_TAIL: Final = timedelta(seconds=1)
# A page that takes longer than this to close, from its last picture, can have a longer end:
# the recorder counts the second from when it wrote the picture to when it stops.
_TAIL_LIMIT: Final = timedelta(seconds=0.8)
_PICTURE_S: Final = 0.04
# The pictures taken to mark the end of a video, and how long each may take to come.
END_MARKS: Final = 3
END_MARK_WAIT_MS: Final = 400
# The start that the first picture gave is kept when the end of the video says the same within
# this much, and when it says something too far to be true.
_SAME_START: Final = timedelta(seconds=0.1)
_OTHER_VIDEO: Final = timedelta(seconds=10)
# How long a page may take to draw the picture that marks the end of its video.
END_MARK_MS: Final = 500
# Waits for the pictures that the page has already drawn.
DRAWN: Final = """() => new Promise(done => {
  setTimeout(() => done(true), 100);
  requestAnimationFrame(() => requestAnimationFrame(() => done(true)));
})"""
# Draws something new that cannot be seen, so that the browser takes a picture: one point, at one
# or two hundredths of black. The run is over, nothing of the test case looks at the page any more.
END_MARK: Final = """() => {
  let mark = document.getElementById("alyvix-end-of-video");
  if (mark === null) {
    mark = document.createElement("div");
    mark.id = "alyvix-end-of-video";
    mark.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;" +
      "pointer-events:none;z-index:2147483647";
    document.documentElement.append(mark);
  }
  mark.style.background = mark.dataset.dark === "1" ? "rgba(0,0,0,0.01)" : "rgba(0,0,0,0.02)";
  mark.dataset.dark = mark.dataset.dark === "1" ? "0" : "1";
  return new Promise(done => {
    setTimeout(() => done(true), 100);
    requestAnimationFrame(() => requestAnimationFrame(() => done(true)));
  });
}"""


def _video_length(video: Path) -> timedelta | None:
    """The length written in the head of a WebM file; None when it is not there."""
    try:
        with video.open("rb") as file:
            head = file.read(4096)
    except OSError:
        return None
    # The Duration element: its id, the size of a 64 bit number, the number.
    # shortcut: read as milliseconds, the scale the recorder always writes; read the
    # TimecodeScale element too if a recorder ever writes another one.
    at = head.find(b"\x44\x89\x88")
    if at < 0 or at + 11 > len(head):
        return None
    (milliseconds,) = struct.unpack(">d", head[at + 3 : at + 11])
    if not 0 < milliseconds < 86_400_000:
        return None
    return timedelta(milliseconds=milliseconds)


def _video_made(video: Path) -> datetime | None:
    """When the recorder of the browser library was made, which it writes in the head of the
    file; None when it is not there."""
    try:
        with video.open("rb") as file:
            head = file.read(4096)
    except OSError:
        return None
    # The DateUTC element: its id, the size of a 64 bit number, nanoseconds since 2001.
    at = head.find(b"\x44\x61\x88")
    if at < 0 or at + 11 > len(head):
        return None
    (nanoseconds,) = struct.unpack(">q", head[at + 3 : at + 11])
    try:
        return datetime(2001, 1, 1, tzinfo=UTC) + timedelta(microseconds=nanoseconds / 1000)
    except OverflowError:
        return None


@dataclass
class OpenedPage[P]:
    """A page of a context and when its video began. `page` is the object that the owner of
    the record works with: of the synchronous interface for the browser of the run, the one
    inside the library for a browser of the code."""

    page: P
    # When the page opened, until its first picture says when it was taken: a video begins
    # with the first picture of its page, some tenths of a second after the page opened.
    began: datetime
    # True while the first picture of the page is waited for.
    watched: bool = False
    # True once a run gave the page the time to take its first picture.
    awaited: bool = False
    # When the first picture of the page arrived, on the clock of this program.
    seen: datetime | None = None
    # True once the pictures that come are new ones, taken while the page is about to close.
    marked: bool = False
    # How many of those pictures came, when the last three came, and when the page was
    # closed.
    marks: int = 0
    last: deque[datetime] = field(default_factory=lambda: deque(maxlen=END_MARKS))
    closed: datetime | None = None

    def film_began(self, video: Path) -> datetime:
        """When the video of the page began. For a page whose end was marked (`_mark_end`)
        the end of the video says it: the file ends a known time after the last picture, so its
        length says when the first one was. A video never begins after its first picture
        was seen, whatever its end and the clock of the browser say, and never before its
        recorder was made: the recorder puts a picture with an older time at its own start."""
        from_end = self._began_from_end(video)
        began = from_end if self.seen is None else min(from_end, self.seen)
        made = _video_made(video)
        if made is not None:
            began = max(began, made)
        if _LOG.isEnabledFor(logging.DEBUG):
            _LOG.debug(
                "the video %s is taken to begin at %s: its page opened at %s, its first picture "
                "was seen at %s, its recorder was made at %s and its end says %s; the page "
                "closed at %s, its last pictures came at %s and the file is %s long",
                video.name,
                began.time(),
                self.began.time(),
                self.seen and self.seen.time(),
                made and made.time(),
                from_end.time(),
                self.closed and self.closed.time(),
                [moment.time().isoformat() for moment in self.last],
                _video_length(video),
            )
        return began

    def _began_from_end(self, video: Path) -> datetime:
        if self.closed is None or len(self.last) < END_MARKS:
            return self.began
        first, second, third = self.last
        if self.closed - third > _TAIL_LIMIT:
            return self.began
        length = _video_length(video)
        if length is None:
            return self.began
        pauses = sorted([_TAIL, third - second, second - first])
        kept = max(round(pauses[1].total_seconds() / _PICTURE_S), 1) * _PICTURE_S
        began = third + _TAIL + timedelta(seconds=kept) - length
        return began if _SAME_START < abs(began - self.began) < _OTHER_VIDEO else self.began


@dataclass(frozen=True)
class Seen:
    """Something that happened in the pages and that a wait can look for."""

    # On the clock of the program.
    at: float
    kind: Literal["request", "response", "console", "error"]
    # The URL of a request or an answer, or the text of a message.
    text: str
    method: str = ""
    status: int = 0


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
    # True: a certificate that is expired, or that no known authority signed, is accepted.
    ignore_certificate_errors: bool = False
    # None: the user agent of the browser, or of the device.
    user_agent: str | None = None
    # The user name and the password for the sites that ask for HTTP authentication, and the
    # only origin that gets them (None: every site).
    http_credentials: tuple[str, Secret] | None = None
    http_origin: str | None = None
    # True: the console messages and the errors of the pages are lines of the run log.
    log_page_messages: bool = False

    @classmethod
    def of_testcase(
        cls,
        browser: Mapping[str, Any],
        *,
        headless: bool = True,
        secrets: Mapping[str, str] | None = None,
    ) -> "BrowserSettings":
        """From `settings.browser` of a test case that follows its schema. `secrets` are the
        values of the secret parameters, by name: the password of the HTTP authentication is
        one of them."""
        credentials = browser.get("http_credentials")
        password = (
            None if credentials is None else (secrets or {}).get(credentials["password_parameter"])
        )
        return cls(
            engine=browser["engine"],
            width=browser["viewport"]["width"],
            height=browser["viewport"]["height"],
            device_scale_factor=float(browser["device_scale_factor"]),
            locale=browser["locale"],
            timezone=browser.get("timezone"),
            color_scheme=browser.get("color_scheme"),
            headless=headless,
            ignore_certificate_errors=browser.get("ignore_certificate_errors", False),
            user_agent=browser.get("user_agent"),
            # A run without the value of the parameter does not start.
            http_credentials=None
            if credentials is None or password is None
            else (credentials["username"], Secret(password)),
            http_origin=None if credentials is None else credentials.get("origin"),
            log_page_messages=browser.get("log_page_messages", False),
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

    def __init__(
        self,
        settings: BrowserSettings,
        *,
        log: Log | None = None,
        private: Iterable[str] = (),
        assets: Assets | None = None,
        templates: Assets | None = None,
        definitions: Definitions | None = None,
    ) -> None:
        """`log` gets the lines for the log of the run, as (level, message). `private` are
        the texts of the secrets of the run: no picture, video or trace may show them.
        `assets` gives the files of the test case that steps may send to a page, `templates`
        the pictures that the vision steps look for (`assets/templates/<name>`),
        `definitions` the definition screenshots that the vision objects were drawn on."""
        if settings.engine not in ENGINES:
            raise ValueError(f"unknown browser: {settings.engine}")
        self._settings = settings
        self._log = log
        self._assets = assets
        self._templates = templates
        self._definitions = definitions
        self._library: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._active: Page | None = None
        self._unchecked_told = False
        # True from `warm_up` until a step takes a page: nothing happened in the context yet.
        self._warm = False
        self._sandbox = True
        # The picture that code with a browser of its own took when a call of it
        # failed: the next screenshot of the run. Set by `library_hook`.
        self.code_picture: bytes | None = None
        # The picture of the last page of a browser of the code, taken before it closed:
        # the screenshot of a node that ended well. Taken only when `picture_at_end` asks.
        self.code_end_picture: bytes | None = None
        self.picture_at_end = False
        # True while this session makes the context of the run: `library_hook` leaves it alone.
        self.starting = False
        # What `code_browser` recorded of the browsers that the code started itself: the
        # video of each page, and the diagnostic trace and the network log of each context.
        # A network log is written when its context closes.
        self.code_films: list[tuple[Path, OpenedPage[Any]]] = []
        self.code_traces: list[Path] = []
        self.code_network_logs: list[Path] = []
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
        # The same for the elements that code gave a private text through the library
        # itself: their selectors, by the page object inside the library. Filled by
        # `library_hook`, also for the pages of a browser that the code started.
        self.raw_covered: weakref.WeakKeyDictionary[object, set[str]] = weakref.WeakKeyDictionary()
        self._recording: Recording | None = None
        # Every page of the context, in the order they opened: each has a video of its own.
        self._opened_pages: list[OpenedPage[Page]] = []
        # The texts that nothing may show: the secrets, and the sensitive values the fields got.
        self._private = {text for text in private if text}
        if settings.http_credentials is not None:
            self._private.update(_private_of_credentials(*settings.http_credentials))
        # What a recording must know; kept after the browser closes.
        self._revealed = False
        self._filmed: tuple[tuple[Path, OpenedPage[Page]], ...] = ()
        # Requests, answers and messages of the pages, and when the step that runs now and the
        # step before it started (on the clock of the program).
        self._seen: deque[Seen] = deque(maxlen=_REQUESTS_KEPT)
        self._step_started = -math.inf
        self._previous_step_started = -math.inf
        self._page_messages = 0
        # The working folder of the files that steps write, made when one is first needed,
        # and how many files it has.
        self._folder: Path | None = None
        self._files = 0
        # The routes of the network, by the URL pattern that the test case gave.
        self._routes: dict[str, tuple[Callable[[str], bool], Callable[[Route], None]]] = {}

    @property
    def started(self) -> bool:
        return self._context is not None

    @property
    def settings(self) -> BrowserSettings:
        return self._settings

    @property
    def private_texts(self) -> frozenset[str]:
        """The texts that nothing may show: the secrets of the run, and the sensitive values
        that its fields got. Kept after the browser closes."""
        return frozenset(self._private)

    @property
    def revealed(self) -> bool:
        """True when, while a video or a trace was recorded, a page was seen to show one of
        the private texts in clear: the recording is then not safe to store."""
        return self._revealed

    @property
    def videos(self) -> tuple[tuple[Path, datetime], ...]:
        """The file of each recorded video and when it began, one for each page in the order
        the videos began: the pages of the browser of the run, and those of the browsers that
        the code started itself. The files are complete once the browsers are closed; empty
        when no video was recorded."""
        films = (*self._filmed, *self.code_films)
        return tuple(
            sorted(
                ((video, opened.film_began(video)) for video, opened in films),
                key=lambda film: film[1],
            )
        )

    @property
    def recording(self) -> Recording | None:
        """What the run records, or None."""
        return self._recording

    @property
    def films(self) -> bool:
        """True when the browser records pictures of the pages: a video, or a trace."""
        recording = self._recording
        return recording is not None and (recording.video or recording.trace)

    def _playwright(self) -> Playwright:
        """The browser library, started when it is first needed. Raises `Error`, and
        `WebFailure` when the program of the library itself does not start."""
        if self._library is None:
            use_browsers_dir()
            try:
                self._library = sync_playwright().start()
            except Error:
                raise
            except Exception as error:
                # The library raises a plain Exception when its own program ends at once, as
                # on a system without a library that the program needs.
                _LOG.error("the browser library did not start: %s", error)
                raise WebFailure("browser_start_failed", LIBRARY_DID_NOT_START) from None
        return self._library

    def emulate(
        self,
        *,
        device: str | None = None,
        locale: str | None = None,
        timezone: str | None = None,
        color_scheme: Literal["light", "dark"] | None = None,
        user_agent: str | None = None,
        http_credentials: tuple[str, Secret] | None = None,
    ) -> None:
        """Change the settings of the browser context. The browser library fixes them when
        it makes the context, so they can change only before the first step in the browser.
        A context that was only warmed up is made again with the new settings.

        Raises `WebFailure`.
        """
        if self._context is not None and not self._warm:
            raise WebFailure(
                "browser_started",
                "The device, the language, the time zone, the colour scheme, the user agent "
                "and the HTTP credentials can change only before the first step in the browser.",
            )
        changes: dict[str, Any] = {}
        if user_agent is not None:
            changes["user_agent"] = user_agent
        if http_credentials is not None:
            changes["http_credentials"] = http_credentials
            self._private.update(_private_of_credentials(*http_credentials))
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
        if self._context is not None:
            context, self._context, self._active = self._context, None, None
            self._opened_pages = []
            try:
                context.close()
            except Error as error:
                _LOG.info("closing the context that was warmed up: %s", error.message)
            self.warm_up()

    def record(self, recording: Recording) -> None:
        """Record what `recording` asks for from the start of the browser on. The browser
        library fixes it when it makes the context, so it is chosen before the browser starts.
        """
        if self._context is not None:
            raise ValueError("the recording is chosen before the browser starts")
        self._recording = recording

    def warm_up(self) -> None:
        """Start the browser and open its first page ahead of the flow, so that no step pays
        for the start. Until a step takes a page, `emulate` can still change the settings.

        Raises `WebFailure`.
        """
        context = self.start()
        try:
            if not context.pages:
                context.new_page()
        except Error as error:
            raise _failure(error) from None
        self._warm = True

    def start(self) -> BrowserContext:
        """Start the browser, when it is not running yet."""
        if self._context is not None:
            return self._context
        settings = self._settings
        launched = self._browser is None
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
        options = {**self._device, **options}
        if settings.user_agent is not None:
            options["user_agent"] = settings.user_agent
        if settings.http_credentials is not None:
            username, password = settings.http_credentials
            credentials: HttpCredentials = {"username": username, "password": password.reveal()}
            if settings.http_origin is not None:
                credentials["origin"] = settings.http_origin
            options["http_credentials"] = credentials
        try:
            if self._browser is None:
                launcher: BrowserType = getattr(self._playwright(), settings.engine)
                self._browser = self._launch(launcher)
            self.starting = True
            try:
                context = self._browser.new_context(
                    viewport={"width": settings.width, "height": settings.height},
                    device_scale_factor=settings.device_scale_factor,
                    locale=settings.locale,
                    timezone_id=settings.timezone,
                    color_scheme=settings.color_scheme,
                    ignore_https_errors=settings.ignore_certificate_errors,
                    **options,
                )
            finally:
                self.starting = False
            if recording is not None and recording.trace:
                context.tracing.start(screenshots=True, snapshots=True)
            context.add_init_script(_timing_script())
            context.on("page", self._opened)
            context.on("request", self._request_started)
            context.on("requestfinished", self._request_finished)
            context.on("requestfailed", self._request_ended)
            context.on("response", self._answered)
            context.on("console", self._console)
            context.on("weberror", self._web_error)
        except Error as error:
            self.close()
            raise _start_failure(error) from None
        self._context = context
        if launched:
            self._version = self._browser.version
            mode = "headless" if settings.headless else "with a window"
            self.tell("info", f"Browser started: {settings.engine} {self._version}, {mode}.")
            self._tell_unchecked()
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
        self.tell("warning", "The browser was started without its sandbox.")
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
        self._warm = False
        try:
            if self._active is None or self._active.is_closed():
                live = [page for page in context.pages if not page.is_closed()]
                self._active = live[-1] if live else context.new_page()
        except Error as error:
            raise _failure(error) from None
        return self._active

    def pages(self) -> list[Page]:
        """The open pages, in the order they were opened."""
        self._warm = False
        return [page for page in self.start().pages if not page.is_closed()]

    def activate(self, page: Page) -> None:
        """Make an open page the current one."""
        self._active = page

    def new_page(self) -> Page:
        """Open a new page and make it the current one."""
        context = self.start()
        self._warm = False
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
            closing = [opened for opened in self._opened_pages if opened.page is page]
            self._mark_end(closing)
            page.close()
            for opened in closing:
                opened.closed = datetime.now(UTC)
        except Error as error:
            raise _failure(error) from None

    def requests(self) -> APIRequestContext:
        """The HTTP client of the run, apart from the browser: it has cookies of its own."""
        if self._requests is None:
            unchecked = self._settings.ignore_certificate_errors
            try:
                self._requests = self._playwright().request.new_context(
                    ignore_https_errors=unchecked
                )
            except Error as error:
                raise _start_failure(error) from None
            self._tell_unchecked()
        return self._requests

    def _opened(self, page: Page) -> None:
        # A new tab or window, also one that the page opened: the flow goes on there.
        self._active = page
        opened = OpenedPage[Page](page, datetime.now(UTC))
        self._opened_pages.append(opened)
        recording = self._recording
        if recording is not None and recording.video:
            self._watch_first_picture(opened)

    def _watch_first_picture(self, opened: OpenedPage[Page]) -> None:
        """Note when the first picture of the page is taken: its video begins there."""

        def first(frame: ScreencastFrame) -> None:
            if opened.watched:
                opened.seen = datetime.now(UTC)
                opened.began = datetime.fromtimestamp(frame["timestamp"] / 1000, UTC)
                self._end_watch(opened)

        # Before the start: the first picture can come while the start is still answered.
        opened.watched = True
        try:
            opened.page.screencast.start(on_frame=first)
        except Error as error:
            # As far as the report knows, the video then begins when its page opened.
            opened.watched = False
            _LOG.info("the first picture of a page could not be watched: %s", error.message)

    def await_first_pictures(self) -> None:
        """Wait, for a short time, until the video of every open page has its first picture.
        What happens on a page before that is in no picture of its video. Chromium takes no
        picture of a page that stands still until something on it changes, so it is asked to
        draw the page again, which changes nothing in the page. Nothing is waited for when no
        video is recorded. A page is waited for once: one that takes no picture, as a page
        behind another can, does not hold the run again."""
        for opened in self._opened_pages:
            if opened.awaited:
                continue
            opened.awaited = True
            waited = 0
            while opened.watched and waited < FIRST_PICTURE_MS and not opened.page.is_closed():
                if waited % REDRAW_EVERY_MS == 0 and self._settings.engine == "chromium":
                    self._redraw(opened.page)
                try:
                    # The pictures arrive while the page is waited for.
                    opened.page.wait_for_timeout(20)
                except Error as error:
                    _LOG.info("the first picture of a page was not waited for: %s", error.message)
                    break
                waited += 20

    @staticmethod
    def _redraw(page: Page) -> None:
        """Make Chromium draw the page once more, as it does for a screenshot: the recorder of
        the video then gets a picture of the page as it is. The picture asked for here is
        thrown away. A page that cannot draw itself now is asked again later."""
        try:
            protocol = page.context.new_cdp_session(page)
            try:
                protocol.send("Page.captureScreenshot", {"format": "jpeg", "quality": 1})
            finally:
                protocol.detach()
        except Error as error:
            _LOG.info("a page could not be asked to draw itself again: %s", error.message)

    def _end_watch(self, opened: OpenedPage[Page]) -> None:
        """Stop waiting for the first picture of the page: only one screencast of a page can
        give its frames, and a vision step needs it."""
        if not opened.watched:
            return
        opened.watched = False
        try:
            opened.page.screencast.stop()
        except Error as error:
            _LOG.info("the screencast of a page could not stop: %s", error.message)

    def _mark_end(self, pages: Sequence[OpenedPage[Page]]) -> None:
        """Make each of the pages, which are about to close, take three last pictures, and
        note when they come: see `film_began`.

        Not with Chromium, which stamps each picture with the moment it was taken: the time of
        the first picture is then the start of the video, on every system. Firefox takes
        pictures of a page before they can be watched, and WebKit stamps them some tenths of a
        second late on macOS, so for them the start is worked out from the end."""
        recording = self._recording
        if recording is None or not recording.video or self._settings.engine == "chromium":
            return
        for opened in pages:
            if not opened.page.is_closed():
                self._mark_end_of(opened)

    def _mark_end_of(self, opened: OpenedPage[Page]) -> None:
        self._end_watch(opened)

        def last(frame: ScreencastFrame) -> None:
            if opened.marked:
                opened.marks += 1
                opened.last.append(datetime.now(UTC))

        page = opened.page
        try:
            # The watch goes on until the page closes: a page that moves takes more pictures.
            page.screencast.start(on_frame=last)
            # The first picture that comes is an old one, given again to who begins to watch.
            page.wait_for_function(DRAWN, timeout=END_MARK_MS)
            opened.marked = True
            for _ in range(END_MARKS):
                before = opened.marks
                page.wait_for_function(END_MARK, timeout=END_MARK_MS)
                waited = 0
                while opened.marks == before and waited < END_MARK_WAIT_MS:
                    page.wait_for_timeout(20)
                    waited += 20
        except Error as error:
            # A page that cannot answer: its video begins with the first picture seen.
            _LOG.info("the end of the video of a page could not be marked: %s", error.message)

    def _current(self, context: BrowserContext) -> Page | None:
        """The current page as `page` chooses it, without opening one."""
        active = self._active
        if active is not None and not active.is_closed():
            return active
        live = [page for page in context.pages if not page.is_closed()]
        return live[-1] if live else None

    def _request_started(self, request: Request) -> None:
        self._in_flight.add(request)
        self._seen.append(Seen(time.monotonic(), "request", request.url, request.method))

    def _answered(self, response: Response) -> None:
        self._seen.append(
            Seen(
                time.monotonic(), "response", response.url, response.request.method, response.status
            )
        )

    def _console(self, message: ConsoleMessage) -> None:
        self._page_message("console", _CONSOLE_LEVELS.get(message.type, "info"), message.text)

    def _web_error(self, error: WebError) -> None:
        self._page_message("error", "warning", error.error.message)

    def _page_message(self, kind: Literal["console", "error"], level: str, text: str) -> None:
        """Keep a message of a page for the waits, and write it in the run log when the test
        case asks for it, up to a number of lines and a length. A page may write what a step
        gave it (a secret, a cookie, a sensitive value): the private texts are masked."""
        text = masker(self._private)(text)
        self._seen.append(Seen(time.monotonic(), kind, text))
        if not self._settings.log_page_messages:
            return
        self._page_messages += 1
        if self._page_messages > _PAGE_MESSAGES:
            if self._page_messages == _PAGE_MESSAGES + 1:
                self.tell("info", "The next messages of the pages are not in the log of the run.")
            return
        if len(text) > _PAGE_MESSAGE_CHARACTERS:
            text = text[:_PAGE_MESSAGE_CHARACTERS] + "..."
        what = "A message" if kind == "console" else "An error"
        self.tell(level, f"{what} of the page: {text}")

    def seen(self, kind: Literal["request", "response", "console", "error"]) -> list[Seen]:
        """What of this kind happened in the pages since the step before the one that runs now
        started: a step that waits for it finds also what the step before it caused."""
        since = self._previous_step_started
        return [item for item in self._seen if item.kind == kind and item.at >= since]

    def _request_finished(self, request: Request) -> None:
        if len(self._finished) < _REQUESTS_KEPT:
            self._finished.append(request)
        self._request_ended(request)

    def _request_ended(self, request: Request) -> None:
        # The time the program hears of it: during a call to the browser, a moment after.
        self._in_flight.discard(request)
        if not self._in_flight:
            self._idle_since = time.monotonic()

    def cover(self, element: Locator, key: str, sensitive_text: str = "") -> None:
        """Cover the elements of `element` in every later picture of its page: they get a
        secret or a sensitive value. `key` names the locator (`locators.describe`), so a step
        that runs again does not add it twice. `sensitive_text` is the value when it is not
        a secret of the run: from now on it is a private text too."""
        self._covered.setdefault(element.page, {})[key] = element
        if sensitive_text:
            self._private.add(sensitive_text)

    def covers(self, page: Page) -> bool:
        """True when a picture of `page` has something to cover."""
        return bool(
            self._covered.get(page)
            or self.raw_covered.get(page._impl_obj)
            or any(len(text) >= MIN_MASKED_CHARACTERS for text in self._private)
        )

    def reveal(self) -> None:
        """A private text went to a page in a way that cannot be hidden there: a video or a
        trace that is being recorded is not safe to store."""
        if self.films:
            self._revealed = True

    def keep_private(self, text: str) -> None:
        """A secret that a step gives to the browser, but not to a field: from now on it is a
        private text, masked in the trace and the network log, and a page that shows it in
        clear drops the video."""
        if text:
            self._private.add(text)

    # Files -----------------------------------------------------------------------------------

    def new_file(self, name: str) -> Path:
        """Where a step writes a file: `name` in a folder of its own inside the working folder
        of the session. The folder goes away when the browser closes."""
        if self._folder is None:
            self._folder = Path(tempfile.mkdtemp(prefix="alyvix-files-"))
        self._files += 1
        folder = self._folder / str(self._files)
        folder.mkdir()
        cleaned = _NOT_IN_NAMES.sub("_", name).strip(" .")
        return folder / (cleaned or "file")

    def input_file(self, file: str) -> FilePayload:
        """A file that a step gives to the page: a file of the assets of the test case, by its
        name, or a file of the working folder of the session, by its path: one that a step of
        this run wrote, or the copy of the file of a file parameter. Nothing else
        of the machine: no other absolute path, no `..`, no link that leaves the folder.

        Raises `WebFailure`."""
        path = Path(file)
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if not path.is_absolute():
            return {"name": file, "mimeType": kind, "buffer": self.asset(file)}
        folder = self._folder
        # `resolve` follows the links, so a link that leaves the folder is refused.
        if folder is None or not path.resolve().is_relative_to(folder.resolve()):
            raise _not_allowed()
        try:
            data = path.read_bytes()
        except OSError:
            raise WebFailure("file_not_found", _NOT_FOUND) from None
        return {"name": path.name, "mimeType": kind, "buffer": data}

    def asset(self, name: str) -> bytes:
        """The bytes of a file of the assets of the test case, by its name.

        Raises `WebFailure`."""
        if name != Path(name).name or name in ("", ".", ".."):
            raise _not_allowed()
        data = None if self._assets is None else self._assets(name)
        if data is None:
            raise WebFailure("file_not_found", _NOT_FOUND)
        return data

    def template(self, name: str) -> bytes:
        """The PNG bytes of a template of the test case, by its file name: only the templates
        of the test case, nothing else of the machine.

        Raises `WebFailure`."""
        data = None
        if name == Path(name).name and name not in ("", ".", "..") and self._templates is not None:
            data = self._templates(name)
        if data is None:
            raise WebFailure(
                "template_not_found",
                f"The template '{name}' is not among the templates of the test case.",
            )
        return data

    def definition(self, screenshot_id: str) -> Mapping[str, Any] | None:
        """The definition screenshot of a node as `assets/screenshots/index.json` has it:
        its size and how it was captured. None when the test case has none with this id."""
        return None if self._definitions is None else self._definitions(screenshot_id)

    # Frames ----------------------------------------------------------------------------------

    @contextmanager
    def frames(self) -> Iterator[Frames | None]:
        """The frames of the screencast of the current page, from now until the block ends:
        they say when the picture of the page changed. None when the browser gives no
        screencast. A video or a trace that is being recorded goes on."""
        page = self.page
        for opened in self._opened_pages:
            if opened.page is page:
                self._end_watch(opened)
        frames = Frames(page)
        scale = self._settings.device_scale_factor
        viewport = page.viewport_size or {
            "width": self._settings.width,
            "height": self._settings.height,
        }
        # The size of a lossless picture. The browser may give smaller frames.
        size: ScreencastSize = {
            "width": round(viewport["width"] * scale),
            "height": round(viewport["height"] * scale),
        }
        try:
            page.screencast.start(on_frame=frames.take, size=size, quality=_FRAME_QUALITY)
        except Error as error:
            _LOG.info("the screencast of a page could not start: %s", error.message)
            yield None
            return
        try:
            yield frames
        finally:
            try:
                page.screencast.stop()
            except Error as error:
                _LOG.info("the screencast of a page could not stop: %s", error.message)

    # Routes ----------------------------------------------------------------------------------

    def route(
        self, pattern: str, matches: Callable[[str], bool], handler: Callable[[Route], None]
    ) -> None:
        """From now on `handler` answers the requests of every page whose URL `matches` takes.
        A route takes the place of an earlier one with the same `pattern`.

        Raises the errors of the browser library."""
        context = self.start()
        self.unroute(pattern)
        context.route(matches, handler)
        self._routes[pattern] = (matches, handler)

    def unroute(self, pattern: str | None = None) -> None:
        """Remove the route of `pattern`; without one, every route, also those of a network
        log. Raises the errors of the browser library."""
        context = self.start()
        if pattern is None:
            self._routes = {}
            context.unroute_all(behavior="ignoreErrors")
            return
        route = self._routes.pop(pattern, None)
        if route is not None:
            context.unroute(*route)

    def hide_text(self, element: Locator, timeout_ms: float) -> None:
        """Before an element gets a secret or a sensitive value: make it show dots in place
        of its text, as a password field does, so that no frame of a video or of a trace has
        the value. It waits for the element. A run that records neither does not touch the
        page.

        Raises the errors of the browser library."""
        if self.films:
            element.evaluate(DOTS, timeout=timeout_ms)

    def _check_hidden(self, page: Page) -> None:
        """While a video or a trace is recorded, note when a document of `page` shows a
        private text in clear: a field that lost its dots, or a text that repeats the value.
        """
        if not self.films or self._revealed or not self._private:
            return
        texts = sorted(self._private)
        try:
            self._revealed = any(frame.evaluate(SHOWN, texts) for frame in page.frames)
        except Error as error:
            # A document that is going away (a navigation, a closed page) shows nothing now.
            _LOG.debug("a page could not be checked for private texts: %s", _said(error, True))

    def screenshot(
        self,
        page: Page,
        *,
        full_page: bool = False,
        element: Locator | None = None,
        mask: Sequence[Locator] = (),
        timeout_ms: float,
        style: str | None = None,
    ) -> bytes:
        """A PNG picture of a page, of its whole length, or of one element. The elements of
        `mask`, and those that received a secret or a sensitive value on this page, are covered
        by a box, and so is a text of the page that holds a private text. A covered locator
        that finds nothing any more (the page went on to another document) covers nothing and
        does not stop the picture. `style` is a style sheet that the page has only for the
        picture.

        Raises the errors of the browser library."""
        covered = [*mask, *self._covered.get(page, {}).values()]
        covered.extend(
            page.locator(selector) for selector in sorted(self.raw_covered.get(page._impl_obj, ()))
        )
        # shortcut: a private text shorter than the texts that are masked is not covered here:
        # so short a text is in too many places of a page; cover the fields that got it.
        covered.extend(
            frame.get_by_text(text)
            for text in sorted(self._private)
            if len(text) >= MIN_MASKED_CHARACTERS
            for frame in page.frames
        )
        if element is not None:
            return element.screenshot(mask=covered, timeout=timeout_ms, style=style)
        return page.screenshot(full_page=full_page, mask=covered, timeout=timeout_ms, style=style)

    def run_screenshot(self, *, timeout_ms: float) -> bytes | None:
        """A PNG picture of the viewport of the current page, for the screenshots of a run;
        after code with a browser of its own, the picture of its failure, or the one of its
        last page before it closed. It never starts the browser or opens a page: None when
        there is no page. None too when the picture could not be taken, and the log of the
        run says so."""
        kept = self.code_picture or self.code_end_picture
        self.code_picture = self.code_end_picture = None
        if kept is not None:
            return kept
        context = self._context
        page = None if context is None else self._current(context)
        if page is None:
            return None
        try:
            return self.screenshot(page, timeout_ms=timeout_ms)
        except Error as error:
            _LOG.warning("a screenshot of the run could not be taken: %s", error.message)
            self.tell("warning", "A screenshot of the run could not be taken.")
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
        self._previous_step_started, self._step_started = self._step_started, time.monotonic()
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
        self._check_hidden(page)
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
        if self._browser is not None:
            # The contexts that code made on this browser and left open: each is closed by
            # itself, so that what the run records of it is complete (`code_browser`).
            steps.extend(
                context.close for context in self._browser.contexts if context is not self._context
            )
        if self._requests is not None:
            steps.append(self._requests.dispose)
        if self._browser is not None:
            steps.append(self._browser.close)
        if self._library is not None:
            steps.append(self._library.stop)
        self._context, self._browser, self._library, self._active = None, None, None, None
        self._requests = None
        self._warm = False
        self._finished = []
        self._in_flight.clear()
        self._idle_since = -math.inf
        self._covered = {}
        self._opened_pages = []
        self._routes = {}
        self._seen.clear()
        filmed = [opened for _, opened in self._filmed]
        for step in steps:
            try:
                step()
            except Error as error:
                # Already gone: there is nothing left to close.
                _LOG.info("closing the browser: %s", error.message)
            # The first step closes the pages that were still open.
            for opened in filmed:
                opened.closed = opened.closed or datetime.now(UTC)
        if self._folder is not None:
            # The files of the steps: the browser that could still write there is closed.
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None

    def _end_recording(self, context: BrowserContext) -> None:
        recording = self._recording
        if recording is None:
            return
        try:
            for page in context.pages:
                # The last look: a step that failed did not check its page.
                self._check_hidden(page)
            if recording.trace:
                context.tracing.stop(path=recording.trace_file)
            if recording.video:
                videos = [(opened.page.video, opened) for opened in self._opened_pages]
                self._filmed = tuple((Path(video.path()), of) for video, of in videos if video)
                self._mark_end(self._opened_pages)
        except Error as error:
            # The file is missing then, and the run says that it could not be read.
            _LOG.warning("the recording of the run could not be ended: %s", error.message)

    def _tell_unchecked(self) -> None:
        """Say once in the log of the run that the certificates are not checked."""
        if self._settings.ignore_certificate_errors and not self._unchecked_told:
            self._unchecked_told = True
            self.tell("warning", _UNCHECKED)

    def tell(self, level: str, message: str) -> None:
        """Write a line of the program into the log of the run."""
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


def _private_of_credentials(username: str, password: Secret) -> tuple[str, str]:
    """The texts that HTTP credentials add to the private ones: the password, and the form in
    which the browser sends both in the `Authorization` header of a request, which a
    diagnostic trace records."""
    sent = base64.b64encode(f"{username}:{password.reveal()}".encode()).decode("ascii")
    return password.reveal(), sent


def _not_allowed() -> NodeFailure:
    return WebFailure(
        "file_not_allowed",
        "The file must be a file of the assets of the test case, by its name, the file of a "
        "file parameter, or a file that a step of this run wrote.",
    )


def missing_browser(error: BaseException) -> WebFailure | None:
    """The failure for a browser that is not installed, with the command that installs it;
    None when `error` says something else."""
    if not isinstance(error, Error) or _NOT_INSTALLED not in error.message:
        return None
    named = _ENGINE_FOLDER.search(error.message)
    engine = "" if named is None else f" {named[1]}"
    return WebFailure(
        "browser_not_installed",
        f"The browser{engine} is not installed. Install it with: alyvix browsers install{engine}",
    )


def _start_failure(error: Error) -> NodeFailure:
    _LOG.error("the browser did not start: %s", error.message)
    return missing_browser(error) or WebFailure(
        "browser_start_failed", "The browser could not be started."
    )
