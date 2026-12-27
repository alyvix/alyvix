# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The searches on one picture: a template, rectangles, the text of a region, and an object of
one main and its subs.

The native module finds the places, as Alyvix 3 finds them; `alyvix.ocr` decides what the
words of a text mean. A rectangle is `(x, y, width, height)` in the pixels of the picture.
"""

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Final, cast

from alyvix import ocr
from alyvix._native import (
    ImageSearch,
    Language,
    Picture,
    RectangleSearch,
    Region,
    Screenshot,
    StoreError,
    Template,
    VisionError,
    Word,
    auto_contour,
    read_words,
)
from alyvix._native import find_object as native_find_object
from alyvix.cv.errors import VisionFailure
from alyvix.flow.errors import component_named
from alyvix.ocr import Reading, Rect

_LOG = logging.getLogger(__name__)
_DATE_FORMAT: Final = "%Y%m%d%H%M%S"
_TIME_FORMAT: Final = "%H%M%S"

# What a text component does with the words of its area: (region before the cut, area that
# was read or None, words) -> the reading.
type TextRule = Callable[[Rect, Rect | None, Sequence[Word]], Reading]
type Search = ImageSearch | RectangleSearch
# The PNG bytes of a template, by its file name.
type Templates = Callable[[str], bytes]


@dataclass(frozen=True)
class Text:
    """A text component: the language of its words and the rule that decides them."""

    rule: TextRule
    language: Language


@dataclass(frozen=True)
class Sub:
    component: Search | Text
    # dx, dy, width, height from the top left corner of the main.
    region: Rect
    # Left, up, right, down: the sides that reach the border of the picture.
    unlimited: tuple[bool, bool, bool, bool] = (False, False, False, False)


@dataclass(frozen=True)
class Group:
    """One main, searched on the whole picture, and the subs around each of its places."""

    main: Search
    subs: Sequence[Sub] = ()


@dataclass(frozen=True)
class MainFound:
    """A place of a main, with the place of each sub (None: not found) and the reading of
    each text sub (None for the other subs)."""

    place: Rect
    subs: tuple[Rect | None, ...]
    readings: tuple[Reading | None, ...]


@dataclass(frozen=True)
class ObjectFound:
    """Every place of the main of each group, in the order of Alyvix 3. When the object
    appeared, `appeared` has the main of each group it appeared with: the first one that has
    all its subs. `scores` has, for each group, the best score of its main and of each sub:
    the highest over every place where an image component was searched, also under its
    threshold; None for a rectangle, a text, and an image that was not searched."""

    groups: tuple[tuple[MainFound, ...], ...]
    appeared: tuple[MainFound, ...] | None
    scores: tuple[tuple[float | None, ...], ...]


def _native[T](call: Callable[[], T]) -> T:
    """A call of the native engine, with a failure for the user in place of its error."""
    try:
        return call()
    except VisionError as error:
        _LOG.warning("a vision search failed (%s): %s", error.kind, error)
        if error.kind == "invalid_input":
            raise VisionFailure(
                "vision_input_invalid", "The picture or the settings of the search cannot be used."
            ) from None
        raise VisionFailure("vision_failed", "The picture could not be searched.") from None


def screenshot(image: bytes) -> Screenshot:
    """A PNG picture, ready to be searched."""
    try:
        picture = Picture.from_png(image)
    except StoreError as error:
        _LOG.info("a picture could not be read (%s): %s", error.kind, error)
        raise VisionFailure(
            "image_invalid", "The picture is not a PNG image that can be read."
        ) from None
    return _native(lambda: Screenshot(picture))


# A template is a part of a screen. The search keeps several copies of it in memory.
_MAX_TEMPLATE_PIXELS: Final = 16 * 1024 * 1024


def template(image: bytes) -> Template:
    """A whole PNG picture as a template."""
    screen = screenshot(image)
    if screen.width * screen.height > _MAX_TEMPLATE_PIXELS:
        raise VisionFailure(
            "image_invalid",
            "The picture of an image component is larger than 16 megapixels: draw the "
            "component around a smaller part of the screen.",
        )
    return _native(lambda: screen.crop((0, 0, screen.width, screen.height)))


def cut(region: Rect, width: int, height: int) -> Rect | None:
    """The part of `region` inside a picture of this size, as `TextManager._find_sub` of
    Alyvix 3 cuts it; None when nothing of it is inside."""
    x, y, region_width, region_height = region
    x1, x2 = min(max(x, 0), width), min(max(x + region_width, 0), width)
    y1, y2 = min(max(y, 0), height), min(max(y + region_height, 0), height)
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2 - x1, y2 - y1)


def center(rect: Rect) -> tuple[int, int]:
    """The middle of a rectangle, in whole pixels."""
    x, y, width, height = rect
    return x + width // 2, y + height // 2


def _area(screen: Screenshot, region: Rect | None) -> tuple[bool, Rect | None]:
    """Whether there is something to search, and the area (None: the whole picture)."""
    if region is None:
        return True, None
    area = cut(region, screen.width, screen.height)
    return area is not None, area


def find_image(
    screen: Screenshot,
    search: ImageSearch,
    *,
    region: Rect | None = None,
    scaling_factor: float = 1.0,
) -> tuple[list[tuple[Rect, float]], float | None]:
    """The places where the template matches, with their scores, in the order of Alyvix 3;
    and the best score of the region, also under the threshold (None: nothing to compare)."""
    inside, area = _area(screen, region)
    if not inside:
        return [], None
    return _native(lambda: search.find(screen, area, scaling_factor))


def find_rectangles(
    screen: Screenshot,
    search: RectangleSearch,
    *,
    region: Rect | None = None,
    scaling_factor: float = 1.0,
) -> list[Rect]:
    """The rectangles of the size range, in the order of Alyvix 3."""
    inside, area = _area(screen, region)
    if not inside:
        return []
    return _native(lambda: search.find(screen, area, scaling_factor))


def proposals(screen: Screenshot, scaling_factor: float = 1.0) -> list[Rect]:
    """The boxes that Alyvix 3 proposes on a picture for the components of an object, as its
    designer lists them: the images, then the rectangles, then the texts."""
    images, rectangles, texts = _native(lambda: auto_contour(screen, scaling_factor))
    return [*images, *rectangles, *texts]


def text_of(reading: Reading | None, component: Mapping[str, Any]) -> str:
    """The text that a sub gives: the extracted value in the mode extract, else the text that
    was read; empty for a sub that is not a text."""
    if reading is None:
        return ""
    if component["text"]["mode"] == "extract":
        return reading.extract_text or ""
    return reading.scraped_text


def read_text(screen: Screenshot, text: Text, *, region: Rect | None = None) -> Reading:
    """The words of a region (the whole picture without one), decided by the rule of the
    text."""
    wanted = region if region is not None else (0, 0, screen.width, screen.height)
    area = cut(wanted, screen.width, screen.height)
    words = [] if area is None else _native(lambda: read_words(screen, text.language, area))
    return text.rule(wanted, area, words)


def language(name: str) -> Language:
    """The language data of the package, by its Tesseract name."""
    try:
        return ocr.language(name)
    except LookupError:
        raise VisionFailure(
            "language_unknown", f"The language '{name}' is not available for reading text."
        ) from None


def text_rule(mode: str, pattern: str | None = None, extract: str | None = None) -> TextRule:
    """The rule of the text settings of a vision node.

    - `read`: the text and the rectangle around its words; always found.
    - `check`: the first word where `pattern` matches, as Alyvix 3 finds a regular
      expression; the extracted text is what the pattern matched.
    - `extract`: the rectangle around the words, found when the value is there: the first
      whole number, the date (`YYYYmmddHHMMSS`, as the date logics of Alyvix 3 read it, a date
      alone at midnight, a time alone today), the time (`HHMMSS`); `pattern_group` is found
      as `check` and gives the first group of the pattern (all it matched, without a group).
    """
    problem = ocr.settings_problem(mode, pattern, extract)
    if problem is not None:
        raise VisionFailure(*problem)
    if mode == "read":
        return ocr.scrape
    # `settings_problem` made sure that these two have a pattern.
    if mode == "check":
        return partial(_pattern, cast("str", pattern))
    if extract == "pattern_group":
        return partial(_pattern_group, cast("str", pattern))
    values = {"number": ocr.number_of, "date": _date, "time": _time}
    return partial(_extracted, values[cast("str", extract)])


def _pattern(pattern: str, region: Rect, area: Rect | None, words: Sequence[Word]) -> Reading:
    return ocr.find(pattern, area, words)


def _pattern_group(pattern: str, region: Rect, area: Rect | None, words: Sequence[Word]) -> Reading:
    reading = ocr.find(pattern, area, words)
    if reading.extract_text is None:
        return reading
    # The pattern matched this text: found again in it, it gives its groups.
    match = re.search(pattern, reading.extract_text, re.DOTALL | re.IGNORECASE)
    if match is None or not match.re.groups:
        return reading
    return replace(reading, extract_text=match.group(1) or "")


def _extracted(
    value_of: Callable[[str], str | None],
    region: Rect,
    area: Rect | None,
    words: Sequence[Word],
) -> Reading:
    reading = ocr.read(region, area, words)
    text = reading.scraped_text
    return replace(reading, extract_text=value_of(text) if text else None)


def _date(text: str) -> str | None:
    try:
        found = ocr.date_of(text)
    except ValueError:
        # Alyvix 3 stops on a date that does not exist; here it is a text without a date.
        return None
    return None if found is None else found.strftime(_DATE_FORMAT)


def _time(text: str) -> str | None:
    try:
        found = ocr.time_of(text)
    except ValueError:
        # As for a date: a time that does not exist is no time.
        return None
    return None if found is None else found.strftime(_TIME_FORMAT)


def find_object(
    screen: Screenshot, groups: Sequence[Group], scaling_factor: float = 1.0
) -> ObjectFound:
    """Look for an object as `EngineManager.worker` of Alyvix 3 does on one screenshot: every
    place of the main of each group on the whole picture; around each, every sub in its
    region with its first result. `scaling_factor` is the scale of the screen the object was
    drawn on (for a page, its device scale factor): Alyvix 3 uses it for the distance at which
    two places of a template are the same."""
    readings: dict[tuple[int, int], list[Reading]] = {}

    def read(
        group: int, sub: int, region: Rect, area: Rect | None, words: list[Word]
    ) -> Rect | None:
        text = cast("Text", groups[group].subs[sub].component)
        reading = text.rule(region, area, words)
        # Every main reads every sub in order: the n-th reading is the one of the n-th main.
        readings.setdefault((group, sub), []).append(reading)
        return reading.place if reading.found else None

    native_groups = [
        (
            group.main,
            [
                (
                    Region(sub.region, sub.unlimited),
                    sub.component.language if isinstance(sub.component, Text) else sub.component,
                )
                for sub in group.subs
            ],
        )
        for group in groups
    ]
    found, appeared, scores = _native(
        lambda: native_find_object(screen, native_groups, scaling_factor, read)
    )
    mains = tuple(
        tuple(
            MainFound(
                place,
                tuple(subs),
                tuple(
                    readings[number, index][position]
                    if isinstance(groups[number].subs[index].component, Text)
                    else None
                    for index in range(len(subs))
                ),
            )
            for position, (place, subs) in enumerate(group)
        )
        for number, group in enumerate(found)
    )
    return ObjectFound(
        mains,
        None
        if appeared is None
        else tuple(mains[number][at] for number, at in enumerate(appeared)),
        tuple(tuple(group) for group in scores),
    )


def object_of(components: Sequence[Mapping[str, Any]], templates: Templates) -> Group:
    """The group of the components of a vision object, as its descriptor writes them: the
    first is the main, the others are subs. A region is a rectangle of the picture the object
    was drawn on, as the rectangle of a component is."""
    if not components:
        raise VisionFailure("components_missing", "The object has no component to look for.")
    main, *subs = components
    if main["type"] == "text":
        raise VisionFailure("text_main", "The first component is the main and cannot be a text.")
    main_x, main_y = main["rect"]["x"], main["rect"]["y"]
    made: list[Sub] = []
    for sub in subs:
        region = sub.get("region")
        if region is None:
            raise _about(
                sub, "region_missing", f"The sub {component_named(sub)} has no region of interest."
            )
        rect, unlimited = region["rect"], region["unlimited"]
        made.append(
            Sub(
                _component(sub, templates),
                (rect["x"] - main_x, rect["y"] - main_y, rect["width"], rect["height"]),
                (unlimited["left"], unlimited["up"], unlimited["right"], unlimited["down"]),
            )
        )
    found = _component(main, templates)
    # The main is not a text: checked above.
    return Group(cast("Search", found), made)


def _component(component: Mapping[str, Any], templates: Templates) -> Search | Text:
    kind = component["type"]
    settings = component.get(kind)
    if settings is None:
        raise _about(
            component,
            "component_settings_missing",
            f"The component {component_named(component)} has no {kind} settings.",
        )
    try:
        return _search_of(kind, settings, templates)
    except VisionFailure as failure:
        # The settings of one component cannot be used: the failure says which one.
        raise _about(
            component,
            failure.code,
            f"The component {component_named(component)}: {failure.message}",
        ) from None


def _about(component: Mapping[str, Any], code: str, message: str) -> VisionFailure:
    """A failure about one component: it carries the id, besides the words that name it."""
    failure = VisionFailure(code, message)
    failure.component = component["id"]
    return failure


def _search_of(kind: str, settings: Mapping[str, Any], templates: Templates) -> Search | Text:
    if kind == "image":
        return ImageSearch(
            template(templates(settings["template"])), settings["threshold"], settings["colors"]
        )
    if kind == "rectangle":
        width, height = settings["width"], settings["height"]
        return RectangleSearch(width["min"], width["max"], height["min"], height["max"])
    return Text(
        text_rule(settings["mode"], settings.get("pattern"), settings.get("extract")),
        language(settings["language"]),
    )
