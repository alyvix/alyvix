# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A recording: what a user does in the browser becomes nodes of a test case, one
`record.action` event for each.

The rules are the ones of Alyvix 4. More text in the same field is one `web.fill` node. An
address that the user opens is a `web.goto`, and every page that arrives at an address is a
`web.expect_url`: the click that leads there stays before it, and a chain of redirects is one
node with the last address. A text typed into a field that hides it is never recorded: the
node reads a secret parameter instead.
"""

import json
import logging
import struct
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from alyvix import web
from alyvix.web.actions import url_key
from alyvix.web.user_actions import Shot, UserAction, UserActions, capture_context

_LOG = logging.getLogger(__name__)

# How long the thread of a recording lets the events of the browser come in before it looks
# whether the host asked to stop.
_SLICE_MS: Final = 50.0
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
# The name of the parameter that a node reads in place of a text that its field hides.
_HIDDEN_TEXT: Final = "password"
# The node type of each action that has a locator and nothing else to decide.
_TYPES: Final = {
    "check": "web.check",
    "uncheck": "web.uncheck",
    "select": "web.select",
    "press": "web.press",
    "fill": "web.fill",
    "assert_visible": "web.assert_visible",
    "assert_text": "web.assert_text",
    "assert_value": "web.assert_value",
    "assert_checked": "web.assert_checked",
    "assert_snapshot": "web.assert_snapshot",
}

type _Json = dict[str, Any]
type Emit = Callable[[str, _Json], None]


@dataclass(frozen=True)
class Recording:
    """One recording, as the host asked for it."""

    # Gets the pictures of the recorded actions; it exists and is empty.
    folder: Path
    # The page goes to this address first.
    url: str | None = None
    screenshots: bool = True
    # True: nothing is recorded until the user presses the button of the bar in the page.
    wait_for_user: bool = False
    _stop: threading.Event = field(default_factory=threading.Event)

    def request_stop(self) -> None:
        """Ask the recording to end; it ends soon after. From any thread."""
        self._stop.set()

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()


class Recorder:
    """Records in one browser session, one recording after the other. It lives on the thread
    of the session; it does not close the session."""

    def __init__(self, session: web.WebSession, emit: Emit) -> None:
        self._session = session
        self._nodes = RecordedNodes(emit)
        self._actions = UserActions(session, self._nodes.take)

    def record(self, recording: Recording) -> str:
        """Record until the host or the user ends it. Gives the reason of the end: `stopped`
        or `left`.

        Raises `WebFailure` when the browser cannot start."""
        actions = self._actions
        self._session.start()
        self._nodes.begin(recording.folder, capture_context(self._session))
        actions.pictures = recording.screenshots
        actions.start(recording.url, wait_for_user=recording.wait_for_user)
        try:
            while not recording.stop_requested and actions.wait(_SLICE_MS):
                pass
        finally:
            actions.stop()
        return "left" if actions.left and not recording.stop_requested else "stopped"


class RecordedNodes:
    """Makes the nodes of the actions of a user and tells each one as a `record.action`
    event. The ids of the nodes are unique among the recordings of one browser session
    only."""

    def __init__(self, emit: Emit) -> None:
        self._emit = emit
        # Gets the pictures of the actions.
        self._folder = Path()
        # How the pictures are taken, as the events say it.
        self._context: _Json = {}
        self._nodes = 0
        # The last node that was told.
        self._last: _Json | None = None
        # The id and the picture of the fill node that more text still changes.
        self._typing: tuple[str, _Json | None] | None = None
        # The secret parameter of each field that hides its text, by the locator of the field.
        self._secrets: dict[str, str] = {}

    def begin(self, folder: Path, context: _Json) -> None:
        """A new recording: `folder` gets its pictures and `context` says how they are
        taken. A node of the recording before is not changed any more."""
        self._folder = folder
        self._context = context
        self._last = None
        self._typing = None

    def take(self, action: UserAction) -> None:
        """Tell the node of an action, or change the last one."""
        last = self._last
        if action.name == "reached":
            url = action.values["url"]
            node_id = self._new_id()
            replaces: str | None = None
            if last is not None and last["type"] == "web.expect_url":
                if url_key(last["inputs"]["url"]["value"]) == url_key(url):
                    return
                # One more step of the same change of address: the node has the last one.
                node_id = replaces = last["id"]
            node = _node(node_id, "web.expect_url", url=url)
            self._tell(node, self._written(node_id, action.shot), replaces=replaces)
            return
        if action.name in ("goto", "new_page", "close_page"):
            node_id = self._new_id()
            node = _node(node_id, f"web.{action.name}", **action.values)
            self._tell(node, self._written(node_id, action.shot))
            self._typing = None
            return
        if action.locator is None:
            return
        # More text in the field of the last fill: the same node, also when the page changed
        # its address while the user typed.
        typing = self._typing if action.updates and action.name == "fill" else None
        node_id = self._new_id() if typing is None else typing[0]
        parameter: _Json | None = None
        inputs: _Json = {"locator": action.locator}
        if action.name == "click":
            node_type = "web.dblclick" if action.values["click_count"] >= 2 else "web.click"
            if action.values["button"] != "left":
                inputs["button"] = action.values["button"]
            if action.values["modifiers"]:
                inputs["modifiers"] = action.values["modifiers"]
            if "position" in action.values:
                inputs["position"] = action.values["position"]
        else:
            node_type = _TYPES[action.name]
            inputs.update(_inputs(action))
        node = _node(node_id, node_type, **inputs)
        if action.hidden:
            parameter = {"name": self._secret_of(action.locator), "type": "secret"}
            node["inputs"]["value"] = {"param": parameter["name"]}
        if typing is None:
            screenshot = self._written(node_id, action.shot)
            self._tell(node, screenshot, parameter=parameter)
        else:
            # The picture of a field shows it before the first key: more text keeps it.
            screenshot = typing[1]
            self._tell(node, screenshot, replaces=node_id, parameter=parameter)
        self._typing = (node_id, screenshot) if action.name == "fill" else None

    def _secret_of(self, locator: Mapping[str, Any]) -> str:
        key = json.dumps(locator, sort_keys=True)
        if key not in self._secrets:
            number = len(self._secrets) + 1
            self._secrets[key] = _HIDDEN_TEXT if number == 1 else f"{_HIDDEN_TEXT}_{number}"
        return self._secrets[key]

    def _new_id(self) -> str:
        self._nodes += 1
        return f"rec_{self._nodes}"

    def _tell(
        self,
        node: _Json,
        screenshot: _Json | None,
        *,
        replaces: str | None = None,
        parameter: _Json | None = None,
    ) -> None:
        event: _Json = {"node": node}
        if replaces is not None:
            event["replaces"] = replaces
        if parameter is not None:
            event["parameter"] = parameter
        if screenshot is not None:
            event["screenshot"] = screenshot
        # A node that takes the place of an older one does not become the last node.
        if replaces is None or (self._last is not None and self._last["id"] == replaces):
            self._last = node
        self._emit("record.action", event)

    def _written(self, node_id: str, shot: Shot | None) -> _Json | None:
        """Write the picture of a node into the folder of the recording; what the event says
        about it. None when there is no picture."""
        if shot is None:
            return None
        size = _png_size(shot.png)
        if size is None:
            return None
        path = self._folder / f"{node_id}.png"
        try:
            path.write_bytes(shot.png)
        except OSError:
            _LOG.warning("a picture of a recorded action could not be written", exc_info=True)
            return None
        screenshot: _Json = {
            "path": str(path),
            "width": size[0],
            "height": size[1],
            "context": self._context,
        }
        if shot.rect is not None:
            x, y, width, height = shot.rect
            screenshot["control_rect"] = {"x": x, "y": y, "width": width, "height": height}
        return screenshot


def _node(node_id: str, node_type: str, **inputs: object) -> _Json:
    """A node whose inputs are all literals."""
    return {
        "id": node_id,
        "type": node_type,
        "inputs": {name: {"value": value} for name, value in inputs.items()},
    }


def _inputs(action: UserAction) -> _Json:
    """The inputs of a node beside its locator, as literal values. An input that has the
    default of its node type is left out."""
    values = action.values
    match action.name:
        case "fill":
            return {} if action.hidden else {"value": values["text"]}
        case "press":
            return {"key": values["key"]}
        case "select":
            return {"values": values["options"]}
        case "assert_text":
            return {"expected": values["text"]} | (
                {} if values["substring"] else {"match": "equals"}
            )
        case "assert_value" | "assert_snapshot":
            return {"expected": values["text"]}
        case "assert_checked":
            return {} if values["checked"] else {"checked": False}
        case _:
            return {}


def _png_size(png: bytes) -> tuple[int, int] | None:
    """The width and the height of a PNG picture, from its header."""
    if len(png) < 24 or not png.startswith(_PNG_SIGNATURE):
        return None
    width, height = struct.unpack(">II", png[16:24])
    return (width, height) if width > 0 and height > 0 else None
