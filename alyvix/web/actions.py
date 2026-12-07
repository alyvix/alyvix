# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The actions of the browser. The web nodes and the scripts of a user call the same code."""

from typing import Final, Literal

from alyvix.web.errors import WebFailure, WebTimeout
from alyvix.web.session import Timing, WebSession

# The events a navigation can wait for, as the browser library names them.
_WAIT_UNTIL: Final[dict[str, Literal["domcontentloaded", "load", "networkidle"]]] = {
    "domcontentloaded": "domcontentloaded",
    "load": "load",
    "networkidle": "networkidle",
}


def goto(
    session: WebSession, url: str, *, wait_until: str = "domcontentloaded", timeout_ms: float
) -> Timing:
    """Open a URL in the current page and wait for an event of the new document."""
    event = _WAIT_UNTIL.get(wait_until)
    if event is None:
        raise WebFailure("wait_until_invalid", "The step waits for an event that is not known.")
    if not url:
        raise WebFailure("url_empty", "The step has no address to open.")
    try:
        _, timing = session.timed(
            lambda page: page.goto(url, wait_until=event, timeout=timeout_ms), until=event
        )
    except WebTimeout:
        raise WebTimeout(
            "web_timeout", f"The page did not finish loading within {timeout_ms / 1000:g} seconds."
        ) from None
    return timing
