# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The text of a vision search, decided as Alyvix 4 decides it.

The native engine reads the words of an area; what they mean is decided here, with Python
`re` as in Alyvix 4. The functions are moved from `TextManager` of Alyvix 4
(`alyvix/core/engine/text.py`): the same patterns, in the same order, on the same words.
Where Alyvix 4 does something odd, the code keeps it and a comment names the function of
Alyvix 4 it comes from: users expect a text to be found as Alyvix 4 finds it.

Not moved: the encrypted texts and the arguments inside a pattern
(`ArgsManager.get_string`). A pattern is used as it is written.

A word has its rectangle in the pixels of the area that was read. `region` is the region of
a sub on the screenshot before it is cut to the screenshot, `area` the part that was read
(None when nothing of the region is on the screenshot); both are `(x, y, width, height)`.
"""

import datetime
import difflib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from importlib import resources
from typing import Final

from alyvix._native import Language, Word

__all__ = [
    "DEFAULT_LANGUAGE",
    "EXTRACTS",
    "LANGUAGES",
    "MODES",
    "Reading",
    "Rect",
    "build_regexp",
    "date_of",
    "find",
    "get_date_str",
    "get_hour_str",
    "language",
    "number_of",
    "read",
    "scrape",
    "scraped_text",
    "settings_problem",
    "time_of",
]

# x, y, width, height, in the pixels of a picture.
type Rect = tuple[int, int, int, int]
type Clock = Callable[[], datetime.datetime]

DEFAULT_LANGUAGE: Final = "eng"
# The languages the package has data for, by their Tesseract names: English, German, French
# and Italian, the ones of Alyvix 4.
LANGUAGES: Final = ("eng", "deu", "fra", "ita")
# The text settings of the vision nodes: what a text component does with its words, and the
# value that the mode `extract` takes.
MODES: Final = ("read", "check", "extract")
EXTRACTS: Final = ("number", "date", "time", "pattern_group")
# A language is a file name of the package: no path, no dots.
_LANGUAGE_NAME: Final = re.compile(r"[A-Za-z0-9_]{1,32}")
_FLAGS: Final = re.DOTALL | re.IGNORECASE
_NOWHERE: Final[Rect] = (0, 0, 0, 0)

# The months of `TextManager.__init__`, in its order: English and Italian, full and short.
# Alyvix 4 writes "(7|f|t)eb.", "(m|n|nn)ar." and "apr." twice with the same number; a dict
# keeps the first place of a key, so leaving the second ones out changes nothing.
_MONTHS: Final = {
    "ja(m|n|nn)uar(y|v)": "1",
    "(7|f|t)ebruar(y|v)": "2",
    "(m|n|nn)arch": "3",
    "apr(l|1|i)(l|1|i)": "4",
    "(m|n|nn)a(y|v)": "5",
    "ju(m|n|nn)e": "6",
    "ju(l|1|i)(y|v)": "7",
    "au(g|q)u(5|s)(7|f|t)": "8",
    "(5|s)ep(7|f|t)e(m|n|nn)ber": "9",
    "(o|0)c(7|f|t)(o|0)ber": "10",
    "(m|n|nn)(o|0)(y|v)e(m|n|nn)ber": "11",
    "dece(m|n|nn)ber": "12",
    "ja(m|n|nn).": "1",
    "(7|f|t)eb.": "2",
    "(m|n|nn)ar.": "3",
    "apr.": "4",
    "(m|n|nn)a(y|v).": "5",
    "ju(m|n|nn).": "6",
    "ju(l|1|i).": "7",
    "au(g|q).": "8",
    "(5|s)ep.": "9",
    "(o|0)c(7|f|t).": "10",
    "(m|n|nn)(o|0)(v|y).": "11",
    "dec.": "12",
    "(g|q)e((m|n|nn)(m|n|nn)|m|nn)a(l|1|i)(o|0)": "1",
    "(7|f|t)ebbra(l|1|i)(o|0)": "2",
    "(m|n|nn)arz(o|0)": "3",
    "apr(l|1|i)(l|1|i)e": "4",
    "(m|n|nn)a(g|q)(g|q)(l|1|i)(o|0)": "5",
    "(g|q)(l|1|i)u(g|q)n(o|0)": "6",
    "lu(g|q)(l|1|i)(l|1|i)(o|0)": "7",
    "a(g|q)(o|0)(5|s)(7|f|t)(o|0)": "8",
    "(5|s)e(7|f|t)(7|f|t)e(m|n|nn)bre": "9",
    "(o|0)(7|f|t)(7|f|t)(o|0)bre": "10",
    "(m|n|nn)(o|0)ve(m|n|nn)bre": "11",
    "d(l|1|i)ce(m|n|nn)bre": "12",
    "(g|q)e(m|n|nn).": "1",
    "(m|n|nn)a(g|q).": "5",
    "(g|q)(l|1|i)u.": "6",
    "(l|1|i)u(g|q).": "7",
    "a(g|q)(o|0).": "8",
    "(5|s)e(7|f|t).": "9",
    "(o|0)(7|f|t)(7|f|t).": "10",
    "(m|n|nn)(o|0)(y|v).": "11",
    "d(l|1|i)c.": "12",
}


@dataclass(frozen=True)
class Reading:
    """What Alyvix 4 gives for a text component (its `Result`): the place, the text that was
    read, the extracted text, and whether a logic or a map accepted the text."""

    place: Rect
    scraped_text: str
    extract_text: str | None = None
    check: bool = False

    @property
    def found(self) -> bool:
        """`EngineManager.worker` keeps a text sub that has an extracted text. A reading
        without a map has none and is always kept: only it has `check` without one."""
        return self.extract_text is not None or self.check


@cache
def language(name: str = DEFAULT_LANGUAGE) -> Language:
    """The language data of the package, by its Tesseract name (`eng`). The same object for
    every call: a thread keeps its engine only while it reads with the same data.

    Raises `LookupError` for a language that the package does not have."""
    if _LANGUAGE_NAME.fullmatch(name) is None:
        raise LookupError(name)
    data = resources.files(__name__).joinpath("tessdata", f"{name}.traineddata")
    if not data.is_file():
        raise LookupError(name)
    return Language(name, data.read_bytes())


def _symbol(word: Word) -> str:
    # `TextManager._find_sub`: the long dash of a word becomes a minus.
    return word.text.replace("—", "-")


def scraped_text(words: Sequence[Word]) -> str:
    """The text of `TextManager._find_sub`: every word after a space, without the spaces at
    the ends."""
    text = ""
    for word in words:
        text += " " + _symbol(word)
    return text.strip()


def find(pattern: str, area: Rect | None, words: Sequence[Word]) -> Reading:
    """`TextManager._find_sub` with a pattern: the first word where `pattern` matches the
    words read so far, with the matched text as the extracted text. Not found: the place
    (0, 0, 0, 0) and no extracted text.

    Raises `re.error` for a pattern that is not valid."""
    if area is None:
        # Alyvix 4 cannot enlarge an empty area and gives an empty reading.
        return Reading(_NOWHERE, "")
    offset_x, offset_y = area[0], area[1]
    found: list[tuple[Rect, str]] = []
    text = ""
    text_for_finder = ""
    text_list: list[tuple[Word, str]] = []
    for word in words:
        symbol = _symbol(word)
        text_list.append((word, symbol))
        text += " " + symbol
        text_for_finder += " " + symbol
        result = re.search(pattern, text_for_finder, _FLAGS)
        if result is None:
            continue
        text_for_result = ""
        for box, box_symbol in reversed(text_list):
            text_for_result = box_symbol + " " + text_for_result
            # `TextManager._find_sub` puts ".*" after the text, not after the pattern.
            if re.match(".*" + pattern, text_for_result + ".*", _FLAGS) is not None:
                text_list = []
                text_for_finder = ""
                # The place is the first word of the match alone, not all its words.
                left, top = offset_x + box.left, offset_y + box.top
                width, height = box.right - box.left, box.bottom - box.top
                found.append(((left, top, width, height), result.group(0)))
                break
    # Alyvix 4 goes on after the first match, but keeps only the first one.
    if found:
        return Reading(found[0][0], text.strip(), found[0][1])
    return Reading(_NOWHERE, text.strip())


def read(region: Rect, area: Rect | None, words: Sequence[Word]) -> Reading:
    """`TextManager._find_sub` without a pattern: the text of the words and the rectangle
    around them, not yet accepted by anything."""
    if area is None:
        # Alyvix 4 cannot enlarge an empty area and gives an empty reading.
        return Reading(_NOWHERE, "")
    text = scraped_text(words)
    if not words:
        return Reading(_NOWHERE, text)
    region_x, region_y, region_width, region_height = region
    x1 = 999999999
    y1 = 999999999
    x2 = 0
    y2 = 0
    for word in words:
        # `TextManager._find_sub` leaves out a word that reaches the corner of the region: it
        # compares the word, in the pixels of the area, with the region on the screenshot.
        if (
            word.right + 5 > region_width
            and word.bottom + 5 > region_height
            and word.left - 5 < region_x
            and word.top - 5 < region_y
        ):
            continue
        x1 = min(x1, word.left)
        y1 = min(y1, word.top)
        x2 = max(x2, word.right)
        y2 = max(y2, word.bottom)
    # When every word is left out, Alyvix 4 gives this odd place with a negative size.
    return Reading((area[0] + x1, area[1] + y1, x2 - x1, y2 - y1), text)


def scrape(
    region: Rect,
    area: Rect | None,
    words: Sequence[Word],
    map_dict: Mapping[str, str] | None = None,
    logic: str | None = None,
    now: Clock = datetime.datetime.now,
) -> Reading:
    """`TextManager.scrape`: the text of the words, with the rectangle around them, decided
    by a map (`map_dict`: the key that is most like the text gives the extracted text), by a
    logic (`number_more_than_zero`, `date_last_hour`, `date_last_day`, `date_last_week`,
    `date_last_month`), or by neither (always accepted). `now` is the clock of the date
    logics.

    Raises `re.error` when a map key or the text makes a pattern that is not valid,
    `ValueError` for a date that does not exist and for a logic that is not known: Alyvix 4
    stops on them too."""
    reading = read(region, area, words)
    text = reading.scraped_text
    if map_dict is not None:
        if text == "":
            return reading
        keys: list[str] = []
        for key in map_dict:
            if len(text) >= len(key):
                regexp = build_regexp(key)
                result = re.match(".*" + regexp + ".*", text.replace(" ", ".*"), _FLAGS)
            else:
                regexp = build_regexp(text.replace(" ", ".*"))
                result = re.match(".*" + regexp + ".*", key, _FLAGS)
            if result is not None:
                keys.append(key)
        scored: list[tuple[str, float]] = []
        for key in keys:
            score = 0.2
            best_match = difflib.get_close_matches(text, [key], 1, 0.2)
            if len(best_match) > 0:
                score = difflib.SequenceMatcher(None, text, best_match[0]).ratio()
            diff_len = abs(len(text) - len(key))
            scored.append((key, score - (diff_len / 1000000000000)))
        scored = sorted(scored, key=lambda item: item[1], reverse=True)
        if scored:
            return replace(reading, extract_text=map_dict[scored[0][0]], check=True)
        return reading
    if logic is None:
        return replace(reading, check=True)
    if "date" in logic:
        if text == "":
            return reading
        date_time = date_of(text, now)
        if date_time is None:
            return reading
        extract_text = date_time.strftime("%Y%m%d%H%M%S")
        date_now = now()
        # `TextManager.scrape`: a time of midnight becomes the time of now, after the
        # extracted text was written.
        if date_time.hour == 0 and date_time.minute == 0 and date_time.second == 0:
            date_time = date_time.replace(
                hour=date_now.hour,
                minute=date_now.minute,
                second=date_now.second,
                microsecond=date_now.microsecond,
            )
        since = {
            "date_last_hour": datetime.timedelta(hours=1),
            "date_last_day": datetime.timedelta(days=1),
            "date_last_week": datetime.timedelta(days=7),
            "date_last_month": datetime.timedelta(days=31),
        }.get(logic)
        if since is not None and date_time >= date_now - since:
            return replace(reading, extract_text=extract_text, check=True)
        return reading
    if "number" in logic:
        if text == "":
            return reading
        number = number_of(text)
        if (
            number is not None
            and logic == "number_more_than_zero"
            and int(number.replace(" ", "")) > 0
        ):
            return replace(reading, extract_text=number, check=True)
        return reading
    # Alyvix 4 stops on a logic it does not know.
    raise ValueError(f"unknown logic: {logic}")


def number_of(text: str) -> str | None:
    """The first whole number of a text, as the number logic of `TextManager.scrape` finds
    it: a minus may be followed by spaces, which stay in the result."""
    result = re.search(r"(-[ ]{0,}\d+|\d+)", text)
    return None if result is None else result.group(0)


def date_of(text: str, now: Clock = datetime.datetime.now) -> datetime.datetime | None:
    """The date and time in a text, as the date logics of `TextManager.scrape` read them:
    the text in lower case with single spaces; a date without a time is at midnight, a time
    without a date is today (the microseconds of now stay). None: neither was found.

    Raises `ValueError` for a date or a time that does not exist, as Alyvix 4 does."""
    one_space = re.sub(r"\s+", " ", text.lower()).strip()
    date = get_date_str(one_space)
    hour = get_hour_str(one_space)
    if date[0] != "" and hour[0] != "":
        return datetime.datetime.strptime(date[0] + " " + hour[0], date[1] + " " + hour[1])
    if date[0] != "":
        return datetime.datetime.strptime(date[0], date[1])
    if hour[0] != "":
        date_time = datetime.datetime.strptime(hour[0], hour[1])
        return now().replace(hour=date_time.hour, minute=date_time.minute, second=date_time.second)
    return None


def time_of(text: str) -> datetime.time | None:
    """The time in a text, read as the date logics of `TextManager.scrape` read it. None:
    there is none.

    Raises `ValueError` for a time that does not exist."""
    hour = get_hour_str(re.sub(r"\s+", " ", text.lower()).strip())
    if hour[0] == "":
        return None
    return datetime.datetime.strptime(hour[0], hour[1]).time()


def settings_problem(mode: str, pattern: str | None, extract: str | None) -> tuple[str, str] | None:
    """What makes the text settings of a vision node unusable, as a stable code and a message
    for the user; None when they can be used."""
    if mode not in MODES:
        return "text_mode_invalid", "The mode of a text must be read, check or extract."
    if mode == "extract" and extract not in EXTRACTS:
        return (
            "extract_missing",
            "A text in the mode extract needs what to extract: number, date, time or "
            "pattern_group.",
        )
    needs_pattern = mode == "check" or (mode == "extract" and extract == "pattern_group")
    if needs_pattern and not pattern:
        return "pattern_missing", "This text needs a pattern to look for."
    if pattern:
        try:
            re.compile(pattern)
        except re.error:
            return "pattern_invalid", "The pattern of the text is not a valid regular expression."
    return None


def build_regexp(string: str) -> str:
    """`TextManager._build_regexp`: a pattern that also takes the letters and digits that the
    reading confuses with each other."""
    regexp = ""
    for char in string:
        if char in ["a", "4"]:
            regexp += "[a4]"
        elif char in ["b", "h", "6", "g", "8"]:
            regexp += "[bh6g8]"
        elif char in ["d", "o", "0"]:
            regexp += "[do0]"
        elif char in ["e", "3"]:
            regexp += "[e3]"
        elif char in ["f", "t", "7"]:
            regexp += "[ft7]"
        elif char in ["i", "l", "1", "|"]:
            regexp += "[il1|]"
        elif char in ["s", "5"]:
            regexp += "[s5]"
        elif char in ["z", "2", "k"]:
            # Alyvix 4 also accepts l and 1 here, though it does not map them to this class.
            regexp += "[z2l1k]"
        else:
            regexp += char
    return regexp


def _build_month_regexp() -> str:
    """`TextManager._build_month_regexp`: any month, with its dots taken as dots."""
    regexp = "("
    for month in _MONTHS:
        regexp += month.replace(".", r"\.") + "|"
    regexp = regexp[:-1]
    regexp += ")"
    return regexp


def _char_to_number(string: str) -> str:
    """`TextManager._char_to_number`: the letters that the reading confuses with digits."""
    return (
        string.replace("z", "2")
        .replace("s", "5")
        .replace("o", "0")
        .replace("i", "1")
        .replace("l", "1")
        .replace("f", "7")
        .replace("t", "7")
    )


def _get_char_as_number() -> str:
    """`TextManager._get_char_as_number`: a digit, or a letter that may be read for one. The
    `b` and `e` it takes are not turned into digits by `_char_to_number`."""
    return "([0-9]|b|[li]|z|o|e|t|s)"


def get_hour_str(hour_str: str) -> tuple[str, str]:
    """`TextManager._get_hour_str`: the time in a text and its `strptime` format; two empty
    texts when there is none."""
    reg_number = _get_char_as_number()

    hour = re.search(
        "(" + reg_number + "{2}:" + reg_number + "{2}:" + reg_number + "{2}.*(pm|am))",
        hour_str,
        re.IGNORECASE,
    )
    if hour is not None:
        return (_char_to_number(hour.group(0).replace(" ", "")), "%I:%M:%S%p")

    # Alyvix 4 takes a dot before the seconds here, but its format wants a colon.
    hour = re.search(
        "(" + reg_number + "{2}:" + reg_number + "{2}\\." + reg_number + "{2}.*(pm|am))",
        hour_str,
        re.IGNORECASE,
    )
    if hour is not None:
        return (_char_to_number(hour.group(0).replace(" ", "")), "%I:%M:%S%p")

    # europe date
    hour = re.search(
        "(" + reg_number + "{2}:" + reg_number + "{2}:" + reg_number + "{2})", hour_str
    )
    if hour is not None:
        return (_char_to_number(hour.group(0)), "%H:%M:%S")

    hour = re.search("(" + reg_number + "{2}:" + reg_number + "{2})", hour_str)
    if hour is not None:
        return (_char_to_number(hour.group(0)), "%H:%M")

    # Never reached in Alyvix 4: the pattern above already takes its first five characters.
    hour = re.search(
        "(" + reg_number + "{2}:" + reg_number + "{2}." + reg_number + "{2})", hour_str
    )
    if hour is not None:
        return (_char_to_number(hour.group(0)), "%H:%M:%S")

    hour = re.search("(" + reg_number + "{6})", hour_str)
    if hour is not None:
        return (_char_to_number(hour.group(0)), "%H%M%S")

    return ("", "")


def _month_number(month: str) -> str:
    """The number of the first month of the table whose pattern is found in `month`. Alyvix 4
    calls this only for a text that the month pattern took, so one is always found."""
    for month_reg, number in _MONTHS.items():
        if re.search(month_reg, month) is not None:
            return number
    raise ValueError(f"no month in {month!r}")


def get_date_str(date_str: str) -> tuple[str, str]:
    """`TextManager._get_date_str`: the date in a text and its `strptime` format; two empty
    texts when there is none."""
    reg_number = _get_char_as_number()

    # europe date
    date = re.search(
        "(" + reg_number + "{2}/" + reg_number + "{2}/" + reg_number + "{4})", date_str
    )
    if date is not None:
        return (_char_to_number(date.group(0)), "%d/%m/%Y")

    month_reg = _build_month_regexp()

    # date with extended month eu/us
    date = re.search("(" + reg_number + "{1,2} " + month_reg + " " + reg_number + "{4})", date_str)
    if date is not None:
        arr = date.group(0).split(" ")
        day = _char_to_number(arr[0])
        year = _char_to_number(arr[2])
        return (day + " " + _month_number(arr[1]) + " " + year, "%d %m %Y")

    # date with extended month us
    date = re.search("(" + month_reg + " " + reg_number + "{1,2}, " + reg_number + "{4})", date_str)
    if date is not None:
        arr = date.group(0).split(" ")
        day = _char_to_number(arr[1].replace(",", ""))
        year = _char_to_number(arr[2])
        return (_month_number(arr[0]) + " " + day + ", " + year, "%m %d, %Y")

    # american date
    date = re.search(
        "(" + reg_number + "{4}/" + reg_number + "{2}/" + reg_number + "{2})", date_str
    )
    if date is not None:
        return (_char_to_number(date.group(0)), "%Y/%m/%d")

    date = re.search("(" + reg_number + "{8})", date_str)
    if date is not None:
        return (_char_to_number(date.group(0)), "%Y%m%d")

    return ("", "")
