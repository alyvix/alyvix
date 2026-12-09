# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The inspector of a page: for an element, every locator that finds it, with a score that
says how well each one will hold when the page changes.

The element comes from the user, who picks it in the page (the pick mode of the browser
library, with its highlight), from a point of the page, or from a row of the page outline.
The candidates are made here, from what the element says about itself (`inspector.js`) and
from its role and name in the accessibility tree. Each candidate is then tried on the page:
one that does not find the element is left out, and the others say how many elements they
match now.

The pick of the library is a call that waits for the user. Here it runs as a task of the
library, so that the thread of the browser can do other things meanwhile; that is the one
internal part of the library this module uses (`tests/test_inspector.py` watches it).
"""

import json
import logging
import re
import uuid
from asyncio import Task
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Final

from playwright.sync_api import ElementHandle, Error, Frame, Locator, Page

from alyvix.web.errors import WebFailure
from alyvix.web.locators import resolve
from alyvix.web.session import WebSession
from alyvix.web.user_actions import FRAME_CORNER

_LOG = logging.getLogger(__name__)

# The attribute that `test_id` locators read: the default of the browser library.
_TEST_ID_ATTRIBUTE: Final = "data-testid"
# Marks the element at a point for the time it is described.
_MARK: Final = "data-alyvix-inspected"
_ELEMENT_AT: Final = "([x, y]) => document.elementFromPoint(x, y)"
_INDEX_OF: Final = "(found, target) => found.indexOf(target)"
_FIND_TIMEOUT_MS: Final = 2_000
_OUTLINE_TIMEOUT_MS: Final = 10_000
# How deep frames are followed from a point of the page.
_MAX_FRAMES: Final = 16
# How many rectangles of the matches of a locator are told.
_MAX_RECTS: Final = 100
_MAX_ROWS: Final = 5_000
# A text longer than this is not a good way to find an element.
_MAX_TEXT: Final = 80
# Roles that say nothing about an element.
_NO_ROLE: Final = frozenset({"generic", "text", "none", "presentation"})
# An id with a long run of digits or of hexadecimal digits was most likely made by a program.
_GENERATED_ID: Final = re.compile(r"\d{4,}|[0-9a-f]{8,}|[0-9a-f]{4,}-[0-9a-f]{4,}", re.IGNORECASE)
# One line of an accessibility snapshot of the library: `- role "name" [attribute] ...: text`.
_LINE: Final = re.compile(
    r'^(?P<indent> *)- (?P<role>/?[A-Za-z]+)(?: (?P<name>"(?:[^"\\]|\\.)*"))?'
    r"(?P<marks>(?: \[[^\]]*\])*)(?::(?: (?P<text>.*))?)?$"
)
_MARKS: Final = re.compile(r"\[([A-Za-z-]+)(?:=([^\]]*))?\]")
_REF: Final = re.compile(r"(f\d+)?e\d+")

_ROLE_NAMED: Final = "Role and accessible name: what the user sees and what assistive tools read."
_ROLE_ALONE: Final = "Role without a name: every element of this kind can match."
_LABEL: Final = "Label of the field: what the user reads next to it."
_TEST_ID: Final = "Test id: made for tests, it stays until a developer changes it."
_PLACEHOLDER: Final = "Placeholder of the field: it goes away with a change of the hint."
_ALT: Final = "Alternative text of the picture."
_TITLE: Final = "Title of the element: few users ever see it."
_TEXT: Final = "Text of the element: it changes with the wording and the language of the page."
_ID: Final = "Id of the element."
_ID_GENERATED: Final = "Id that looks generated: likely to change with the next build of the page."
_FIELD_NAME: Final = "Name of the field in its form."
_CSS_PATH: Final = "CSS path: it breaks when the layout of the page changes."
_XPATH: Final = "XPath by position: it breaks with almost any change of the page."


@dataclass(frozen=True)
class Candidate:
    """A locator that finds the inspected element."""

    # As a locator of a test case (`common.schema.json#/$defs/locator`).
    locator: Mapping[str, Any]
    # How many elements it matches now.
    count: int
    # From 0 to 1: how well it will hold when the page changes.
    score: float
    reason: str

    @property
    def unique(self) -> bool:
        return self.count == 1


@dataclass(frozen=True)
class Inspected:
    """An element of a page, as the inspector shows it."""

    # Best first.
    candidates: Sequence[Candidate]
    # Where it is in a picture of the page, in device pixels: x, y, width, height. None when
    # it is not shown.
    rect: tuple[int, int, int, int] | None
    # What the element says about itself: `tag`, `role`, `name`, `id`, `classes`, `label`,
    # `placeholder`, `title`, `alt`, `test_id`, `text`, `attributes`, and `frames`, the
    # selectors of the frame elements that lead to it.
    properties: Mapping[str, Any] = field(default_factory=dict)


class Inspector:
    """Inspects the current page of a session. Use it on the thread of the session."""

    def __init__(self, session: WebSession) -> None:
        self._session = session
        # The pick that waits for the user, and its page.
        self._pick: tuple[Page, Task[Any]] | None = None
        # True from `start` to `stop`: after an element was picked, the next pick begins.
        self._picking = False

    @property
    def picking(self) -> bool:
        """True while the user can pick elements in the page."""
        return self._picking

    def start(self) -> None:
        """Let the user pick elements in the current page: the page highlights what is under
        the pointer, and a click picks it instead of acting on the page."""
        self._picking = True
        if self._pick is None:
            self._arm()

    def stop(self) -> None:
        """End the picking and remove every highlight."""
        self._picking = False
        pick, self._pick = self._pick, None
        if pick is None:
            return
        page, task = pick
        try:
            page.cancel_pick_locator()
            page.hide_highlight()
        except Error as error:
            _LOG.debug("a pick of the page did not end: %s", error.message)
        if task.done():
            # Its end is expected: nothing has to hear of it.
            task.exception()
        else:
            task.cancel()

    def picked(self) -> Inspected | None:
        """The element that the user picked since the last call; None when there is none.
        The next pick begins at once."""
        pick = self._pick
        if pick is None:
            return None
        page, task = pick
        try:
            # The task of the pick moves on only while the library has the thread.
            page.wait_for_timeout(1)
        except Error:
            # The page went away: there is nothing to pick any more.
            self.stop()
            return None
        if not task.done():
            return None
        self._pick = None
        if task.cancelled() or task.exception() is not None:
            # The library left the pick mode by itself: something else took the page.
            self._picking = False
            return None
        found = self.describe(page.locator(task.result()._selector))
        if self._picking:
            self._arm()
        return found

    def _arm(self) -> None:
        page = self._session.page
        self._pick = (page, page._loop.create_task(page._impl_obj.pick_locator()))

    def at(self, x: int, y: int) -> Inspected | None:
        """The element at a point of a picture of the page, in device pixels; frames are
        followed to the innermost one. None when nothing is there."""
        scale = self._session.settings.device_scale_factor
        point = [x / scale, y / scale]
        frame = self._session.page.main_frame
        try:
            for _ in range(_MAX_FRAMES):
                element = frame.evaluate_handle(_ELEMENT_AT, point).as_element()
                if element is None:
                    return None
                inner = element.content_frame()
                if inner is None:
                    break
                corner = element.evaluate(FRAME_CORNER)
                point = [point[0] - corner[0], point[1] - corner[1]]
                frame = inner
            else:
                return None
            token = uuid.uuid4().hex
            element.evaluate(f"(element, token) => element.setAttribute('{_MARK}', token)", token)
            try:
                return self.describe(frame.locator(f'[{_MARK}="{token}"]'))
            finally:
                element.evaluate(f"element => element.removeAttribute('{_MARK}')")
        except Error as error:
            _LOG.debug("the element at a point could not be inspected: %s", error.message)
            return None

    def by_ref(self, ref: str) -> Inspected | None:
        """The element of a row of the last `outline`, by the `ref` of the row."""
        if _REF.fullmatch(ref) is None:
            return None
        return self.describe(self._session.page.get_by_ref(ref))

    def describe(self, element: Locator) -> Inspected | None:
        """The candidates and the properties of the first element that a locator of the
        library finds. None when it finds nothing."""
        page = self._session.page
        try:
            handle = element.first.element_handle(timeout=_FIND_TIMEOUT_MS)
            said: dict[str, Any] = handle.evaluate(_script(), _TEST_ID_ATTRIBUTE)
            role, name, marks = _spoken(element.first.aria_snapshot(timeout=_FIND_TIMEOUT_MS))
            frames = self._frames(handle.owner_frame())
            box = handle.bounding_box()
        except Error as error:
            _LOG.debug("an element could not be inspected: %s", error.message)
            return None
        candidates: list[Candidate] = []
        for locator, score, reason in proposals(said, role, name):
            placed = _inside(frames, locator)
            count = self._matches(page, placed, handle)
            if count == 0:
                continue
            if count > 1:
                score, reason = score / 2, f"{reason} It matches {count} elements now."
            candidates.append(Candidate(placed, count, round(score, 2), reason))
        candidates.sort(key=lambda candidate: -candidate.score)
        scale = self._session.settings.device_scale_factor
        rect = None
        if box is not None:
            rect = (
                round(box["x"] * scale),
                round(box["y"] * scale),
                round(box["width"] * scale),
                round(box["height"] * scale),
            )
        return Inspected(candidates, rect, _properties(said, role, name, marks, frames))

    @staticmethod
    def _matches(page: Page, locator: Mapping[str, Any], handle: ElementHandle) -> int:
        """How many elements a candidate finds; 0 when the inspected one is not among them,
        or when the browser cannot read the candidate."""
        try:
            found = resolve(page, locator)
            count = found.count()
            if count == 0 or found.evaluate_all(_INDEX_OF, handle) < 0:
                return 0
        except (Error, WebFailure):
            return 0
        return count

    @staticmethod
    def _frames(frame: Frame | None) -> list[str]:
        """The selectors of the frame elements that lead to a frame, outermost first."""
        path: list[str] = []
        while frame is not None and frame.parent_frame is not None:
            parent = frame.parent_frame
            said: dict[str, Any] = frame.frame_element().evaluate(_script(), _TEST_ID_ATTRIBUTE)
            path.insert(0, _frame_selector(parent, said))
            frame = parent
        return path

    def test(self, locator: Mapping[str, Any]) -> tuple[int, list[tuple[int, int, int, int]]]:
        """Try a locator of a test case on the current page: how many elements it matches,
        and where the first ones are in a picture of the page. The matches are highlighted in
        the page until the next call, or `stop`.

        Raises `WebFailure` when the browser cannot read the locator."""
        page = self._session.page
        scale = self._session.settings.device_scale_factor
        rects: list[tuple[int, int, int, int]] = []
        try:
            page.hide_highlight()
            found = resolve(page, locator)
            count = found.count()
            for index in range(min(count, _MAX_RECTS)):
                box = found.nth(index).bounding_box(timeout=_FIND_TIMEOUT_MS)
                if box is not None:
                    rects.append(
                        (
                            round(box["x"] * scale),
                            round(box["y"] * scale),
                            round(box["width"] * scale),
                            round(box["height"] * scale),
                        )
                    )
            if count > 0:
                found.highlight()
        except Error as error:
            _LOG.debug("a locator could not be tried: %s", error.message)
            raise WebFailure("locator_invalid", "The browser cannot read this locator.") from None
        return count, rects

    def outline(self) -> tuple[list[dict[str, Any]], bool]:
        """The accessibility tree of the current page, one row for each element, in the order
        of the page: `depth`, `role`, and when they are there `name`, `text`, `attributes`,
        `ref` (for `by_ref`, until the next outline) and `rect` (in a picture of the page,
        device pixels; not for what is inside a frame). The second value is True when the
        page has more rows than are given.

        Raises `WebFailure` when the page does not answer."""
        try:
            snapshot = self._session.page.aria_snapshot(
                mode="ai", boxes=True, timeout=_OUTLINE_TIMEOUT_MS
            )
        except Error as error:
            _LOG.debug("the outline of a page could not be read: %s", error.message)
            raise WebFailure("page_not_ready", "The page did not give its outline.") from None
        return rows_of(snapshot, self._session.settings.device_scale_factor)


def proposals(
    said: Mapping[str, Any], role: str | None, name: str | None
) -> list[tuple[dict[str, Any], float, str]]:
    """The locators that may find an element, each with its score and the reason of it,
    before any of them is tried on the page. `said` is what `inspector.js` gives; `role` and
    `name` are the ones of the accessibility tree."""
    found: list[tuple[dict[str, Any], float, str]] = []
    if role is not None and role not in _NO_ROLE:
        if name:
            found.append(
                ({"strategy": "role", "role": role, "name": name, "exact": True}, 0.95, _ROLE_NAMED)
            )
        else:
            found.append(({"strategy": "role", "role": role}, 0.45, _ROLE_ALONE))
    for label in said["labels"][:1]:
        found.append(({"strategy": "label", "name": label, "exact": True}, 0.9, _LABEL))
    if said["test_id"]:
        found.append(({"strategy": "test_id", "value": said["test_id"]}, 0.9, _TEST_ID))
    for strategy, score, reason in (
        ("placeholder", 0.8, _PLACEHOLDER),
        ("alt", 0.8, _ALT),
        ("title", 0.7, _TITLE),
        ("text", 0.7, _TEXT),
    ):
        text = said[strategy]
        if text and len(text) <= _MAX_TEXT:
            found.append(({"strategy": strategy, "name": text, "exact": True}, score, reason))
    tag = said["tag"]
    if said["id"]:
        generated = _GENERATED_ID.search(said["id"]) is not None
        found.append(
            (
                {"strategy": "css", "value": f"{tag}[id={_quoted(said['id'])}]"},
                0.3 if generated else 0.65,
                _ID_GENERATED if generated else _ID,
            )
        )
    field_name = said["attributes"].get("name")
    if field_name:
        found.append(
            ({"strategy": "css", "value": f"{tag}[name={_quoted(field_name)}]"}, 0.6, _FIELD_NAME)
        )
    # A long chain and a place among siblings both break sooner.
    steps = said["css"].count(" > ") + 1
    path_score = 0.35 - 0.03 * max(0, steps - 3) - (0.05 if ":nth-of-type(" in said["css"] else 0)
    found.append(({"strategy": "css", "value": said["css"]}, max(0.1, path_score), _CSS_PATH))
    found.append(({"strategy": "xpath", "value": said["xpath"]}, 0.05, _XPATH))
    return found


def rows_of(snapshot: str, scale: float) -> tuple[list[dict[str, Any]], bool]:
    """The rows of an accessibility snapshot of the library (mode `ai`, with boxes), and
    whether some were left out."""
    rows: list[dict[str, Any]] = []
    # The row of each depth that the next lines belong to.
    above: dict[int, dict[str, Any]] = {}
    # The depth of the frame that the lines are inside; None outside every frame.
    frame_depth: int | None = None
    for line in snapshot.splitlines():
        match = _LINE.match(line)
        if match is None:
            continue
        depth = len(match["indent"]) // 2
        role: str = match["role"]
        text = match["text"]
        if frame_depth is not None and depth <= frame_depth:
            frame_depth = None
        if role.startswith("/"):
            # A property of the element above: `/url`, `/placeholder`.
            owner = above.get(depth - 1)
            if owner is not None and text is not None:
                owner.setdefault("attributes", {})[role[1:]] = _unquoted(text)
            continue
        if len(rows) >= _MAX_ROWS:
            return rows, True
        row: dict[str, Any] = {"depth": depth, "role": role}
        if match["name"] is not None:
            row["name"] = _unquoted(match["name"])
        if text:
            row["text"] = _unquoted(text)
        for key, value in _MARKS.findall(match["marks"]):
            if key == "ref":
                row["ref"] = value
            elif key == "box":
                if frame_depth is None:
                    rect = _rect(value, scale)
                    if rect is not None:
                        row["rect"] = rect
            elif key != "cursor":
                # The shape of the pointer says nothing about the element: every element
                # has the same one while the user picks.
                row.setdefault("attributes", {})[key] = value or True
        if role == "iframe" and frame_depth is None:
            frame_depth = depth
        above[depth] = row
        rows.append(row)
    return rows, False


def _spoken(snapshot: str) -> tuple[str | None, str | None, dict[str, str]]:
    """The role, the name and the marks (`level`, `checked`, ...) of an element, from the
    first line of its accessibility snapshot."""
    match = _LINE.match(snapshot.split("\n", 1)[0])
    if match is None or match["role"].startswith("/"):
        return None, None, {}
    name = None if match["name"] is None else _unquoted(match["name"])
    return match["role"], name, dict(_MARKS.findall(match["marks"]))


def _properties(
    said: Mapping[str, Any],
    role: str | None,
    name: str | None,
    marks: Mapping[str, str],
    frames: Sequence[str],
) -> dict[str, Any]:
    properties: dict[str, Any] = {"tag": said["tag"], "classes": said["classes"]}
    if role is not None and role not in _NO_ROLE:
        properties["role"] = role
    if name:
        properties["name"] = name
    if said["labels"]:
        properties["label"] = said["labels"][0]
    for key in ("id", "placeholder", "title", "alt", "test_id", "text"):
        if said[key]:
            properties[key] = said[key]
    attributes = {**said["attributes"], **{key: value or "true" for key, value in marks.items()}}
    if attributes:
        properties["attributes"] = attributes
    if frames:
        properties["frames"] = list(frames)
    return properties


def _frame_selector(parent: Frame, said: Mapping[str, Any]) -> str:
    """A CSS selector of a frame element in the document around it: by its name or its
    title when that finds it alone, else by its place."""
    tag = said["tag"]
    for attribute, value in (("name", said["attributes"].get("name")), ("title", said["title"])):
        if value:
            selector = f"{tag}[{attribute}={_quoted(value)}]"
            if parent.locator(selector).count() == 1:
                return selector
    css: str = said["css"]
    return css


def _inside(frames: Sequence[str], locator: dict[str, Any]) -> dict[str, Any]:
    """A locator of an element, searched inside the frames that lead to it."""
    for selector in reversed(frames):
        locator = {"strategy": "frame", "value": selector, "locator": locator}
    return locator


def _rect(text: str, scale: float) -> dict[str, int] | None:
    """A box of a snapshot (`x,y,width,height` in CSS pixels) as a rectangle of the schema,
    in device pixels."""
    try:
        x, y, width, height = (float(number) for number in text.split(","))
    except ValueError:
        return None
    return {
        "x": round(x * scale),
        "y": round(y * scale),
        "width": round(width * scale),
        "height": round(height * scale),
    }


def _quoted(text: str) -> str:
    """A text as a string of a CSS selector."""
    return json.dumps(text, ensure_ascii=False)


def _unquoted(text: str) -> str:
    """A text of a snapshot, which is in quotes when it has to be."""
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        try:
            value = json.loads(text)
        except ValueError:
            return text[1:-1]
        return value if isinstance(value, str) else text
    return text


def _script() -> str:
    return resources.files("alyvix.web").joinpath("inspector.js").read_text(encoding="utf-8")
