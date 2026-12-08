# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Ask the text logic of Alyvix 4 what it decides for a table of words, and write that down.

The golden corpus has no date logic, no map and no tolerant pattern: their answers depend on
the clock or on the maps of a test case. This tool gives the words of a table to
`TextManager` of Alyvix 4 (`alyvix/core/engine/text.py`) and stores its answers in
`text_cases.json`, next to the inputs:

- `regexps`: `_build_regexp`, the tolerant pattern of a map key;
- `dates`: `_get_date_str` and `_get_hour_str` on a text in lower case with single spaces;
- `readings`: `_find_sub` with a pattern (`find`), and `scrape` with a map, with a logic
  (numbers and dates) or with neither, on words placed in a region of a screenshot.

The words are not read by Tesseract: the binding of Tesseract is replaced by one that gives
the words of the table, in the pixels of the picture that Alyvix 4 makes twice as large. The
clock of `text.py` is frozen at `NOW`: its `datetime.datetime.now()` gives that time.

The tool must run with a Python that has the dependencies of Alyvix 4 (OpenCV, NumPy, the
Tesseract binding). Alyvix 4 is used from its source folder, which is only read: no bytecode
is written.

Usage: python -B tools/golden/alyvix4_text.py <Alyvix 4 source folder> tools/golden/text_cases.json
"""

from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.dont_write_bytecode = True

NOW = datetime.datetime(2026, 12, 8, 12, 34, 56, 789000)
SCREEN = (1280, 800)
# Where the words of most cases are read: x, y, width, height on the screenshot.
REGION = (100, 50, 600, 40)

REGEXPS = ["Open", "closed", "in progress", "a4bh6g8do0e3ft7il1|s5z2k", "Total: 12.5", "x(y)+"]

DATE_TEXTS = [
    "08/12/2026 12:00:00",
    "08/12/2026",
    "07/12/2026 13:00",
    "01/12/2026 10:00:00",
    "15/11/2026",
    "2026/12/08 10:30:00",
    "20261208",
    "8 December 2026 12:30",
    "8 dicembre 2026",
    "December 8, 2026 01:15:00 pm",
    "Dec. 8, 2026",
    "12:30:00",
    "12:30",
    "11:59:59 am",
    "O8/l2/2O26 l2:OO",
    "Updated 3 nov. 2026 at 09:15",
    "99/99/2026",
    "nothing here",
    "12:30.00 pm",
    "123456",
    "jan. 5, 2026",
    "5 feb. 2026 23:59:59",
    "31/12/2025 23:00:00",
    "Last  run: 08/12/2026   11:40",
]
DATE_LOGICS = ["date_last_hour", "date_last_day", "date_last_week", "date_last_month"]

# The full-width digits are digits for `re` and `int` too.
NUMBER_TEXTS = [
    "-5",
    "- 12 items",
    "0",
    "42 errors",
    "abc",
    "3-4",
    "".join(map(chr, (0xFF11, 0xFF12))),
    "total 0 7",
]

MAPS = [
    (
        {"open": "1", "closed": "0", "in progress": "2"},
        ["Open", "CL0SED", "in progress", "progress", "nothing", "0pen now", "in pr0gress today"],
    ),
    (
        {"ok": "green", "warning": "yellow", "critical": "red"},
        ["OK", "Warn", "CRITICAL!", "w4rning"],
    ),
]

# Words of a line as Alyvix 4 has them after the reading: text, left, top, right, bottom, in
# the pixels of the area that was read.
type Words = list[list[Any]]


def line(text: str, left: int = 4, top: int = 6) -> Words:
    """The words of a text on one line, 9 pixels for each character and a space of 6."""
    words: Words = []
    for word in text.split():
        right = left + 9 * len(word)
        words.append([word, left, top, right, top + 20])
        left = right + 6
    return words


def reading_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for text in DATE_TEXTS:
        for logic in DATE_LOGICS:
            cases.append({"region": REGION, "words": line(text), "logic": logic})
    for text in NUMBER_TEXTS:
        cases.append({"region": REGION, "words": line(text), "logic": "number_more_than_zero"})
    for map_dict, texts in MAPS:
        for text in texts:
            cases.append({"region": REGION, "words": line(text), "map": map_dict})
    sign_in = line("Sign in to continue")
    # `continue$` is never found: Alyvix 4 tries the words again with a space after them.
    patterns = ["in to", "continue", "Sign.*continue", "to$", "continue$", "xyz", "(", "SIGN IN"]
    for pattern in patterns:
        cases.append({"region": REGION, "words": sign_in, "pattern": pattern})
    # Alyvix 4 puts ".*" after the words it tries again: there `e \.` finds the last word.
    cases.append({"region": REGION, "words": line("e e"), "pattern": r"e \.|e e"})
    cases.append({"region": REGION, "words": line("ok then ok"), "pattern": "ok"})
    cases.append({"region": REGION, "words": line("Total — 12"), "pattern": "- 12"})
    cases.append({"region": REGION, "words": line("Total — 12"), "pattern": "—"})
    # Without a pattern: the rectangle around the words.
    cases.append({"region": REGION, "words": line("Monitored hosts 12")})
    cases.append({"region": REGION, "words": []})
    # A word that reaches the corner of the region is left out; when every word is, Alyvix 4
    # gives an odd place.
    corner = [["Wide", 0, 0, 600, 40], ["small", 20, 10, 60, 25]]
    cases.append({"region": REGION, "words": corner})
    cases.append({"region": REGION, "words": corner[:1]})
    # The left and top sides of the corner are compared with the place of the region on the
    # screenshot, so a word that starts inside the area still reaches the corner.
    cases.append({"region": REGION, "words": [["Inner", 10, 10, 600, 40], *corner[1:]]})
    # A region that the screenshot cuts, and one outside of it.
    cases.append({"region": (-20, -10, 200, 40), "words": line("cut", 2, 2)})
    cases.append({"region": (1300, 900, 50, 20), "words": line("away")})
    cases.append({"region": (1260, 790, 50, 20), "words": line("edge", 1, 1), "pattern": "edge"})
    return cases


def run(alyvix4: Path, output: Path) -> None:
    sys.path.insert(0, str(alyvix4))
    import cv2
    import numpy
    from alyvix.core.engine import text as text_module
    from alyvix.core.engine.text import TextManager

    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Frozen:
            return cls(*NOW.timetuple()[:6], NOW.microsecond)

    text_module.datetime = SimpleNamespace(datetime=Frozen, timedelta=datetime.timedelta)

    current: Words = []

    class Word:
        def __init__(self, text: str, box: tuple[int, int, int, int]) -> None:
            self.text, self.box = text, box

        def GetUTF8Text(self, level: int) -> str:  # noqa: N802 - the name of the binding
            return self.text

        def Confidence(self, level: int) -> float:  # noqa: N802
            return 90.0

        def BoundingBoxInternal(self, level: int) -> tuple[int, int, int, int]:  # noqa: N802
            return self.box

    class Api:
        def __init__(self, path: str | None = None, lang: str | None = None) -> None:
            pass

        def __enter__(self) -> Api:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def SetImage(self, image: object) -> None:  # noqa: N802
            pass

        def SetPageSegMode(self, mode: int) -> None:  # noqa: N802
            pass

        def Recognize(self) -> None:  # noqa: N802
            pass

        def GetIterator(self) -> None:  # noqa: N802
            return None

    def iterate_level(iterator: object, level: int) -> list[Word]:
        # Alyvix 4 reads a picture twice as large and halves the rectangles.
        return [
            Word(text, (2 * left, 2 * top, 2 * right, 2 * bottom))
            for text, left, top, right, bottom in current
        ]

    text_module.tesserocr = SimpleNamespace(
        PyTessBaseAPI=Api,
        PSM=SimpleNamespace(AUTO=3),
        RIL=SimpleNamespace(WORD=3),
        iterate_level=iterate_level,
    )

    width, height = SCREEN
    manager = TextManager()
    manager.set_color_screen(numpy.zeros((height, width, 3), numpy.uint8))
    manager.set_gray_screen(numpy.zeros((height, width), numpy.uint8))
    manager.set_scaling_factor(1.0)

    readings = []
    for case in reading_cases():
        current[:] = case["words"]
        x, y, w, h = case["region"]
        roi = SimpleNamespace(
            x=x, y=y, w=w, h=h,
            unlimited_left=False, unlimited_up=False, unlimited_right=False, unlimited_down=False,
        )  # fmt: skip
        try:
            if "pattern" in case:
                # `set_regexp` would fill the arguments of the pattern, which are not moved.
                manager._regexp = case["pattern"]
                found = manager.find(None, roi=roi)[0]
            else:
                found = manager.scrape(roi, map_dict=case.get("map"), logic=case.get("logic"))[0]
        except Exception as error:
            # Alyvix 4 stops here: the new code must stop with the same kind of error.
            readings.append({**case, "error": type(error).__name__})
            continue
        result = {
            "place": [int(found.x), int(found.y), int(found.w), int(found.h)],
            "scraped_text": found.scraped_text,
            "extract_text": found.extract_text,
            "check": bool(found.check),
        }
        readings.append({**case, "result": result})

    dates = []
    for text in DATE_TEXTS:
        # As `TextManager.scrape` gives a text to them.
        one_space = re.sub(r"\s+", " ", text.lower()).strip()
        dates.append(
            {
                "text": one_space,
                "date": list(manager._get_date_str(one_space)),
                "hour": list(manager._get_hour_str(one_space)),
            }
        )

    document = {
        "written_by": {"engine": "Alyvix 4, TextManager", "opencv": cv2.__version__},
        "now": NOW.isoformat(),
        "screen": list(SCREEN),
        "regexps": [{"text": text, "regexp": manager._build_regexp(text)} for text in REGEXPS],
        "dates": dates,
        "readings": readings,
    }
    output.write_text(
        json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    errors = sum(1 for reading in readings if "error" in reading)
    print(f"{len(readings)} readings ({errors} stop Alyvix 4), {len(dates)} dates")


if __name__ == "__main__":
    # Alyvix 4 changes the working folder when it is imported.
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
