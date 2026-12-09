# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser of a session while no test case runs in it: a recording and the inspector share
its pages, and another thread gives them work. The tests use the mouse of the browser library.
"""

import queue
import threading
from pathlib import Path
from typing import Any

import pytest

from alyvix.session.live import BrowserNotReady, LiveBrowser
from alyvix.session.record import Recording
from alyvix.web import BrowserSettings, WebSession

PAGES = {"/page": '<h1>Welcome</h1><button type="button">Save</button>'}
PATIENCE_S = 30.0
SAVE = {"strategy": "role", "role": "button", "name": "Save", "exact": True}

type Told = tuple[str, dict[str, Any]]


def test_the_inspector_takes_the_page_from_a_recording_and_gives_it_back(
    site: str, tmp_path: Path
) -> None:
    session = WebSession(BrowserSettings())
    told: queue.Queue[Told] = queue.Queue()
    seen: list[Told] = []
    live = LiveBrowser(session, lambda event, params: told.put((event, params)))
    recording = Recording(tmp_path, url=site + "/page", screenshots=False)
    problems: list[BaseException] = []

    def click() -> dict[str, Any]:
        """The user clicks the button. It runs on the thread of the browser."""
        page = session.page
        box = page.get_by_role("button", name="Save").bounding_box()
        assert box is not None
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.wait_for_timeout(300)
        page.mouse.move(x, y)
        page.mouse.click(x, y)
        return {}

    def next_of(name: str) -> dict[str, Any]:
        while True:
            seen.append(told.get(timeout=PATIENCE_S))
            if seen[-1][0] == name:
                return seen[-1][1]

    def host() -> None:
        try:
            assert next_of("record.action")["node"]["type"] == "web.goto"
            assert live.call(live.inspect_start, PATIENCE_S) == {}
            live.call(click, PATIENCE_S)
            picked = next_of("inspect.candidates")
            assert picked["candidates"][0]["locator"] == SAVE
            assert picked["properties"]["tag"] == "button"
            assert live.call(live.inspect_stop, PATIENCE_S) == {}
            live.call(click, PATIENCE_S)
            assert next_of("record.action")["node"]["inputs"]["locator"] == {
                "value": {"strategy": "role", "role": "button", "name": "Save"}
            }
        # The thread of the test raises what went wrong here.
        except BaseException as error:
            problems.append(error)
        finally:
            recording.request_stop()

    thread = threading.Thread(target=host, daemon=True)
    thread.start()
    try:
        assert live.record(recording) == "stopped"
        thread.join(PATIENCE_S)
        if problems:
            raise problems[0]
        while not told.empty():
            seen.append(told.get())
        # The click that picked the button is not a step of the recording.
        steps = [params["node"]["type"] for event, params in seen if event == "record.action"]
        assert steps == ["web.goto", "web.expect_url", "web.click"]

        # Nobody works for the callers now, and after the end nobody will.
        with pytest.raises(BrowserNotReady):
            live.call(live.inspect_outline, 0.2)
        live.close()
        with pytest.raises(BrowserNotReady):
            live.call(live.inspect_outline, PATIENCE_S)
    finally:
        live.close()
        session.close()
