# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The vision of `alyvix.cv` and the text logic of `alyvix.ocr` against the golden corpus.

The corpus (`tools/golden/corpus`) holds screenshots, definitions in the object format of
Alyvix 4 and what Alyvix 4 found for every definition on every screenshot (`expected.json`).
Here every definition is searched on every screenshot through `alyvix.cv.search.find_object`,
with the text subs decided by `alyvix.ocr`, and compared with all that Alyvix 4 kept: whether
the object appeared, every place of the main of each group, the place of each sub by its
`index_in_group`, for a text sub the text it read, the extracted text and `check`, and the
records `text` and `extract` of an object that appeared.

The definitions are turned into the searches of `alyvix.cv` here, as the Rust golden test of
`alyvix-vision` does it: Alyvix 4 cuts a template out of the screenshot its object was drawn
on, at the place of the selection.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from alyvix import ocr
from alyvix._native import ImageSearch, RectangleSearch, Screenshot
from alyvix.cv.search import (
    Group,
    ObjectFound,
    Search,
    Sub,
    Text,
    TextRule,
    find_object,
    screenshot,
)
from alyvix.ocr import Reading, Rect

PUBLIC_CORPUS = Path(__file__).resolve().parents[1] / "tools" / "golden" / "corpus"
# The date logics read the clock: a corpus with dates must be compared at a fixed time.
FROZEN_NOW = datetime(2026, 12, 8, 12, 0, 0)


@dataclass(frozen=True)
class _Definition:
    """A group of a definition as the comparison needs it: its number in Alyvix 4 (empty
    groups count too) and each sub with its `index_in_group` (the drawn subs, from 1)."""

    number: int
    subs: list[tuple[int, dict[str, Any]]]


@dataclass
class _Counts:
    mains: int = 0
    subs: int = 0
    readings: int = 0
    objects: int = 0
    objects_with_text: int = 0
    records: int = 0
    differences: list[str] = field(default_factory=list)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _place(found: dict[str, Any]) -> Rect:
    return (found["x"], found["y"], found["width"], found["height"])


def _search(detection: dict[str, Any], drawn: Rect, drawn_on: Screenshot) -> Search:
    features = detection["features"]
    if detection["type"] == "image":
        template = drawn_on.crop(drawn)
        return ImageSearch(template, features["likelihood"], features["colors"])
    if detection["type"] == "rectangle":
        width, height = features["width"], features["height"]
        return RectangleSearch(width["min"], width["max"], height["min"], height["max"])
    raise AssertionError(f"a component cannot be {detection['type']} here")


def _rule(features: dict[str, Any]) -> TextRule:
    """The text sub of Alyvix 4 as `EngineManager.worker` decides it, with `alyvix.ocr`."""
    if features["type"] == "map":
        # A map other than None needs the maps of the test case: no corpus has one yet.
        assert features["map"] == "None", "the corpus has a map: convert it here"
        return ocr.scrape
    detection = features["detection"]
    if detection == "regex":
        pattern = features["regexp"]
        return lambda region, area, words: ocr.find(pattern, area, words)
    logic = f"{detection}_{features['logic']}"
    return lambda region, area, words: ocr.scrape(
        region, area, words, logic=logic, now=lambda: FROZEN_NOW
    )


def _object(
    definition: dict[str, Any], drawn_on: Screenshot
) -> tuple[list[Group], list[_Definition]]:
    groups: list[Group] = []
    described: list[_Definition] = []
    english = ocr.language()
    for number, group in enumerate(definition["object"]["components"]["groups"]):
        main = group["main"]
        if not main:
            continue
        roi, selection = main["visuals"]["roi"], main["visuals"]["selection"]
        drawn = (
            roi["screen_x"] + selection["roi_dx"],
            roi["screen_y"] + selection["roi_dy"],
            selection["width"],
            selection["height"],
        )
        subs: list[Sub] = []
        about: list[tuple[int, dict[str, Any]]] = []
        for sub in (sub for sub in group["subs"] if sub):
            roi, selection = sub["visuals"]["roi"], sub["visuals"]["selection"]
            region = (roi["main_dx"], roi["main_dy"], roi["width"], roi["height"])
            unlimited = tuple(
                roi[f"unlimited_{side}"] is True for side in ("left", "up", "right", "down")
            )
            detection = sub["detection"]
            if detection["type"] == "text":
                component: Search | Text = Text(_rule(detection["features"]), english)
            else:
                sub_drawn = (
                    drawn[0] + region[0] + selection["roi_dx"],
                    drawn[1] + region[1] + selection["roi_dy"],
                    selection["width"],
                    selection["height"],
                )
                component = _search(detection, sub_drawn, drawn_on)
            subs.append(
                Sub(component, region, (unlimited[0], unlimited[1], unlimited[2], unlimited[3]))
            )
            about.append((len(about) + 1, sub))
        groups.append(Group(_search(main["detection"], drawn, drawn_on), subs))
        described.append(_Definition(number, about))
    return groups, described


def _records(found: ObjectFound, described: list[_Definition]) -> tuple[str, str]:
    """The records `text` and `extract` of `EngineManager.worker`: for each text sub, the
    texts of every place of its main, joined by commas; the subs joined by semicolons. A sub
    read without a map extracts every text it read, the others their first extracted text."""
    texts: list[str] = []
    extracts: list[str] = []
    for mains, about in zip(found.groups, described, strict=True):
        for index, (_, sub) in enumerate(about.subs):
            features = sub["detection"]["features"]
            if sub["detection"]["type"] != "text":
                continue
            plain = features["type"] == "map" and features["map"] == "None"
            text = ""
            extract = ""
            for main in mains:
                reading = main.readings[index]
                assert reading is not None
                text += reading.scraped_text + ","
                if plain:
                    extract += reading.scraped_text + ","
                elif reading.extract_text is not None and extract == "":
                    extract += reading.extract_text + ","
            texts.append(text[:-1])
            extracts.append(extract[:-1])
    return ";".join(texts), ";".join(extracts)


def _compare_reading(
    reading: Reading | None, kept: dict[str, Any], where: str, counts: _Counts
) -> None:
    counts.readings += 1
    if reading is None:
        counts.differences.append(f"{where}: no reading")
        return
    found = (reading.scraped_text, reading.extract_text, reading.check)
    wanted = (kept["scraped_text"], kept["extract_text"], kept["check"])
    if found != wanted:
        counts.differences.append(f"{where}: read {found}, Alyvix 4 kept {wanted}")


def _check(corpus: Path) -> _Counts:
    definitions = _read_json(corpus / "definitions.json")
    expected = _read_json(corpus / "expected.json")
    # "1280*800@100": the scaling is the percentage after the at sign.
    scaling = int(definitions["resolution"].partition("@")[2]) / 100
    screens = {
        path.name: screenshot(path.read_bytes())
        for path in sorted((corpus / "screens").glob("*.png"))
    }
    by_name = {definition["id"]: definition for definition in definitions["definitions"]}
    counts = _Counts()
    objects: dict[str, tuple[list[Group], list[_Definition]]] = {}
    for result in expected["results"]:
        name, screen_name = result["definition"], result["screen"]
        definition = by_name[name]
        if name not in objects:
            objects[name] = _object(definition, screens[definition["screen"]])
        groups, described = objects[name]
        found = find_object(screens[screen_name], groups, scaling)
        where = f"{name} on {screen_name}"

        for mains, about in zip(found.groups, described, strict=True):
            wanted = [match for match in result["matches"] if match["group"] == about.number]
            counts.mains += 1
            places = [main.place for main in mains]
            wanted_places = [_place(match["main"]) for match in wanted]
            if places != wanted_places:
                counts.differences.append(
                    f"{where}, group {about.number}: mains {places}, Alyvix 4 {wanted_places}"
                )
                continue
            for main, match in zip(mains, wanted, strict=True):
                kept_subs = {kept["index_in_group"]: kept for kept in match["subs"]}
                for index, (index_in_group, sub) in enumerate(about.subs):
                    kept = kept_subs.get(index_in_group)
                    place = main.subs[index]
                    wanted_place = None if kept is None else _place(kept)
                    at = f"{where}, group {about.number}, sub {index_in_group} of {main.place}"
                    counts.subs += 1
                    if place != wanted_place:
                        counts.differences.append(f"{at}: {place}, Alyvix 4 {wanted_place}")
                    if kept is not None and sub["detection"]["type"] == "text":
                        _compare_reading(main.readings[index], kept, at, counts)

        has_text = any(
            sub["detection"]["type"] == "text" for about in described for _, sub in about.subs
        )
        if has_text:
            counts.objects_with_text += 1
        else:
            counts.objects += 1
        appeared = found.appeared is not None
        if appeared != result["appeared"]:
            counts.differences.append(
                f"{where}: appeared {appeared}, Alyvix 4 {result['appeared']}"
            )
        elif appeared:
            counts.records += 1
            records = _records(found, described)
            if records != (result["text"], result["extract"]):
                counts.differences.append(
                    f"{where}: records {records}, Alyvix 4 {(result['text'], result['extract'])}"
                )
    return counts


def _assert_same(counts: _Counts) -> None:
    assert not counts.differences, (
        f"{len(counts.differences)} differences from Alyvix 4:\n" + "\n".join(counts.differences)
    )


def test_the_public_corpus_is_found_and_read_as_alyvix_4_does() -> None:
    counts = _check(PUBLIC_CORPUS)

    _assert_same(counts)
    # 68 definitions on 6 screenshots: the mains of 71 groups and the places around them of
    # 107 subs, 47 of them text subs that Alyvix 4 kept a reading of.
    assert counts.mains >= 426, counts
    assert counts.subs >= 107, counts
    assert counts.readings >= 47, counts
    # Every definition on every screenshot: 47 definitions without a text sub, 21 with one;
    # 132 of the 408 objects appeared and have their records.
    assert counts.objects >= 282, counts
    assert counts.objects_with_text >= 126, counts
    assert counts.records >= 132, counts


def test_the_local_corpus_is_found_and_read_as_alyvix_4_does() -> None:
    folder = os.environ.get("ALYVIX_GOLDEN_LOCAL_CORPUS")
    if not folder:
        pytest.skip("ALYVIX_GOLDEN_LOCAL_CORPUS is not set: the local corpus is not compared")

    counts = _check(Path(folder))

    _assert_same(counts)
    assert counts.mains > 0 and counts.objects + counts.objects_with_text > 0, counts
