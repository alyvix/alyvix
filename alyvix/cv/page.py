# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A search on the current page of the run: one lossless picture after the other, until what
is looked for is there or the time ends."""

import time
from collections.abc import Callable

from alyvix._native import Screenshot
from alyvix.cv.errors import VisionNotFound
from alyvix.cv.search import screenshot
from alyvix.web import WebSession, WebTimeout, actions


def watch[T](
    session: WebSession,
    search: Callable[[Screenshot], T | None],
    what: str,
    *,
    limit_ms: float,
    pause: Callable[[], None],
) -> T:
    """Search pictures of the current page, one after the other, until `search` finds
    something (not None), for at most `limit_ms`. `pause` runs between two pictures: the wait
    of the node, which ends at once when the run is stopped. `what` names the thing in the
    message of the failure.

    Raises `VisionNotFound` when the time ends first, `VisionFailure` or `WebFailure`."""
    ends = time.monotonic() + limit_ms / 1000
    not_found = VisionNotFound(
        "vision_not_found",
        f"{what} was not on the page within {actions.seconds(limit_ms)} seconds.",
    )
    while True:
        left_ms = max((ends - time.monotonic()) * 1000, 1.0)
        try:
            image = actions.page_picture(session, timeout_ms=left_ms)
        except WebTimeout:
            # The picture takes the time that is left: the time is over.
            raise not_found from None
        found = search(screenshot(image))
        if found is not None:
            return found
        if time.monotonic() >= ends:
            raise not_found
        pause()
