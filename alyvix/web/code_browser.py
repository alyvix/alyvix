# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Records the browsers that the code of a test case starts itself.

A script that starts the browser library itself, a test file for pytest, or a code node that
makes a context of its own on the browser of the run, works with contexts that the web
session of the run does not know. What the run records of its own browser is recorded of
them too, when the settings of the test case ask for it: the video of each page with the
moment of its first picture, and the diagnostic trace of each context. A recording is stored
only when no page was seen to show a private text of the run in clear.

`library_hook` calls the functions of this module from inside the library: when a context is
about to be made, when it was made, and before it closes. Everything here works with the
objects inside the library, which are the same for its synchronous and its asynchronous
interface, and asks them through the `Ask` of the hook, so that none of these calls is taken
for a call of the code.

How the start of a video is found is the same as for the browser of the run
(`WebSession`, and `alyvix/spec/archive.md`): Chromium stamps the first picture with the
moment it was taken; for Firefox and WebKit a page that is about to close takes three last
pictures, and the length of the file says when the first one was.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Final

from playwright.sync_api import Error

from alyvix.web.session import (
    DRAWN,
    END_MARK,
    END_MARK_MS,
    END_MARK_WAIT_MS,
    END_MARKS,
    FIRST_PICTURE_MS,
    REDRAW_EVERY_MS,
    SHOWN,
    OpenedPage,
    WebSession,
)

_LOG: Final = logging.getLogger(__name__)

# Runs a call of the library that is no call of the code: the object the call is made on,
# the call, and for how many seconds it may last. Raises `Error` or `TimeoutError`.
type Ask = Callable[[Any, Callable[[], Awaitable[Any]], float], Awaitable[Any]]

# How long a small question to a page or a context may take.
_ASK_S: Final = 2.0
# How long the browser may take to write the diagnostic trace of a context.
_TRACE_S: Final = 30.0
# How long a context may take to close when the code left it open.
_CLOSE_S: Final = 15.0
# The size of the pages of a context that was given none: the default of the library.
_DEFAULT_SIZE: Final = {"width": 1280, "height": 720}


@dataclass
class _Watched:
    """A page of a context of the code whose video is recorded."""

    opened: OpenedPage[Any]
    # Set when the first picture came, or when it is waited for no more.
    done: asyncio.Event = field(default_factory=asyncio.Event)
    # The wait for the first picture.
    first: asyncio.Task[None] | None = None


@dataclass
class CodeContext:
    """A context that the code made, and what the run records of it."""

    session: WebSession
    ask: Ask
    engine: str
    # Where the diagnostic trace goes; None when none is recorded.
    trace: Path | None = None
    # True when the video of the pages is recorded.
    video: bool = False
    pages: dict[Any, _Watched] = field(default_factory=dict)
    # True once the recordings of the context were ended.
    ended: bool = False

    @property
    def records(self) -> bool:
        return self.video or self.trace is not None


# The contexts of the code that are open, by the context object inside the library. An entry
# goes away when its context closes.
_CONTEXTS: Final[dict[Any, CodeContext]] = {}


def of(context: object) -> CodeContext | None:
    """What is known of a context that the code made; None for another context."""
    return _CONTEXTS.get(context)


def of_connection(connection: object) -> list[Any]:
    """The contexts of the code that are open on a connection of the library."""
    return [context for context in _CONTEXTS if context._connection is connection]


def record(options: dict[str, Any], session: WebSession) -> None:
    """Before the code makes a context: ask for what the run records and the library fixes
    when it makes a context, the network log and the video of the pages. What the code asks
    for itself is left as the code wants it; such a video is used, such a network log is
    not."""
    recording = session.recording
    if recording is None:
        return
    if recording.network_log and options.get("record_har_path") is None:
        # Without the bodies of the answers, as for the browser of the run.
        log = recording.folder / f"code-network-{uuid.uuid4().hex}.har"
        options.update(record_har_path=log, record_har_content="omit")
        session.code_network_logs.append(log)
    if not recording.video or options.get("record_video_dir") is not None:
        return
    options["record_video_dir"] = recording.folder / "video"
    if options.get("record_video_size") is None and not options.get("no_viewport"):
        viewport = options.get("viewport")
        size = viewport if isinstance(viewport, Mapping) else _DEFAULT_SIZE
        options["record_video_size"] = {"width": size["width"], "height": size["height"]}


async def created(context: Any, session: WebSession, ask: Ask) -> None:
    """After the code made a context: begin its diagnostic trace and watch its pages."""
    browser = context.browser
    engine = "" if browser is None else str(browser.browser_type.name)
    known = _CONTEXTS[context] = CodeContext(session, ask, engine)
    context.once("close", lambda _context: _CONTEXTS.pop(context, None))
    recording = session.recording
    if recording is None:
        return
    if recording.trace:
        try:
            await ask(context, lambda: _start_trace(context), _ASK_S)
            known.trace = recording.folder / f"code-trace-{uuid.uuid4().hex}.zip"
        except (Error, TimeoutError) as error:
            _LOG.info("the diagnostic trace of a context of the code did not begin: %s", error)
    if recording.video:
        known.video = True
        context.on("page", lambda page: _opened(known, page))
        for page in context.pages:
            _opened(known, page)


def _start_trace(context: Any) -> Awaitable[Any]:
    started: Awaitable[Any] = context.tracing.start(
        name=None,
        title=None,
        snapshots=True,
        aria_snapshots=None,
        screen_snapshots=None,
        screenshots=True,
        sources=None,
        live=None,
    )
    return started


def _opened(known: CodeContext, page: Any) -> None:
    watched = _Watched(OpenedPage[Any](page, datetime.now(UTC)))
    known.pages[page] = watched
    page.once("close", lambda _page: _closed(watched.opened))
    watched.first = page._loop.create_task(_first_picture(known, page, watched))


def _closed(opened: OpenedPage[Any]) -> None:
    opened.closed = opened.closed or datetime.now(UTC)


async def _first_picture(known: CodeContext, page: Any, watched: _Watched) -> None:
    """Note when the first picture of the page is taken: its video begins there. Chromium
    takes no picture of a page that stands still, so it is asked to draw the page again."""
    opened = watched.opened

    def first(frame: Mapping[str, Any]) -> None:
        if opened.watched:
            opened.watched = False
            opened.seen = datetime.now(UTC)
            opened.began = datetime.fromtimestamp(frame["timestamp"] / 1000, UTC)
            watched.done.set()

    # Before the start: the first picture can come while the start is still answered.
    opened.watched = True
    try:
        await known.ask(page, lambda: page.screencast.start(first, None, None, None, None), _ASK_S)
    except (Error, TimeoutError) as error:
        # As far as the report knows, the video then begins when its page opened.
        opened.watched = False
        watched.done.set()
        _LOG.info("the first picture of a page of the code could not be watched: %s", error)
        return
    waited = 0
    while opened.watched and waited < FIRST_PICTURE_MS and not page.is_closed():
        if known.engine == "chromium":
            await _redraw(known, page)
        try:
            await asyncio.wait_for(watched.done.wait(), REDRAW_EVERY_MS / 1000)
        except TimeoutError:
            waited += REDRAW_EVERY_MS
    opened.watched = False
    watched.done.set()
    # Only one screencast of a page can give its frames, and the code may want it.
    try:
        await known.ask(page, page.screencast.stop, _ASK_S)
    except (Error, TimeoutError) as error:
        _LOG.info("the screencast of a page of the code could not stop: %s", error)


async def _redraw(known: CodeContext, page: Any) -> None:
    """Make Chromium draw the page once more, as it does for a screenshot: the recorder of
    the video then gets a picture of the page as it is. The picture asked for is thrown
    away."""
    ask = known.ask
    try:
        protocol = await ask(page, lambda: page.context.new_cdp_session(page), _ASK_S)
        try:
            shot = {"format": "jpeg", "quality": 1}
            await ask(page, lambda: protocol.send("Page.captureScreenshot", shot, None), _ASK_S)
        finally:
            await ask(page, protocol.detach, _ASK_S)
    except (Error, TimeoutError) as error:
        _LOG.info("a page of the code could not be asked to draw itself again: %s", error)


async def ready(page: Any) -> None:
    """Before the code does something to a page: wait, for a short time and once for each
    page, until its video has its first picture. What happens on a page before that is in
    no picture of its video."""
    known = _CONTEXTS.get(page.context)
    watched = None if known is None else known.pages.get(page)
    if watched is not None and watched.first is not None and not watched.first.done():
        await asyncio.wait({watched.first})


async def unwatch(page: Any) -> None:
    """The code begins a screencast of its own on the page: the wait for the first picture
    of its video ends, because a page gives its frames to one screencast only."""
    known = _CONTEXTS.get(page.context)
    watched = None if known is None else known.pages.get(page)
    if watched is not None and watched.first is not None and not watched.first.done():
        watched.opened.watched = False
        watched.done.set()
        await asyncio.wait({watched.first})


async def own_trace(tracing: Any) -> None:
    """The code begins a diagnostic trace of its own on a context: the one of the run ends
    there and is thrown away, because a context writes one trace at a time."""
    for context, known in _CONTEXTS.items():
        if context.tracing is not tracing or known.trace is None:
            continue
        known.trace = None
        try:
            await known.ask(context, lambda: tracing.stop(None), _TRACE_S)
        except (Error, TimeoutError) as error:
            _LOG.info("the diagnostic trace of a context of the code did not end: %s", error)
        known.session.tell(
            "info",
            "The code records a diagnostic trace of its browser itself: the diagnostic trace "
            "of the run does not have that browser.",
        )
        return


async def checked(page: Any) -> None:
    """While a video or a trace is recorded, note when a document of `page` shows a private
    text of the run in clear: a field that lost its dots, or a text that repeats the value."""
    known = _CONTEXTS.get(page.context)
    if known is not None and known.records:
        await _check(known, page)


async def _check(known: CodeContext, page: Any) -> None:
    session = known.session
    texts = sorted(session.private_texts)
    if session.revealed or not texts:
        return
    try:
        for frame in page.frames:
            if await known.ask(frame, partial(frame.evaluate, SHOWN, texts), _ASK_S):
                session.reveal()
                return
    except (Error, TimeoutError):
        # A document that is going away (a navigation, a closed page) shows nothing now.
        _LOG.debug("a page of the code could not be checked for private texts")


async def closing_page(page: Any) -> None:
    """Before the code closes a page: the last look for private texts, and the pictures
    that tell when its video began."""
    known = _CONTEXTS.get(page.context)
    if known is None or not known.records or known.ended:
        return
    await _check(known, page)
    await _end_video(known, page)


async def _end_video(known: CodeContext, page: Any) -> None:
    watched = known.pages.get(page)
    if watched is None or watched.opened.marked or page.is_closed():
        return
    if watched.first is not None and not watched.first.done():
        watched.opened.watched = False
        watched.done.set()
        await asyncio.wait({watched.first})
    if known.engine != "chromium":
        await _mark_end(known, page, watched.opened)


async def _mark_end(known: CodeContext, page: Any, opened: OpenedPage[Any]) -> None:
    """Make the page, which is about to close, take three last pictures, and note when they
    come: see `OpenedPage.film_began`."""
    ask = known.ask

    def last(_frame: Mapping[str, Any]) -> None:
        if opened.marked:
            opened.marks += 1
            opened.last.append(datetime.now(UTC))

    def wait_for(expression: str) -> Awaitable[Any]:
        return ask(
            page,
            lambda: page.wait_for_function(expression, None, END_MARK_MS, None),
            _ASK_S,
        )

    try:
        # The watch goes on until the page closes: a page that moves takes more pictures.
        await ask(page, lambda: page.screencast.start(last, None, None, None, None), _ASK_S)
        # The first picture that comes is an old one, given again to who begins to watch.
        await wait_for(DRAWN)
        opened.marked = True
        for _ in range(END_MARKS):
            before = opened.marks
            await wait_for(END_MARK)
            waited = 0
            while opened.marks == before and waited < END_MARK_WAIT_MS:
                await asyncio.sleep(0.02)
                waited += 20
    except (Error, TimeoutError) as error:
        # A page that cannot answer: its video begins with the first picture seen.
        _LOG.info("the end of the video of a page of the code could not be marked: %s", error)


async def closing(context: Any) -> None:
    """Before a context of the code closes: end what the run records of it. The files of
    the videos are complete once the context is closed."""
    known = _CONTEXTS.get(context)
    if known is None or not known.records or known.ended:
        return
    known.ended = True
    session, ask = known.session, known.ask
    pages = [page for page in context.pages if not page.is_closed()]
    for page in pages:
        await _check(known, page)
    if known.trace is not None:
        trace = known.trace
        try:
            await ask(context, lambda: context.tracing.stop(trace), _TRACE_S)
            session.code_traces.append(trace)
        except (Error, TimeoutError) as error:
            _LOG.warning("the diagnostic trace of a context of the code was not written: %s", error)
    for page, watched in known.pages.items():
        video = page.video
        if video is None:
            continue
        try:
            session.code_films.append((await video.path(), watched.opened))
        except Error as error:
            # A browser on another machine: the file of its video is not here.
            _LOG.info("the video of a page of the code is not on this machine: %s", error)
    for page in pages:
        await _end_video(known, page)


async def close(context: Any) -> None:
    """Close a context that the code left open, because its browser is about to close or the
    library is about to stop: the recordings of the run are ended as for a context that the
    code closes."""
    known = _CONTEXTS.get(context)
    if known is None:
        return
    try:
        await known.ask(context, lambda: context.close(None), _CLOSE_S)
    except (Error, TimeoutError) as error:
        _LOG.info("a context that the code left open could not be closed: %s", error)
