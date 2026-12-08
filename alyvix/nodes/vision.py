# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vision nodes. Each one is a search of `alyvix.cv` or an action of `alyvix.web.actions` on
the pixels of a page picture.

A search with an `image` input looks at that picture once and goes on with what it found. A
search without one looks at the current page, one lossless picture after the other, until it
finds what it looks for; when the time of the node ends first, the node fails with
`vision_not_found`.

Rectangles are `{"x", "y", "width", "height"}` and points `{"x", "y"}`, in the pixels of the
picture: a page picture has `device_scale_factor` pixels for each CSS pixel, and the mouse
actions turn them into CSS pixels.
"""

from collections.abc import Callable, Mapping
from typing import Any, Final, cast

from alyvix._native import ImageSearch, RectangleSearch, Screenshot
from alyvix.cv import search as cv
from alyvix.cv.errors import VisionFailure
from alyvix.cv.page import watch
from alyvix.flow import NodeContext, NodeFailure, Secret
from alyvix.nodes.registry import Registry
from alyvix.nodes.web import _measured, _session, _timeout_ms
from alyvix.ocr import Reading, Rect
from alyvix.web import actions

NODES = Registry()

_DETECTIONS: Final = ("appear", "disappear", "appear_disappear")
_NOWHERE: Final[Rect] = (0, 0, 0, 0)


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


def _look[T](
    ctx: NodeContext, search: Callable[[Screenshot, float], T | None], what: str
) -> T | None:
    """Search the input `image` once (None: not there), or watch the page until found."""
    session = _session(ctx)
    scale = session.settings.device_scale_factor
    image = _image(ctx)
    if image is not None:
        return search(cv.screenshot(image), scale)
    return watch(
        session,
        lambda screen: search(screen, scale),
        what,
        limit_ms=_timeout_ms(ctx),
        pause=lambda: ctx.sleep(0),
    )


def _text_of(reading: Reading | None, component: Mapping[str, Any]) -> str:
    """The text output of a sub: the extracted value in the mode extract, else the text that
    was read; empty for a sub that is not a text."""
    if reading is None:
        return ""
    if component["text"]["mode"] == "extract":
        return reading.extract_text or ""
    return reading.scraped_text


# Searches ------------------------------------------------------------------------------------


@NODES.node("vision.object")
def find_object(ctx: NodeContext) -> str:
    detection = ctx.typed("detection", str)
    if detection not in _DETECTIONS:
        raise VisionFailure(
            "detection_invalid", "The detection must be appear, disappear or appear_disappear."
        )
    if detection != "appear":
        # The timing of a disappearance on the frames of the page comes with its own task.
        raise VisionFailure(
            "detection_not_available",
            f"The detection '{detection}' is not available yet: use the detection appear.",
        )
    # The config follows the schema of the descriptor: the run was validated.
    components = cast("list[dict[str, Any]]", ctx.config["components"])
    group = cv.object_of(components, _session(ctx).template)

    def appeared(screen: Screenshot, scale: float) -> cv.MainFound | None:
        found = cv.find_object(screen, [group], scale).appeared
        return None if found is None else found[0]

    main = _look(ctx, appeared, "The object")
    ctx.set_output("found", main is not None)
    subs = components[1:]
    places = [_NOWHERE] * len(subs) if main is None else [place or _NOWHERE for place in main.subs]
    readings = [None] * len(subs) if main is None else list(main.readings)
    place = _NOWHERE if main is None else main.place
    ctx.set_output("main_rect", _rect_value(place))
    ctx.set_output("main_point", _point_value(place, components[0].get("point")))
    rects = [_rect_value(sub_place) for sub_place in places]
    points = [
        _point_value(sub_place, sub.get("point"))
        for sub_place, sub in zip(places, subs, strict=True)
    ]
    texts = [_text_of(reading, sub) for reading, sub in zip(readings, subs, strict=True)]
    # Not found: the lists are empty, the outputs of each sub have nothing in them.
    ctx.set_output("sub_rects", rects if main is not None else [])
    ctx.set_output("sub_points", points if main is not None else [])
    ctx.set_output("sub_texts", texts if main is not None else [])
    for sub, rect, point, text in zip(subs, rects, points, texts, strict=True):
        ctx.set_output(f"{sub['id']}_rect", rect)
        ctx.set_output(f"{sub['id']}_point", point)
        ctx.set_output(f"{sub['id']}_text", text)
    return "then"


@NODES.node("vision.find_image")
def find_image(ctx: NodeContext) -> str:
    template = ctx.typed("template", bytes)
    threshold = ctx.typed("threshold", float)
    if not 0 <= threshold <= 1:
        raise VisionFailure("threshold_invalid", "The threshold must be between 0 and 1.")
    search = ImageSearch(cv.template(template), threshold, ctx.typed("colors", bool))
    region = _rect(ctx, "region")
    found = _look(
        ctx,
        lambda screen, scale: (
            cv.find_image(screen, search, region=region, scaling_factor=scale) or None
        ),
        "The image",
    )
    places = found or []
    ctx.set_output("found", bool(places))
    ctx.set_output("rects", [_rect_value(place) for place, _ in places])
    ctx.set_output("scores", [score for _, score in places])
    return "then"


@NODES.node("vision.find_rectangles")
def find_rectangles(ctx: NodeContext) -> str:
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
        lambda screen, scale: (
            cv.find_rectangles(screen, search, region=region, scaling_factor=scale) or None
        ),
        "A rectangle",
    )
    places = found or []
    ctx.set_output("found", bool(places))
    ctx.set_output("rects", [_rect_value(place) for place in places])
    return "then"


@NODES.node("vision.read_text")
def read_text(ctx: NodeContext) -> str:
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

    found = _look(ctx, reading, "The text")
    ctx.set_output("text", "" if found is None else found.scraped_text)
    ctx.set_output("matched", found is not None and found.found)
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
