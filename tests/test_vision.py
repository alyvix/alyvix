# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The bindings of the native vision and the searches of `alyvix.cv` on one picture: the
contouring, the text settings of the nodes, the failures for the user, a native search
that lets the other Python threads run, and the time of a change of the page from its
frames."""

import itertools
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from alyvix import ocr
from alyvix._native import ImageSearch, Word, auto_contour, read_words
from alyvix.cv import VisionFailure
from alyvix.cv.page import _changed_at
from alyvix.cv.search import (
    Group,
    Sub,
    Text,
    cut,
    find_object,
    language,
    read_text,
    screenshot,
    text_rule,
)
from alyvix.web.session import Frame

CORPUS = Path(__file__).resolve().parents[1] / "tools" / "golden" / "corpus"
REGION = (100, 50, 600, 40)


@dataclass(frozen=True)
class _Word:
    """A word as the native engine gives it."""

    text: str
    left: int
    top: int
    right: int
    bottom: int
    confidence: float = 90.0


def _line(text: str) -> list[Word]:
    words: list[_Word] = []
    left = 4
    for word in text.split():
        words.append(_Word(word, left, 6, left + 9 * len(word), 26))
        left += 9 * len(word) + 6
    return cast("list[Word]", words)


def test_the_contouring_gives_the_boxes_of_alyvix_4() -> None:
    expected = json.loads((CORPUS / "expected_contours.json").read_text(encoding="utf-8"))
    screens = {
        path.name: screenshot(path.read_bytes()) for path in (CORPUS / "screens").glob("*.png")
    }
    compared = 0
    for result in expected["results"]:
        scaling = expected["parameter_sets"][result["parameter_set"]]["scaling_factor"]
        found = auto_contour(screens[result["screen"]], scaling)
        wanted = tuple(
            [tuple(box) for box in result[kind]]
            for kind in ("image_boxes", "rect_boxes", "text_boxes")
        )
        assert found == wanted, (result["screen"], result["parameter_set"])
        compared += 1
    # 6 screenshots, each with 2 parameter sets.
    assert compared >= 12


@pytest.mark.parametrize(
    ("mode", "pattern", "extract", "text", "found", "value"),
    [
        ("read", None, None, "Order 4521 ready", True, None),
        ("check", r"Order \d+", None, "Order 4521 ready", True, "Order 4521"),
        ("check", "missing", None, "Order 4521 ready", False, None),
        ("extract", None, "number", "Order 4521 ready", True, "4521"),
        ("extract", None, "number", "no number", False, None),
        ("extract", None, "date", "Last run 08/12/2026 11:40", True, "20261208114000"),
        # Alyvix 4 stops on a date that does not exist: here it is no date.
        ("extract", None, "date", "on 99/99/2026", False, None),
        ("extract", None, "time", "Last run at 11:40:05", True, "114005"),
        ("extract", None, "time", "no time", False, None),
        ("extract", r"Order (\d+)", "pattern_group", "Order 4521 ready", True, "4521"),
        ("extract", r"Order \d+", "pattern_group", "Order 4521 ready", True, "Order 4521"),
    ],
)
def test_the_text_settings_of_a_node_decide_the_words(
    mode: str, pattern: str | None, extract: str | None, text: str, found: bool, value: str | None
) -> None:
    reading = text_rule(mode, pattern, extract)(REGION, REGION, _line(text))

    assert (reading.found, reading.extract_text, reading.scraped_text) == (found, value, text)


@pytest.mark.parametrize(
    ("mode", "pattern", "extract", "code"),
    [
        ("look", None, None, "text_mode_invalid"),
        ("check", None, None, "pattern_missing"),
        ("check", "(", None, "pattern_invalid"),
        ("extract", None, None, "extract_missing"),
        ("extract", None, "pattern_group", "pattern_missing"),
    ],
)
def test_text_settings_that_cannot_be_used_are_refused(
    mode: str, pattern: str | None, extract: str | None, code: str
) -> None:
    with pytest.raises(VisionFailure) as raised:
        text_rule(mode, pattern, extract)
    assert raised.value.code == code


def test_a_failure_of_a_search_says_nothing_of_the_engine() -> None:
    with pytest.raises(VisionFailure) as raised:
        screenshot(b"not a picture")
    assert (raised.value.code, raised.value.message) == (
        "image_invalid",
        "The picture is not a PNG image that can be read.",
    )
    with pytest.raises(VisionFailure) as raised:
        language("../eng")
    assert raised.value.code == "language_unknown"


def test_a_region_is_cut_to_the_picture() -> None:
    assert cut((-20, -10, 200, 40), 1280, 800) == (0, 0, 180, 30)
    assert cut((1270, 790, 50, 20), 1280, 800) == (1270, 790, 10, 10)
    assert cut((1280, 0, 10, 10), 1280, 800) is None
    assert cut((10, 10, 0, 5), 1280, 800) is None


def _while_searching(search: Callable[[], object]) -> tuple[float, float]:
    """How long a search took on another thread, and the longest time that this thread could
    not run in the meantime."""
    times: dict[str, float] = {}

    def run() -> None:
        times["start"] = time.perf_counter()
        search()
        times["end"] = time.perf_counter()

    thread = threading.Thread(target=run)
    ticks: list[float] = []
    thread.start()
    while thread.is_alive():
        ticks.append(time.perf_counter())
    thread.join()
    inside = [
        times["start"],
        *(t for t in ticks if times["start"] < t < times["end"]),
        times["end"],
    ]
    longest = max(later - earlier for earlier, later in itertools.pairwise(inside))
    return times["end"] - times["start"], longest


def test_a_native_search_lets_the_other_python_threads_run() -> None:
    screen = screenshot((CORPUS / "screens" / "dashboard.png").read_bytes())
    english = ocr.language()
    title = screen.crop((40, 20, 200, 60))
    whole = (0, 0, screen.width, screen.height)
    group = Group(ImageSearch(title, 0.9, True), [Sub(Text(text_rule("read"), english), whole)])
    # The main is found, so the text sub is read: the long part of the search.
    found = find_object(screen, [group])
    assert found.appeared is not None and found.appeared[0].readings[0] is not None
    searches = {
        "read_words": lambda: read_words(screen, english, whole),
        "find_object": lambda: find_object(screen, [group]),
    }
    for name, search in searches.items():
        took, longest = _while_searching(search)
        # With the GIL held, this thread would wait for the whole reading of the text; only
        # the Python function that decides a text sub may keep it for a moment. The wait
        # is compared with the time of the search: a slow machine changes both.
        assert took > 0.2, name
        assert longest < took / 2, (name, took, longest)


def test_the_specification_offers_the_languages_of_the_package() -> None:
    specification = Path(ocr.__file__).parents[1] / "spec" / "nodes" / "vision.json"
    nodes = json.loads(specification.read_text(encoding="utf-8"))
    offered = [
        tuple(data_input["values"])
        for node in nodes["nodes"]
        for data_input in node.get("data_inputs", [])
        if data_input["id"] == "language"
    ]
    assert offered == [ocr.LANGUAGES]


@pytest.mark.parametrize("name", ocr.LANGUAGES)
def test_a_text_of_a_picture_is_read_in_its_region_with_each_language(name: str) -> None:
    screen = screenshot((CORPUS / "screens" / "login.png").read_bytes())
    reading = read_text(screen, Text(text_rule("check", "Sign in"), ocr.language(name)))
    assert reading.found and reading.extract_text is not None


@pytest.mark.parametrize(
    ("times", "shown_from", "first", "wanted"),
    [
        # No frame: the middle between the two pictures, more or less half of the time
        # between them, as Alyvix 4 has it.
        ((), 0, False, (150.0, 50.0)),
        # The newest frame does not show the change, as when a frame differs from a picture.
        ((110, 120), 9, False, (150.0, 50.0)),
        # The first frame that shows the change gives its time, within one frame.
        ((110, 120, 130, 140, 150), 2, False, (130.0, 16.0)),
        ((110, 120, 130), 0, False, (110.0, 16.0)),
        # A frame older than the last picture without the change, or newer than the picture
        # with it, does not count.
        ((90, 130, 210), 0, False, (130.0, 16.0)),
        ((90,), 0, False, (150.0, 50.0)),
        # Before the first picture, what the page showed at the start counts as of the start.
        ((90, 130), 0, True, (100.0, 16.0)),
        ((90, 130), 1, True, (130.0, 16.0)),
    ],
)
def test_the_time_of_a_change_comes_from_the_first_frame_that_shows_it(
    times: tuple[int, ...], shown_from: int, first: bool, wanted: tuple[float, float]
) -> None:
    # The pictures without and with the change were taken at 100 and 200.
    frames = [Frame(float(at), bytes([number])) for number, at in enumerate(times)]

    found = _changed_at(
        frames, lambda frame: frame.jpeg[0] >= shown_from, 100.0, 200.0, first=first, frame_ms=16.0
    )

    assert found == wanted


def test_few_of_many_frames_are_searched_for_the_time_of_a_change() -> None:
    frames = [Frame(100.0 + number, bytes([number])) for number in range(100)]
    looked: list[int] = []

    def shows(frame: Frame) -> bool:
        looked.append(frame.jpeg[0])
        return frame.jpeg[0] >= 37

    assert _changed_at(frames, shows, 100.0, 200.0, first=False, frame_ms=16.0) == (137.0, 16.0)
    assert len(looked) <= 8
