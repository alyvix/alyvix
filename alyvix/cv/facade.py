# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vision for the code of a code node (`from alyvix import cv`).

Each function does what its vision node does. Without `image` a search watches the current
page of the run until it finds what it looks for or the time of the code node ends; it is
then a span of kind `detail` inside the code node, as an action of `alyvix.web` is, and its
measure is the time until the page showed what was found. With `image` (the PNG bytes of a
picture, as `web.screenshot` gives them) it looks once. The mouse and keyboard functions work
on the pixels of a page picture.

A failure raises `VisionFailure`, `VisionNotFound`, `WebFailure` or `WebTimeout`, with the
message the node would give.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from jsonschema import Draft202012Validator

from alyvix import spec
from alyvix._native import ImageSearch, RectangleSearch, Screenshot
from alyvix.cv.errors import VisionFailure
from alyvix.cv.page import now_ms, watch
from alyvix.cv.search import (
    MainFound,
    Text,
    center,
    object_of,
    screenshot,
    template,
    text_rule,
)
from alyvix.cv.search import find_image as find_image_in
from alyvix.cv.search import find_object as find_object_in
from alyvix.cv.search import find_rectangles as find_rectangles_in
from alyvix.cv.search import language as language_data
from alyvix.cv.search import read_text as read_text_in
from alyvix.flow import Secret
from alyvix.flow.code import running
from alyvix.ocr import DEFAULT_LANGUAGE, Reading, Rect
from alyvix.web import Timing, WebSession, actions
from alyvix.web.facade import step

type Point = tuple[float, float]


def _session() -> WebSession:
    return running().service(WebSession)


def _scaling() -> float:
    """The scale of a page picture of the run: its device scale factor; 1 outside a run."""
    try:
        return _session().settings.device_scale_factor
    except RuntimeError:
        return 1.0


def _search[T](
    name: str, image: bytes | None, search: Callable[[Screenshot, float], T | None], what: str
) -> T | None:
    """Look once at `image`, or watch the page as a step of the code node."""
    if image is not None:
        return search(screenshot(image), _scaling())

    def act(session: WebSession, limit: float) -> tuple[T, Timing]:
        began_ms = now_ms()
        scale = session.settings.device_scale_factor
        ctx = running()
        seen = watch(
            session,
            lambda screen: search(screen, scale),
            what,
            limit_ms=limit,
            pause=lambda: ctx.sleep(0),
        )
        # The measure of the step: until the page showed what was found.
        measure_ms = max(seen.at_ms - began_ms, 0.0)
        details = {"accuracy_ms": round(seen.accuracy_ms, 1)}
        return seen.found, Timing(measure_ms, measure_ms, navigated=False, details=details)

    return step(name, act)


def find_image(
    template_image: bytes,
    image: bytes | None = None,
    *,
    region: Rect | None = None,
    threshold: float = 0.7,
    colors: bool = True,
) -> list[tuple[Rect, float]]:
    """Every place where a template (PNG bytes) matches, with its score; on the page, it
    waits for the first."""
    search = ImageSearch(template(template_image), threshold, colors)
    found = _search(
        "find image",
        image,
        lambda screen, scale: (
            find_image_in(screen, search, region=region, scaling_factor=scale)[0] or None
        ),
        "The image",
    )
    return found or []


def find_rectangles(
    image: bytes | None = None,
    *,
    region: Rect | None = None,
    min_width: int,
    max_width: int,
    min_height: int,
    max_height: int,
) -> list[Rect]:
    """Every rectangle of the size range; on the page, it waits for the first."""
    search = RectangleSearch(min_width, max_width, min_height, max_height)
    found = _search(
        "find rectangles",
        image,
        lambda screen, scale: (
            find_rectangles_in(screen, search, region=region, scaling_factor=scale) or None
        ),
        "A rectangle",
    )
    return found or []


def read_text(
    image: bytes | None = None,
    *,
    region: Rect | None = None,
    mode: str = "read",
    language: str = DEFAULT_LANGUAGE,
    pattern: str | None = None,
    extract: str | None = None,
) -> Reading:
    """The text of a region, read, checked against a pattern or with a value extracted, as
    `vision.read_text` does it; on the page, it waits until the reading is found."""
    text = Text(text_rule(mode, pattern, extract), language_data(language))
    with_image = image is not None

    def search(screen: Screenshot, _: float) -> Reading | None:
        reading = read_text_in(screen, text, region=region)
        return reading if reading.found or with_image else None

    found = _search("read text", image, search, "The text")
    # Only a search of the page gives nothing, and it fails before.
    return found if found is not None else Reading((0, 0, 0, 0), "")


def find_object(
    components: Sequence[Mapping[str, Any]], image: bytes | None = None
) -> MainFound | None:
    """The main of an object with its subs, the components written as in the config of
    `vision.object`, their templates from the test case; on the page, it waits until the
    object appears. None: the object is not in `image`."""
    config = {"components": [dict(component) for component in components]}
    schema = spec.descriptors()["vision.object"]["config_schema"]
    if not Draft202012Validator(schema).is_valid(config):
        raise VisionFailure(
            "components_invalid", "The components are not written as vision.object needs them."
        )
    group = object_of(config["components"], _session().template)

    def search(screen: Screenshot, scale: float) -> MainFound | None:
        appeared = find_object_in(screen, [group], scale).appeared
        return None if appeared is None else appeared[0]

    return _search("find object", image, search, "The object")


def _target(point: Point | None, rect: Rect | None) -> Point:
    if point is not None:
        return point
    if rect is not None:
        return center(rect)
    raise VisionFailure("point_missing", "The step needs a point or a rectangle.")


def click_at(
    point: Point | None = None,
    rect: Rect | None = None,
    *,
    button: str = "left",
    count: int = 1,
    modifiers: Sequence[str] = (),
) -> None:
    """Click at a point of a page picture, or at the middle of a rectangle."""
    where = _target(point, rect)
    step(
        "click at",
        lambda session, _: (
            None,
            actions.click_at(session, where, button=button, count=count, modifiers=modifiers),
        ),
    )


def move_to(point: Point | None = None, rect: Rect | None = None) -> None:
    """Move the mouse to a point of a page picture, or to the middle of a rectangle."""
    where = _target(point, rect)
    step("move to", lambda session, _: (None, actions.move_to(session, where)))


def drag(from_point: Point, to_point: Point, *, button: str = "left") -> None:
    """Press a mouse button at a point of a page picture, move to another and release it."""
    step(
        "drag",
        lambda session, _: (None, actions.drag(session, from_point, to_point, button=button)),
    )


def type_keys(
    text: str | Secret | None = None,
    key: str | None = None,
    *,
    delay_ms: int = 0,
    sensitive: bool = False,
) -> None:
    """Type a text where the keyboard focus is, then press a key. A secret, or a text marked
    as sensitive, is never shown."""
    step(
        "type keys",
        lambda session, limit: (
            None,
            actions.type_keys(
                session, text, key, delay_ms=delay_ms, sensitive=sensitive, timeout_ms=limit
            ),
        ),
    )
