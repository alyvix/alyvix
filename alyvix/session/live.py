# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a host does in a browser while no test case runs in it: it records what the user
does, and it inspects the page.

The browser library lets only one thread use a browser. That thread is busy with the browser
(it waits in a recording, or after a node of a run), so the commands of the inspector, which
come from the thread of the host, are given to it as work: `call` waits for the answer, and
the thread of the browser does the work in `turn`, between two short waits.
"""

import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, Final

from alyvix import web
from alyvix.session.record import RecordedNodes, Recording
from alyvix.web import actions
from alyvix.web.inspector import Inspected, Inspector
from alyvix.web.user_actions import UserActions, capture_context

# How long the thread of a recording lets the events of the browser come in before it looks
# for work and for a request to stop.
_SLICE_MS: Final = 50.0
# How long the page may take to give a picture: less than a command waits for the
# thread of the browser.
_PICTURE_MS: Final = 10_000.0

type _Json = dict[str, Any]
type Emit = Callable[[str, _Json], None]


class BrowserNotReady(Exception):
    """The thread of the browser did not do the work: it is busy for too long, or gone."""


class LiveBrowser:
    """The recordings and the inspector of one browser session. `call` is for any thread;
    everything else is for the thread of the session. It does not close the session."""

    def __init__(
        self, session: web.WebSession, emit: Emit, hide: Callable[[_Json], _Json] | None = None
    ) -> None:
        """`emit` gets the events `record.action` and `inspect.candidates`. `hide` takes the
        secrets out of everything that leaves this object, when the session has some."""
        self._session = session
        self._hide = hide or (lambda told: told)
        self._emit = emit
        self._nodes = RecordedNodes(self._tell)
        self._actions = UserActions(session, self._nodes.take)
        self._inspector = Inspector(session)
        self._jobs: queue.SimpleQueue[tuple[Callable[[], _Json], Future[_Json]]] = (
            queue.SimpleQueue()
        )
        # Guards `_closed` together with the queue: no work is taken after the last turn.
        self._lock = threading.Lock()
        self._closed = False

    def _tell(self, event: str, params: _Json) -> None:
        self._emit(event, self._hide(params))

    # From any thread -------------------------------------------------------------------------

    def call(self, work: Callable[[], _Json], timeout_s: float) -> _Json:
        """Do `work` on the thread of the browser and give its result, or raise what it
        raised. Raises `BrowserNotReady` when the thread does not get to it in time."""
        answer: Future[_Json] = Future()
        with self._lock:
            if self._closed:
                raise BrowserNotReady
            self._jobs.put((work, answer))
        try:
            return answer.result(timeout_s)
        except TimeoutError:
            answer.cancel()
            raise BrowserNotReady from None

    # On the thread of the browser ------------------------------------------------------------

    def turn(self) -> None:
        """Do the work that other threads gave, and tell the host an element that the user
        picked in the page."""
        while True:
            try:
                work, answer = self._jobs.get_nowait()
            except queue.Empty:
                break
            if not answer.set_running_or_notify_cancel():
                continue
            try:
                answer.set_result(work())
            # Whatever the work raises belongs to the thread that asked for it.
            except Exception as error:
                answer.set_exception(error)
        found = self._inspector.picked()
        if found is not None:
            self._tell("inspect.candidates", _inspected(found))

    def open(self) -> None:
        """The thread of the browser waits again, after `close`: it takes work from now on."""
        with self._lock:
            self._closed = False

    def close(self) -> None:
        """The browser goes away, or the run that has it goes on: end the inspector, and
        refuse the work that still waits and the work that comes later."""
        with self._lock:
            self._closed = True
        while True:
            try:
                _, answer = self._jobs.get_nowait()
            except queue.Empty:
                break
            # A caller that gave up waiting has its answer already.
            if answer.set_running_or_notify_cancel():
                answer.set_exception(BrowserNotReady())
        self._inspector.stop()

    def record(self, recording: Recording) -> str:
        """Record until the host or the user ends it. Gives the reason of the end: `stopped`
        or `left`.

        Raises `WebFailure` when the browser cannot start."""
        actions = self._actions
        self._session.start()
        # A recording takes the page: a click is a step again, until the host asks to pick.
        self._inspector.stop()
        self._nodes.begin(recording.folder, capture_context(self._session))
        actions.pictures = recording.screenshots
        actions.start(recording.url, wait_for_user=recording.wait_for_user)
        try:
            while not recording.stop_requested and actions.wait(_SLICE_MS):
                self.turn()
        finally:
            actions.stop()
        return "left" if actions.left and not recording.stop_requested else "stopped"

    # The inspector: each of these is the work of a `call` ---------------------------------------

    def inspect_start(self) -> _Json:
        """The user picks elements in the page. A recording waits meanwhile: a click picks
        an element, it is not a step."""
        self._actions.pause()
        self._inspector.start()
        return {}

    def inspect_stop(self) -> _Json:
        self._inspector.stop()
        self._actions.resume()
        return {}

    def inspect_pick(self, params: _Json) -> _Json:
        """The element at a point of a picture of the page, or of a row of the outline."""
        if "ref" in params:
            found = self._inspector.by_ref(params["ref"])
        else:
            found = self._inspector.at(params["x"], params["y"])
        return self._hide({"candidates": []} if found is None else _inspected(found))

    def inspect_test(self, locator: _Json) -> _Json:
        """Raises `WebFailure` when the browser cannot read the locator."""
        count, rects = self._inspector.test(locator)
        return {"count": count, "rects": [_rect(rect) for rect in rects]}

    def picture(self) -> _Json:
        """A picture of the page as it is now (`png`, the bytes of a PNG file) and how
        it was taken (`context`), for a definition screenshot. What got a secret is
        covered, as in every picture, and the bar and the marks of a recording are not in it.

        Raises `WebFailure` when the page gives no picture."""
        style = self._actions.picture_style(self._session.page)
        png = actions.page_picture(self._session, timeout_ms=_PICTURE_MS, style=style)
        return {"png": png, "context": capture_context(self._session)}

    def inspect_outline(self) -> _Json:
        """Raises `WebFailure` when the page does not answer."""
        rows, truncated = self._inspector.outline()
        return self._hide({"rows": rows, "truncated": truncated})


def _inspected(found: Inspected) -> _Json:
    """An inspected element as the protocol tells it."""
    told: _Json = {
        "candidates": [
            {
                "locator": candidate.locator,
                "count": candidate.count,
                "unique": candidate.unique,
                "score": candidate.score,
                "reason": candidate.reason,
            }
            for candidate in found.candidates
        ],
        "properties": found.properties,
    }
    if found.rect is not None:
        told["rect"] = _rect(found.rect)
    return told


def _rect(rect: tuple[int, int, int, int]) -> _Json:
    x, y, width, height = rect
    return {"x": x, "y": y, "width": width, "height": height}
