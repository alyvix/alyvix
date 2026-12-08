# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The vision nodes on pages of a small server, in a real browser, and the checks of a vision
object before a run."""

import base64
import itertools
import json
import logging
import re
import struct
import time
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from code_cases import code_case, run_code
from flows import START, document, graph, node
from specs import FIXTURES, load_json
from web_cases import goto, lit, run, script, step

from alyvix import testcase
from alyvix._native import Archive, Picture
from alyvix.flow import check
from alyvix.session import Run, RunOptions, new_run_id
from alyvix.web import BrowserSettings, WebFailure, WebSession, actions


def _png(width: int, height: int, pixel: Callable[[int, int], tuple[int, int, int]]) -> bytes:
    """A PNG picture, 8 bits for each of red, green and blue (PNG specification, chapter 11)."""
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width)) for y in range(height)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


LOGO = _png(32, 32, lambda x, y: (x * 8, y * 8, (x + y) * 4))
# Never on a page.
ABSENT = _png(32, 32, lambda x, y: (255 - y * 8, 128, x * 8))
TEMPLATES = {"logo.png": LOGO, "absent.png": ABSENT}
HIDDEN = "Vision-Secret-5309"
COVER = b"\xff\x00\xff"

PAGES = {
    "/vision": f"""<title>Vision</title>
        <style>body {{ margin: 0; background: #fff; font-family: Arial, sans-serif; }}</style>
        <img id="logo" src="data:image/png;base64,{base64.b64encode(LOGO).decode()}"
            style="position:absolute;left:100px;top:80px" onclick="document.title = 'clicked'">
        <p style="position:absolute;left:150px;top:74px;margin:0;font-size:28px">
            Order 4521 ready</p>""",
    "/button": """<title>Button</title>
        <style>body { margin: 0; }</style>
        <button style="position:absolute;left:200px;top:100px;width:100px;height:40px"
            onclick="document.title = 'pressed'">Press</button>""",
    "/field": """<title>Field</title>
        <input id="field" style="position:absolute;left:20px;top:20px;width:200px;height:30px">
        <p style="position:absolute;left:20px;top:120px">Sign in</p>""",
}


@pytest.fixture
def vision_session() -> Iterator[WebSession]:
    """A browser whose test case has the templates of this module."""
    made = WebSession(BrowserSettings(), templates=TEMPLATES.get)
    yield made
    made.close()


def _component(
    component_id: str, kind: str, rect: tuple[int, int, int, int], **settings: Any
) -> dict[str, Any]:
    x, y, width, height = rect
    made: dict[str, Any] = {
        "id": component_id,
        "type": kind,
        "rect": {"x": x, "y": y, "width": width, "height": height},
    }
    return made | settings


def _region(x: int, y: int, width: int, height: int) -> dict[str, Any]:
    sides = dict.fromkeys(("left", "up", "right", "down"), False)
    return {"rect": {"x": x, "y": y, "width": width, "height": height}, "unlimited": sides}


def _order(template: str = "logo.png") -> list[dict[str, Any]]:
    """The logo of `/vision` as the main, and the number on its right as a text sub."""
    return [
        _component(
            "logo",
            "image",
            (100, 80, 32, 32),
            image={"template": template, "threshold": 0.9, "colors": True},
        ),
        _component(
            "number",
            "text",
            (150, 74, 240, 36),
            region=_region(140, 64, 330, 56),
            text={"mode": "extract", "language": "eng", "extract": "number"},
        ),
    ]


def _object(node_id: str, components: list[dict[str, Any]], **fields: Any) -> dict[str, Any]:
    return node(node_id, "vision.object", config={"components": components}, **fields)


def test_an_object_appears_and_a_click_at_its_point_changes_the_page(
    vision_session: WebSession, site: str
) -> None:
    done = run(
        vision_session,
        [
            goto(site, "/vision"),
            _object("find", _order()),
            step("click", "vision.click_at"),
            script("title", "document.title"),
        ],
        [
            "find.found => found",
            "find.main_rect => main",
            "find.sub_texts => texts",
            "find.number_text => number",
            "find.number_rect => number_rect",
            "title.result => title",
        ],
        links=["find.main_point => click.point"],
    )

    assert done.result.error_code is None, done.ended()
    found, main, texts, number, number_rect, title = done.seen
    assert (found, main) == (True, {"x": 100, "y": 80, "width": 32, "height": 32})
    assert (texts, number, title) == (["4521"], "4521", "clicked")
    # The place of a number is the rectangle around the words that were read.
    assert isinstance(number_rect, dict) and 140 <= number_rect["x"] < 200
    assert done.span("find")["status"] == "ok"


def test_a_component_gives_its_own_point_or_its_middle(
    vision_session: WebSession, site: str
) -> None:
    components = _order()
    components[0]["point"] = {"dx": 4, "dy": 6}
    done = run(
        vision_session,
        [goto(site, "/vision"), _object("find", components)],
        ["find.main_point => main", "find.number_point => number", "find.number_rect => rect"],
    )

    assert done.result.error_code is None, done.ended()
    main, number, rect = done.seen
    # The main was found at 100, 80.
    assert main == {"x": 104, "y": 86}
    assert isinstance(rect, dict)
    assert number == {"x": rect["x"] + rect["width"] // 2, "y": rect["y"] + rect["height"] // 2}


def test_a_template_is_a_file_name_of_the_test_case_and_nothing_else() -> None:
    # These templates answer to every name: the session must not ask for a path.
    session = WebSession(BrowserSettings(), templates=lambda name: b"picture")
    try:
        assert session.template("logo.png") == b"picture"
        for name in ("", ".", "..", "../logo.png", "folder/logo.png"):
            with pytest.raises(WebFailure) as raised:
                session.template(name)
            assert raised.value.code == "template_not_found", name
        assert not session.started
    finally:
        session.close()


def test_an_object_that_never_appears_fails_at_the_time_limit(
    vision_session: WebSession, site: str
) -> None:
    started = time.monotonic()
    done = run(
        vision_session,
        [goto(site, "/vision"), _object("find", _order("absent.png"), timeout_ms=1500)],
    )
    took = time.monotonic() - started

    status, code, message = done.failure("find")
    assert (status, code) == ("timed_out", "vision_not_found")
    # The time left once the templates and the language are loaded.
    assert re.fullmatch(r"The object was not on the page within 1\.[3-5] seconds\.", message)
    assert 1.5 <= took < 15


def test_a_given_picture_is_searched_once(vision_session: WebSession, site: str) -> None:
    done = run(
        vision_session,
        [
            goto(site, "/vision"),
            step("shot", "web.screenshot"),
            _object("absent", _order("absent.png")),
            # The template is a smooth gradient: a lower threshold also takes the rows around it.
            step("image", "vision.find_image", template=lit(LOGO), threshold=0.99),
            step(
                "text",
                "vision.read_text",
                region=lit({"x": 140, "y": 64, "width": 330, "height": 56}),
            ),
        ],
        [
            "absent.found => absent",
            "image.rects => rects",
            "text.text => text",
            "text.matched => matched",
        ],
        links=[
            "shot.image => absent.image",
            "shot.image => image.image",
            "shot.image => text.image",
        ],
    )

    assert done.result.error_code is None, done.ended()
    absent, rects, text, matched = done.seen
    assert absent is False
    assert rects == [{"x": 100, "y": 80, "width": 32, "height": 32}]
    assert (text, matched) == ("Order 4521 ready", True)


@pytest.mark.parametrize("detection", ["disappear", "appear_disappear"])
def test_the_detections_of_a_later_task_are_refused(
    vision_session: WebSession, site: str, detection: str
) -> None:
    done = run(
        vision_session,
        [_object("find", _order(), inputs={"detection": detection})],
    )
    assert done.failure("find") == (
        "failed",
        "detection_not_available",
        f"The detection '{detection}' is not available yet: use the detection appear.",
    )
    assert not vision_session.started


def test_a_point_of_the_picture_is_a_point_of_the_device(site: str) -> None:
    # Two pixels of the picture for each CSS pixel: the button at 200, 100 (CSS) is at 400,
    # 200 in the picture.
    session = WebSession(BrowserSettings(width=400, height=200, device_scale_factor=2.0))
    try:
        session.page.goto(site + "/button")
        picture = Picture.from_png(actions.page_picture(session, timeout_ms=5000))
        assert (picture.width, picture.height) == (800, 400)
        done = run(
            session,
            [
                step(
                    "click",
                    "vision.click_at",
                    rect=lit({"x": 400, "y": 200, "width": 200, "height": 80}),
                ),
                script("title", "document.title"),
            ],
            ["title.result => title"],
        )
        assert done.seen == ["pressed"]
    finally:
        session.close()


def _covered(png: bytes) -> bool:
    """True when the field of `/field` is all of the colour of a cover, and a place outside
    it is not."""
    picture = Picture.from_png(png)
    pixels, width = picture.pixels, picture.width

    def at(x: int, y: int) -> bytes:
        start = (y * width + x) * 3
        return pixels[start : start + 3]

    inside = {at(x, y) for y in range(25, 46) for x in range(25, 216)}
    return inside == {COVER} and at(350, 150) != COVER


def test_a_secret_typed_by_type_keys_leaves_the_run_nowhere(
    site: str, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    pictures: list[bytes] = []
    take = WebSession.screenshot

    def keep_picture(session: WebSession, *args: Any, **kwargs: Any) -> bytes:
        pictures.append(take(session, *args, **kwargs))
        return pictures[-1]

    monkeypatch.setattr(WebSession, "screenshot", keep_picture)
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    logic["settings"]["browser"]["viewport"] = {"width": 400, "height": 200}
    logic["parameters"] = [{"name": "password", "type": "secret"}]
    steps = [
        START,
        node("open", "web.goto", inputs={"url": site + "/field"}),
        node(
            "focus",
            "web.focus",
            inputs={"locator": {"value": {"strategy": "css", "value": "#field"}}},
        ),
        node("keys", "vision.type_keys", inputs={"text": {"param": "password"}, "key": "Tab"}),
        node("shot", "web.screenshot"),
        node("stop", "flow.fail", inputs={"code": "login_failed", "message": "Stopped."}),
    ]
    logic["graphs"]["main"] = graph(
        steps, [f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(steps)]
    )
    events: list[tuple[str, dict[str, Any]]] = []
    options = RunOptions(testcase_name="keys", secrets={"password": HIDDEN}, report_dir=tmp_path)
    outcome = Run(
        testcase.new(logic), options, new_run_id(), lambda *event: events.append(event)
    ).execute()

    assert (outcome.exit, outcome.error_code) == ("failed", "login_failed")
    assert outcome.report_path is not None
    archive = Archive.read(outcome.report_path.read_bytes())
    for entry in archive.paths():
        assert HIDDEN.encode() not in (archive.get(entry) or b""), entry
    assert HIDDEN not in json.dumps(events)
    assert HIDDEN not in caplog.text
    # The picture after the keys covers the field that got them.
    assert _covered(pictures[-1])


# Checks before a run -------------------------------------------------------------------------


def _issues(components: list[dict[str, Any]], templates: frozenset[str] | None = None) -> list[str]:
    logic = document(graph([START, _object("find", components)], ["start.then -> find"]))
    return [issue.code for issue in check(logic, None, templates)]


def test_a_vision_object_with_a_text_main_is_refused() -> None:
    text_main = [
        _component("title", "text", (0, 0, 40, 20), text={"mode": "read", "language": "eng"}),
        *_order()[:1],
    ]
    text_main[1]["region"] = _region(0, 0, 200, 200)
    assert _issues(text_main) == ["text_main"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda sub: sub.pop("region"), "region_missing"),
        (lambda sub: sub.pop("text"), "component_settings_missing"),
        (
            lambda sub: sub.update(image={"template": "logo.png", "threshold": 1, "colors": True}),
            "component_settings_invalid",
        ),
        (lambda sub: sub["text"].update(mode="check"), "pattern_missing"),
        (lambda sub: sub["text"].update(mode="check", pattern="("), "pattern_invalid"),
        (lambda sub: sub["text"].pop("extract"), "extract_missing"),
        (lambda sub: sub.update(id="logo"), "component_twice"),
    ],
)
def test_a_vision_object_that_cannot_run_is_refused(
    change: Callable[[dict[str, Any]], object], code: str
) -> None:
    components = _order()
    assert _issues(components, frozenset(TEMPLATES)) == []
    change(components[1])
    assert _issues(components) == [code]


def test_a_template_must_be_one_of_the_test_case() -> None:
    assert _issues(_order(), frozenset(TEMPLATES)) == []
    assert _issues(_order(), frozenset({"other.png"})) == ["template_missing"]
    # Without the archive, the templates are not looked for.
    assert _issues(_order()) == []


# The functions of alyvix.cv in a code node --------------------------------------------------


def test_the_code_of_a_code_node_finds_reads_and_clicks(site: str) -> None:
    source = f"""
from alyvix import cv, web

web.goto({site + "/vision"!r})
main = cv.find_object({_order()!r})
assert main.place == (100, 80, 32, 32) and main.readings[0].extract_text == "4521"
cv.click_at(rect=main.place)
assert web.evaluate("document.title") == "clicked"
reading = cv.read_text(region=(140, 64, 330, 56), mode="extract", extract="number")
assert reading.extract_text == "4521"
"""
    case = code_case([node("n1", "code.script")], {"code/n1.py": source})
    case.archive.insert(testcase.TEMPLATE_FOLDER + "logo.png", LOGO)

    done = run_code(case)

    assert done.outcome.exit == "ok", done.outcome.error_message
    steps = [name for name, status, _ in done.details() if status == "ok"]
    assert steps[1:] == ["find object", "click at", "evaluate", "read text"]
