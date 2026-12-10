# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The text logic of `alyvix.ocr` against the answers of Alyvix 4 for a table of words
(`tools/golden/text_cases.json`, written by `tools/golden/alyvix4_text.py`): the tolerant
patterns of the maps, the dates and times, the maps, the numbers, the patterns, and the
rectangle around the words. The date logics run on the clock that the tool froze in Alyvix
4: here it is given to `alyvix.ocr` as `now`."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from alyvix import ocr
from alyvix._native import Word
from alyvix.cv.search import cut

CASES = Path(__file__).resolve().parents[1] / "tools" / "golden" / "text_cases.json"


@dataclass(frozen=True)
class _Word:
    """A word as the native engine gives it."""

    text: str
    left: int
    top: int
    right: int
    bottom: int
    confidence: float = 90.0


def _cases() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(CASES.read_text(encoding="utf-8"))
    return document


def _answer(case: dict[str, Any], screen: tuple[int, int], now: datetime) -> dict[str, Any]:
    """What `alyvix.ocr` answers for a reading of the table, in the form the tool wrote."""
    words = cast("list[Word]", [_Word(*word) for word in case["words"]])
    region = cast("ocr.Rect", tuple(case["region"]))
    area = cut(region, *screen)
    try:
        if "pattern" in case:
            reading = ocr.find(case["pattern"], area, words)
        else:
            reading = ocr.scrape(
                region, area, words, case.get("map"), case.get("logic"), now=lambda: now
            )
    except re.error:
        # The name of the class from Python 3.13 on; before, it is `error`.
        return {"error": "PatternError"}
    except Exception as error:
        return {"error": type(error).__name__}
    return {
        "result": {
            "place": list(reading.place),
            "scraped_text": reading.scraped_text,
            "extract_text": reading.extract_text,
            "check": reading.check,
        }
    }


def test_the_readings_are_decided_as_alyvix_4_decides_them() -> None:
    cases = _cases()
    now = datetime.fromisoformat(cases["now"])
    screen = (cases["screen"][0], cases["screen"][1])
    differences = []
    for case in cases["readings"]:
        wanted = {key: case[key] for key in ("result", "error") if key in case}
        found = _answer(case, screen, now)
        if found != wanted:
            differences.append(f"{case}: {found}")

    assert not differences, "\n".join(differences)
    # Dates with four logics, numbers, maps, patterns and rectangles; nine stop Alyvix 4.
    assert len(cases["readings"]) >= 135
    assert sum("error" in case for case in cases["readings"]) >= 9
    assert sum(case.get("result", {}).get("check") is True for case in cases["readings"]) >= 40


def test_the_tolerant_patterns_and_the_dates_are_those_of_alyvix_4() -> None:
    cases = _cases()

    for case in cases["regexps"]:
        assert ocr.build_regexp(case["text"]) == case["regexp"]
    for case in cases["dates"]:
        assert list(ocr.get_date_str(case["text"])) == case["date"], case
        assert list(ocr.get_hour_str(case["text"])) == case["hour"], case
    assert len(cases["regexps"]) >= 6
    assert len(cases["dates"]) >= 24
