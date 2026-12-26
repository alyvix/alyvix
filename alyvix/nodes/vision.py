# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vision nodes. Each one is a search of `alyvix.cv` or an action of `alyvix.web.actions` on
the pixels of a page picture.

A search with an `image` input looks at that picture once and goes on with what it found. A
search without one watches the current page until it finds what it looks for; when the time
of the node ends first, the node fails with `vision_not_found`. The measure of a search on
the page is the time from the start of the node until the page showed what was found, and
the attribute `accuracy_ms` says how exact it is (`alyvix.cv.page`).

Rectangles are `{"x", "y", "width", "height"}` and points `{"x", "y"}`, in the pixels of the
picture: a page picture has `device_scale_factor` pixels for each CSS pixel, and the mouse
actions turn them into CSS pixels.
"""

import sys
from collections.abc import Callable, Mapping
from typing import Any, Final, cast

from alyvix._native import ImageSearch, RectangleSearch, Screenshot
from alyvix.cv import search as cv
from alyvix.cv.errors import VisionFailure
from alyvix.cv.page import now_ms, watch
from alyvix.flow import NodeContext, NodeFailure, Secret
from alyvix.nodes.registry import Registry
from alyvix.nodes.web import _measured, _session, _timeout_ms
from alyvix.ocr import Reading, Rect
from alyvix.web import WebSession, actions

NODES = Registry()

_DETECTIONS: Final = ("appear", "disappear", "appear_disappear")
_NOWHERE: Final[Rect] = (0, 0, 0, 0)
# The operating systems as a capture context names them.
_SYSTEMS: Final = {"win32": "windows", "linux": "linux", "darwin": "macos"}


def _image(ctx: NodeContext) -> bytes | None:
    """The picture of the optional input `image`; None: the current page."""
    image = ctx.input("image", None)
    if image is not None and not isinstance(image, bytes):
        raise NodeFailure("type_mismatch", "The input 'image' has a value of the wrong type.")
    return image


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _rect(ctx: NodeContext, pin: str) -> Rect | None:
    """The rectangle of an optional input, in whole pixels; None when nothing gives it."""
    value = ctx.input(pin, None)
    if value is None:
        return None
    names = ("x", "y", "width", "height")
    if not isinstance(value, dict) or not all(_number(value.get(name)) for name in names):
        raise NodeFailure("rect_invalid", f"The input '{pin}' needs a number x, y, width, height.")
    x, y, width, height = (round(value[name]) for name in names)
    if width < 0 or height < 0:
        raise NodeFailure(
            "rect_invalid", f"The rectangle of the input '{pin}' has a negative size."
        )
    return x, y, width, height


def _point(ctx: NodeContext, pin: str) -> tuple[float, float] | None:
    """The point of an optional input; None when nothing gives it."""
    value = ctx.input(pin, None)
    if value is None:
        return None
    if not isinstance(value, dict) or not all(_number(value.get(name)) for name in ("x", "y")):
        raise NodeFailure("point_invalid", f"The input '{pin}' needs a number x and a number y.")
    return float(value["x"]), float(value["y"])


def _target(ctx: NodeContext) -> tuple[float, float]:
    """The input `point`, else the middle of the input `rect`."""
    point = _point(ctx, "point")
    if point is not None:
        return point
    rect = _rect(ctx, "rect")
    if rect is None:
        raise NodeFailure("point_missing", "The step needs a point or a rectangle.")
    return cv.center(rect)


def _rect_value(rect: Rect) -> dict[str, int]:
    x, y, width, height = rect
    return {"x": x, "y": y, "width": width, "height": height}


def _point_value(rect: Rect, point: Mapping[str, Any] | None = None) -> dict[str, int]:
    """The interaction point of a component found at `rect`: its own point from the top left
    corner, else the middle."""
    if point is None:
        x, y = cv.center(rect)
    else:
        x, y = rect[0] + point["dx"], rect[1] + point["dy"]
    return {"x": x, "y": y}


def _timed(ctx: NodeContext, measure_ms: float, accuracy_ms: float) -> None:
    """Report the measure of a search on the page, and how exact it is."""
    # A frame can be a moment older than the start of the node.
    ctx.timed(max(measure_ms, 0.0))
    ctx.attribute("accuracy_ms", round(accuracy_ms, 1))


class _Scores:
    """The best scores of the look that counts for a step: the last look, until one finds.
    After that the search runs only on the frames of the screencast, to learn when the page
    changed: a frame is a JPEG picture and its scores do not count."""

    def __init__(self) -> None:
        self.values: dict[str, float] = {}
        self._found = False

    def seen(self, values: dict[str, float], *, found: bool) -> None:
        if not self._found:
            self.values, self._found = values, found


def _scored(ctx: NodeContext, scores: Mapping[str, float]) -> None:
    """Report the best scores of the look that counts for the step, from 0 to 1."""
    for name, score in scores.items():
        ctx.attribute(name, round(min(max(score, 0.0), 1.0), 4))


def _found(ctx: NodeContext, found: bool, output: str = "found") -> None:
    """Give the output that says whether the search found something, and say it in the report
    too: a search of a given picture ends well also with nothing found."""
    ctx.set_output(output, found)
    ctx.attribute("found", found)


def _look[T](
    ctx: NodeContext,
    began_ms: float,
    search: Callable[[Screenshot, float], T | None],
    what: str,
) -> T | None:
    """Search the input `image` once (None: not there), or watch the page until found; the
    measure is then the time from `began_ms`, the start of the node, until the page showed
    what was found."""
    session = _session(ctx)
    scale = session.settings.device_scale_factor
    image = _image(ctx)
    if image is not None:
        return search(cv.screenshot(image), scale)
    seen = watch(
        session,
        lambda screen: search(screen, scale),
        what,
        limit_ms=_timeout_ms(ctx),
        pause=lambda: ctx.sleep(0),
    )
    _timed(ctx, seen.at_ms - began_ms, seen.accuracy_ms)
    return seen.found


def _same_size(drawing: Mapping[str, Any] | None, screen: Screenshot) -> None:
    """A picture of another size than the one an object was drawn on cannot show the
    object where it was drawn: that is a failure of its own, not "not found"."""
    if drawing is None:
        return
    width, height = drawing["width"], drawing["height"]
    if (screen.width, screen.height) != (width, height):
        raise VisionFailure(
            "screenshot_geometry_mismatch",
            f"The picture is {screen.width} by {screen.height} pixels, but the object was "
            f"drawn on a picture of {width} by {height} pixels. Give the page the viewport "
            "and the scale factor of the drawing.",
        )


def _same_context(drawing: Mapping[str, Any] | None, session: WebSession) -> None:
    """Compare the page of the run with the capture context of the drawing: another scale
    factor is a failure, because every pixel differs; another browser engine, operating
    system, colour scheme or locale may change how the page looks, and the log says so."""
    if drawing is None:
        return
    settings = session.settings
    context = drawing["context"]
    drawn_scale = context["device_scale_factor"]
    if drawn_scale != settings.device_scale_factor:
        raise VisionFailure(
            "screenshot_geometry_mismatch",
            f"The page has the scale factor {settings.device_scale_factor:g}, but the object "
            f"was drawn at the scale factor {drawn_scale:g}.",
        )
    here = {
        "browser_engine": settings.engine,
        "operating_system": _SYSTEMS.get(sys.platform, sys.platform),
        # A browser without a colour scheme of the test case is light.
        "color_scheme": settings.color_scheme or "light",
        "locale": settings.locale,
    }
    different = [
        f"{name.replace('_', ' ')} {context[name]}, here {value}"
        for name, value in here.items()
        if context[name] != value
    ]
    if different:
        session.tell(
            "warning",
            f"The object was drawn on a page with {'; '.join(different)}: the page of this "
            "run may look different.",
        )


# Searches ------------------------------------------------------------------------------------


@NODES.node("vision.object")
def find_object(ctx: NodeContext) -> str:
    began_ms = now_ms()
    detection = ctx.typed("detection", str)
    if detection not in _DETECTIONS:
        raise VisionFailure(
            "detection_invalid", "The detection must be appear, disappear or appear_disappear."
        )
    on_page = _image(ctx) is None
    if detection != "appear" and not on_page:
        raise VisionFailure(
            "detection_needs_page",
            f"The detection '{detection}' watches the page: it cannot look at a given picture.",
        )
    session = _session(ctx)
    # The config follows the schema of the descriptor: the run was validated.
    components = cast("list[dict[str, Any]]", ctx.config["components"])
    group = cv.object_of(components, session.template)
    name = ctx.screenshot_id
    drawing = None if name is None else session.definition(name)
    if on_page:
        _same_context(drawing, session)

    scores = _Scores()

    def look(screen: Screenshot, scale: float, *, scored: bool) -> cv.MainFound | None:
        _same_size(drawing, screen)
        found = cv.find_object(screen, [group], scale)
        if scored:
            pairs = zip(components, found.scores[0], strict=True)
            scores.seen(
                {f"score_{part['id']}": score for part, score in pairs if score is not None},
                found=found.appeared is not None,
            )
        return None if found.appeared is None else found.appeared[0]

    def appeared(screen: Screenshot, scale: float) -> cv.MainFound | None:
        return look(screen, scale, scored=True)

    def still_there(screen: Screenshot, scale: float) -> bool:
        return look(screen, scale, scored=False) is not None

    try:
        if detection == "appear":
            main = _look(ctx, began_ms, appeared, "The object")
        else:
            main = _appear_and_disappear(
                ctx, began_ms, appeared, still_there, from_start=detection != "disappear"
            )
    finally:
        _scored(ctx, scores.values)
    _found(ctx, main is not None)
    subs = components[1:]
    places = [_NOWHERE] * len(subs) if main is None else [place or _NOWHERE for place in main.subs]
    readings = [None] * len(subs) if main is None else list(main.readings)
    place = _NOWHERE if main is None else main.place
    ctx.set_output("main_area", _rect_value(place))
    ctx.set_output("main_point", _point_value(place, components[0].get("point")))
    areas = [_rect_value(sub_place) for sub_place in places]
    points = [
        _point_value(sub_place, sub.get("point"))
        for sub_place, sub in zip(places, subs, strict=True)
    ]
    # One entry for each sub, so that a position is the same sub in the three lists: a sub
    # that is not a text has an empty one.
    scraped = ["" if reading is None else reading.scraped_text for reading in readings]
    # Not found: the lists are empty, the outputs of each sub have nothing in them.
    ctx.set_output("sub_areas", areas if main is not None else [])
    ctx.set_output("sub_points", points if main is not None else [])
    ctx.set_output("sub_scraped", scraped if main is not None else [])
    for sub, area, point, reading, text in zip(subs, areas, points, readings, scraped, strict=True):
        ctx.set_output(f"{sub['id']}_area", area)
        ctx.set_output(f"{sub['id']}_point", point)
        # Only a text has something that was read: the other subs have no such outputs.
        if sub["type"] == "text":
            ctx.set_output(f"{sub['id']}_scraped", text)
            if sub["text"]["mode"] == "extract":
                extracted = "" if reading is None else reading.extract_text or ""
                ctx.set_output(f"{sub['id']}_extracted", extracted)
    return "then"


def _appear_and_disappear(
    ctx: NodeContext,
    began_ms: float,
    appeared: Callable[[Screenshot, float], cv.MainFound | None],
    still_there: Callable[[Screenshot, float], bool],
    *,
    from_start: bool,
) -> cv.MainFound:
    """Watch the page with `appeared` until the object appears and then with `still_there`
    until it is gone, as Alyvix 3 does; both waits share the time of the node. The measure
    ends when the object is gone, and starts at the start of the node (`from_start`, the
    detection appear_disappear) or when the object appeared (the detection disappear).
    Gives the object as it appeared."""
    session = _session(ctx)
    scale = session.settings.device_scale_factor

    def pause() -> None:
        ctx.sleep(0)

    whole_ms = _timeout_ms(ctx)
    shown = watch(
        session,
        lambda screen: appeared(screen, scale),
        "The object",
        limit_ms=whole_ms,
        pause=pause,
    )
    hidden = watch(
        session,
        lambda screen: None if still_there(screen, scale) else True,
        "The object",
        limit_ms=_timeout_ms(ctx),
        pause=pause,
        gone=True,
        named_ms=whole_ms,
    )
    if from_start:
        _timed(ctx, hidden.at_ms - began_ms, hidden.accuracy_ms)
    else:
        _timed(ctx, hidden.at_ms - shown.at_ms, hidden.accuracy_ms + shown.accuracy_ms)
    return shown.found


@NODES.node("vision.find_image")
def find_image(ctx: NodeContext) -> str:
    began_ms = now_ms()
    template = ctx.typed("template", bytes)
    threshold = ctx.typed("threshold", float)
    if not 0 <= threshold <= 1:
        raise VisionFailure("threshold_invalid", "The threshold must be between 0 and 1.")
    search = ImageSearch(cv.template(template), threshold, ctx.typed("colors", bool))
    region = _rect(ctx, "region")
    scores = _Scores()

    def look(screen: Screenshot, scale: float) -> list[tuple[Rect, float]] | None:
        places, best = cv.find_image(screen, search, region=region, scaling_factor=scale)
        scores.seen({} if best is None else {"score": best}, found=bool(places))
        return places or None

    try:
        found = _look(ctx, began_ms, look, "The image")
    finally:
        _scored(ctx, scores.values)
        if scores.values:
            # A variable can give the threshold: the report says which one was used.
            ctx.attribute("threshold", threshold)
    places = found or []
    _found(ctx, bool(places))
    ctx.set_output("rects", [_rect_value(place) for place, _ in places])
    ctx.set_output("scores", [score for _, score in places])
    return "then"


@NODES.node("vision.find_rectangles")
def find_rectangles(ctx: NodeContext) -> str:
    began_ms = now_ms()
    sizes = [ctx.typed(pin, int) for pin in ("min_width", "max_width", "min_height", "max_height")]
    if any(size < 0 for size in sizes) or sizes[0] > sizes[1] or sizes[2] > sizes[3]:
        raise VisionFailure(
            "size_invalid",
            "The sizes must not be negative, and each minimum not above its maximum.",
        )
    search = RectangleSearch(*sizes)
    region = _rect(ctx, "region")
    found = _look(
        ctx,
        began_ms,
        lambda screen, scale: (
            cv.find_rectangles(screen, search, region=region, scaling_factor=scale) or None
        ),
        "A rectangle",
    )
    places = found or []
    _found(ctx, bool(places))
    ctx.set_output("rects", [_rect_value(place) for place in places])
    return "then"


@NODES.node("vision.read_text")
def read_text(ctx: NodeContext) -> str:
    began_ms = now_ms()
    pattern = ctx.input("pattern", None)
    extract = ctx.input("extract", None)
    if not isinstance(pattern, str | None) or not isinstance(extract, str | None):
        raise NodeFailure("type_mismatch", "The input 'pattern' or 'extract' has a wrong type.")
    text = cv.Text(
        cv.text_rule(ctx.typed("mode", str), pattern, extract),
        cv.language(ctx.typed("language", str)),
    )
    region = _rect(ctx, "region")
    page = _image(ctx) is None

    def reading(screen: Screenshot, _: float) -> Reading | None:
        found = cv.read_text(screen, text, region=region)
        # On the page, a text that is not found yet is looked for again.
        return found if found.found or not page else None

    found = _look(ctx, began_ms, reading, "The text")
    ctx.set_output("text", "" if found is None else found.scraped_text)
    _found(ctx, found is not None and found.found, "matched")
    ctx.set_output("value", "" if found is None else found.extract_text or "")
    return "then"


# Mouse and keyboard --------------------------------------------------------------------------


@NODES.node("vision.click_at")
def click_at(ctx: NodeContext) -> str:
    timing = actions.click_at(
        _session(ctx),
        _target(ctx),
        button=ctx.typed("button", str),
        count=ctx.typed("count", int),
        modifiers=[str(key) for key in ctx.typed("modifiers", list)],
    )
    _measured(ctx, timing)
    return "then"


@NODES.node("vision.move_to")
def move_to(ctx: NodeContext) -> str:
    _measured(ctx, actions.move_to(_session(ctx), _target(ctx)))
    return "then"


@NODES.node("vision.drag")
def drag(ctx: NodeContext) -> str:
    start, end = _point(ctx, "from_point"), _point(ctx, "to_point")
    if start is None or end is None:
        raise NodeFailure(
            "point_missing", "A drag needs the point where it starts and where it ends."
        )
    _measured(ctx, actions.drag(_session(ctx), start, end, button=ctx.typed("button", str)))
    return "then"


@NODES.node("vision.type_keys")
def type_keys(ctx: NodeContext) -> str:
    text = ctx.input("text", None)
    key = ctx.input("key", None)
    if not isinstance(text, str | Secret | None) or not isinstance(key, str | None):
        raise NodeFailure(
            "type_mismatch", "The input 'text' or 'key' has a value of the wrong type."
        )
    timing = actions.type_keys(
        _session(ctx),
        text,
        key,
        delay_ms=ctx.typed("delay_ms", int),
        sensitive=ctx.typed("sensitive", bool),
        timeout_ms=_timeout_ms(ctx),
    )
    _measured(ctx, timing)
    return "then"
