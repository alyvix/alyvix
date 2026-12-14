# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A search on the current page of the run, and the time at which the page showed what the
search looks for.

The lossless pictures of the page decide: a search is found, or gone, when a lossless picture
says so, and its places and texts come from that picture. The frames of the browser screencast
only say when: a frame comes when the picture of the page changes, with the time of the
change, so the first frame that shows the change gives its time within one frame period. A
frame is a JPEG picture and can differ from a lossless one at sharp edges: when no frame shows
the change, or the browser gives no frames of the size of a picture, the time is the one of
Alyvix 4 for pictures taken one after the other, the middle between the last picture without
the change and the first with it.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache, partial
from typing import Final

from alyvix._native import Screenshot, VisionError
from alyvix.cv.errors import VisionNotFound
from alyvix.cv.search import screenshot
from alyvix.web import WebSession, WebTimeout, actions
from alyvix.web.session import Frame, Frames

# The time between two frames of a screencast: 60 frames per second in Chromium, 25 in the
# other browsers.
_FRAME_MS: Final = {"chromium": 1000 / 60}
_SLOW_FRAME_MS: Final = 1000 / 25
# A page that sends no frame is still looked at after this time: a frame may get lost.
_STILL_MS: Final = 500.0
# How long the frames are waited for at a time, between two looks at the stop of the run.
_SLICE_MS: Final = 10.0
# A frame can reach the program after a picture that was taken later: how long the frames
# older than a picture are waited for.
_LATE_MS: Final = 100.0
# The step of the clock of the program, which gives the times of the pictures.
_CLOCK_MS: Final = time.get_clock_info("time").resolution * 1000


@dataclass(frozen=True)
class Watched[T]:
    """What a watch of the page saw: what the search gave on the lossless picture, when the
    page first showed it (milliseconds since the epoch), and how exact that time is, more or
    less."""

    found: T
    at_ms: float
    accuracy_ms: float


def now_ms() -> float:
    """The time of the program, on the clock of the frames: milliseconds since the epoch."""
    return time.time() * 1000


def watch[T](
    session: WebSession,
    search: Callable[[Screenshot], T | None],
    what: str,
    *,
    limit_ms: float,
    pause: Callable[[], None],
    gone: bool = False,
    named_ms: float | None = None,
) -> Watched[T]:
    """Look at the current page until `search` finds something (not None) on a lossless
    picture, for at most `limit_ms`. `pause` runs between two looks: the wait of the node,
    which ends at once when the run is stopped. `what` names the thing in the message of the
    failure; `gone` says that the search waits for the thing to go away, for that message.
    `named_ms` is the time that message names when this watch is the last part of a longer
    wait: the time of the whole wait, the one the author of the test case set.

    Raises `VisionNotFound` when the time ends first, `VisionFailure` or `WebFailure`."""
    ends = time.monotonic() + limit_ms / 1000
    seconds = actions.seconds(limit_ms if named_ms is None else named_ms)
    late = (
        VisionNotFound("vision_not_gone", f"{what} was still on the page after {seconds} seconds.")
        if gone
        else VisionNotFound(
            "vision_not_found", f"{what} was not on the page within {seconds} seconds."
        )
    )
    # Since when the change can be on the page: the start of the watch, then the moment the
    # last picture without it began to be taken.
    since_ms = now_ms()
    first = True
    with session.frames() as frames:
        while True:
            left_ms = max((ends - time.monotonic()) * 1000, 1.0)
            asked_ms = now_ms()
            try:
                image = actions.page_picture(session, timeout_ms=left_ms)
            except WebTimeout:
                # The picture takes the time that is left: the time is over.
                raise late from None
            taken_ms = now_ms()
            screen = screenshot(image)
            found = search(screen)
            if found is not None:
                if frames is not None:
                    _wait_for_frames_until(frames, taken_ms)
                size = (screen.width, screen.height)
                at_ms, accuracy_ms = _changed_at(
                    [] if frames is None else frames.taken,
                    partial(_shows, size=size, search=search),
                    since_ms,
                    taken_ms,
                    first=first,
                    frame_ms=_FRAME_MS.get(session.settings.engine, _SLOW_FRAME_MS),
                )
                return Watched(found, at_ms, accuracy_ms + _CLOCK_MS)
            if time.monotonic() >= ends:
                raise late
            since_ms, first = asked_ms, False
            if frames is None:
                pause()
            else:
                _wait_for_a_change(frames, _drop_before(frames, asked_ms), pause, ends)


def _drop_before(frames: Frames, asked_ms: float) -> bytes | None:
    """Drop the frames older than a picture that was asked at `asked_ms`, but the newest
    of them: it shows what the page showed then. Gives that frame as its bytes, None when
    there is none."""
    older = [frame for frame in frames.taken if frame.at_ms < asked_ms]
    newer = [frame for frame in frames.taken if frame.at_ms >= asked_ms]
    frames.taken[:] = [*older[-1:], *newer]
    return older[-1].jpeg if older else None


def _wait_for_a_change(
    frames: Frames, before: bytes | None, pause: Callable[[], None], ends: float
) -> None:
    """Wait until the page shows another picture than `before`, the frame it showed when
    the last picture was asked, but not longer than a still page is left alone, or than
    the watch lasts.

    A picture makes the browser send frames by itself, with the bytes of the frame before
    them when the page did not change: those frames are no reason to look again."""
    waited_ms = 0.0
    while waited_ms < _STILL_MS and time.monotonic() < ends:
        pause()
        frames.wait(_SLICE_MS)
        waited_ms += _SLICE_MS
        if frames.taken[-1:] and frames.taken[-1].jpeg != before:
            return


def _wait_for_frames_until(frames: Frames, taken_ms: float) -> None:
    """Let in the frames that the browser sent before a picture was taken. Frames come in
    the order of their times, so a frame newer than the picture ends the wait; a still page
    sends none, and the wait ends by itself."""
    waited_ms = 0.0
    while waited_ms < _LATE_MS and not (frames.taken and frames.taken[-1].at_ms >= taken_ms):
        frames.wait(_SLICE_MS)
        waited_ms += _SLICE_MS


def _shows[T](
    frame: Frame, size: tuple[int, int], search: Callable[[Screenshot], T | None]
) -> bool:
    """True when a frame has the size of a lossless picture and the search finds on it what
    it found on the picture."""
    try:
        screen = Screenshot.from_jpeg(frame.jpeg)
    except VisionError:
        return False
    return (screen.width, screen.height) == size and search(screen) is not None


def _changed_at(
    frames: list[Frame],
    shows: Callable[[Frame], bool],
    since_ms: float,
    until_ms: float,
    *,
    first: bool,
    frame_ms: float,
) -> tuple[float, float]:
    """When the page changed, and how exact that time is, for a change that a picture taken
    by `until_ms` showed and that was not there before `since_ms`.

    `frames` are oldest first and `shows` says whether a frame shows the change. `first`
    says that no picture was taken before: what the page showed at `since_ms` then counts
    as a frame of that moment."""
    candidates = [frame for frame in frames if since_ms <= frame.at_ms <= until_ms]
    if first:
        before = [frame for frame in frames if frame.at_ms < since_ms]
        if before:
            candidates.insert(0, replace(before[-1], at_ms=since_ms))
    # shortcut: every look at a frame is a whole search, and a search that reads text is slow;
    # on a page that changes at every frame about six frames are searched. Limit the looks
    # when such a page is measured.
    seen = cache(lambda index: shows(candidates[index]))
    if not candidates or not seen(len(candidates) - 1):
        # As Alyvix 4 for pictures taken one after the other: the middle between the last
        # one without the change and the first one with it.
        return (since_ms + until_ms) / 2, (until_ms - since_ms) / 2
    # The first frame that shows the change: a change stays, once it is there.
    low, high = 0, len(candidates) - 1
    while low < high:
        middle = (low + high) // 2
        if seen(middle):
            high = middle
        else:
            low = middle + 1
    return candidates[high].at_ms, frame_ms
