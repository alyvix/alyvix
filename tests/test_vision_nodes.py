# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The vision nodes on pages of a small server, in a real browser, the time at which a page
shows what a search looks for, and the checks of a vision object before a run."""

import base64
import itertools
import json
import logging
import re
import struct
import sys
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

from alyvix import report, testcase
from alyvix._native import Archive, ImageSearch, Picture, Screenshot
from alyvix.cv import VisionFailure, VisionNotFound
from alyvix.cv import page as cv_page
from alyvix.cv import search as cv_search
from alyvix.flow import check
from alyvix.session import Run, RunOptions, new_run_id
from alyvix.web import BrowserSettings, Recording, WebFailure, WebSession, actions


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
    # `window.flash(shown, hidden)` shows the logo after `shown` milliseconds and hides it
    # after `hidden` (0: it stays). `window.times` gets the time of the page, in milliseconds
    # since the epoch, at the start of the frame after the one that painted each change, and
    # as `<name>Changed` the time of the change itself.
    "/flash": f"""<title>Flash</title>
        <style>body {{ margin: 0; background: #fff; }}
            #dot {{ position: absolute; left: 400px; top: 300px; width: 20px; height: 20px;
                background: #00f; }}</style>
        <img id="logo" src="data:image/png;base64,{base64.b64encode(LOGO).decode()}"
            style="position:absolute;left:100px;top:80px;visibility:hidden">
        <div id="dot"></div>
        <script>
        const now = () => performance.timeOrigin + performance.now();
        window.times = {{}};
        const painted = name => {{
            window.times[name + 'Changed'] = now();
            requestAnimationFrame(
                () => requestAnimationFrame(() => {{ window.times[name] = now(); }}));
        }};
        window.flash = (shown, hidden) => {{
            const logo = document.getElementById('logo');
            window.times.told = now();
            setTimeout(() => {{ logo.style.visibility = 'visible'; painted('shown'); }}, shown);
            if (hidden) {{
                setTimeout(
                    () => {{ logo.style.visibility = 'hidden'; painted('hidden'); }}, hidden);
            }}
        }};
        // Changes the picture of the page at every frame.
        window.move = () => {{
            const dot = document.getElementById('dot');
            let left = 400;
            setInterval(
                () => {{ left = 400 + (left - 393) % 300; dot.style.left = left + 'px'; }}, 16);
        }};
        </script>""",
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
            "find.main_area => main",
            "find.sub_scraped => texts",
            "find.number_scraped => scraped",
            "find.number_extracted => number",
            "find.number_area => number_area",
            "title.result => title",
        ],
        links=["find.main_point => click.point"],
    )

    assert done.result.error_code is None, done.ended()
    found, main, texts, scraped, number, number_area, title = done.seen
    assert (found, main) == (True, {"x": 100, "y": 80, "width": 32, "height": 32})
    # The text that was read is whole; the value taken from it has an output of its own.
    assert isinstance(scraped, str) and "4521" in scraped and scraped != "4521"
    assert (texts, number, title) == ([scraped], "4521", "clicked")
    # The place of a number is the rectangle around the words that were read.
    assert isinstance(number_area, dict) and 140 <= number_area["x"] < 200
    assert done.span("find")["status"] == "ok"


def test_a_component_gives_its_own_point_or_its_middle(
    vision_session: WebSession, site: str
) -> None:
    components = _order()
    components[0]["point"] = {"dx": 4, "dy": 6}
    done = run(
        vision_session,
        [goto(site, "/vision"), _object("find", components)],
        ["find.main_point => main", "find.number_point => number", "find.number_area => rect"],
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
    # Each search ended well: the report says what it found.
    found = [done.span(name)["attributes"]["found"] for name in ("absent", "image", "text")]
    assert found == [False, True, True]


def test_the_report_has_the_best_score_of_each_search_also_when_nothing_was_found(
    site: str, tmp_path: Path
) -> None:
    logo = _component(
        "logo",
        "image",
        (100, 80, 32, 32),
        image={"template": "logo.png", "threshold": 0.9, "colors": True},
    )

    def sub(template: str) -> dict[str, Any]:
        """An image sub in a region around the logo."""
        return _component(
            "sub",
            "image",
            (100, 80, 32, 32),
            region=_region(90, 70, 52, 52),
            image={"template": template, "threshold": 0.9, "colors": True},
        )

    late = {"timeout_ms": 500, "on_failure": "continue"}
    steps = [
        START,
        node("open", "web.goto", inputs={"url": site + "/vision"}),
        node(
            "shot",
            "web.screenshot",
            inputs={
                "scope": "element",
                "locator": {"value": {"strategy": "css", "value": "#logo"}},
            },
        ),
        node("image_found", "vision.find_image", inputs={"threshold": 0.9}),
        # The logo is not in this region of the page.
        node(
            "image_absent",
            "vision.find_image",
            inputs={
                "threshold": 0.9,
                "region": {"value": {"x": 600, "y": 300, "width": 200, "height": 200}},
            },
            **late,
        ),
        _object("object_found", [logo, sub("logo.png")]),
        _object("object_absent", [logo, sub("absent.png")], **late),
    ]
    edges = [f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(steps)]
    logic = document(
        graph(
            steps,
            [*edges, "shot.image => image_found.template", "shot.image => image_absent.template"],
        )
    )
    case = testcase.new(logic)
    for name, png in TEMPLATES.items():
        case.archive.insert(testcase.TEMPLATE_FOLDER + name, png)
    outcome = Run(
        case, RunOptions(testcase_name="scores", report_dir=tmp_path), new_run_id()
    ).execute()

    assert outcome.report_path is not None
    spans = {
        span["ref"]["node"]: span
        for span in report.read(outcome.report_path).spans
        if span["kind"] == "node"
    }

    def scores(node_id: str) -> dict[str, Any]:
        attributes: dict[str, Any] = spans[node_id].get("attributes", {})
        return {name: value for name, value in attributes.items() if name != "accuracy_ms"}

    assert spans["image_found"]["status"] == "ok"
    assert scores("image_found") == {
        "found": True,
        "score": pytest.approx(1, abs=0.001),
        "threshold": 0.9,
    }
    assert spans["image_absent"]["status"] == "timed_out"
    under = scores("image_absent")
    assert under["threshold"] == 0.9 and 0 <= under["score"] < 0.9, under
    assert spans["object_found"]["status"] == "ok"
    assert scores("object_found") == {
        "found": True,
        "score_logo": pytest.approx(1, abs=0.001),
        "score_sub": pytest.approx(1, abs=0.001),
    }
    assert spans["object_absent"]["status"] == "timed_out"
    absent = scores("object_absent")
    assert absent["score_logo"] == pytest.approx(1, abs=0.001), absent
    assert 0 <= absent["score_sub"] < 0.9, absent


# The time of a change ----------------------------------------------------------------------

# One frame of the screencast of Chromium, and the step of the clock of the program.
FRAME_MS = 1000 / 60 + cv_page._CLOCK_MS


def _logo_on(session: WebSession) -> Callable[[Screenshot], object]:
    """The search of the logo of `/flash`, alone."""
    group = cv_search.object_of(_order()[:1], session.template)
    return lambda screen: cv_search.find_object(screen, [group]).appeared


def _page_time(session: WebSession, name: str) -> float:
    session.page.wait_for_function(f"window.times.{name}")
    found: float = session.page.evaluate(f"window.times.{name}")
    return found


@pytest.mark.parametrize("moving", [False, True])
def test_the_time_of_a_change_is_the_time_of_the_frame_that_shows_it(
    vision_session: WebSession, site: str, moving: bool
) -> None:
    # A loaded machine may get the frame of the change too late once: then the time is as
    # exact as two pictures taken one after the other, which is not what is tried here.
    for _ in range(6):
        vision_session.page.goto(site + "/flash")
        if moving:
            vision_session.page.evaluate("window.move()")
        vision_session.page.evaluate("window.flash(400, 0)")
        seen = cv_page.watch(
            vision_session,
            _logo_on(vision_session),
            "The logo",
            limit_ms=10_000,
            pause=lambda: None,
        )
        if seen.accuracy_ms == pytest.approx(FRAME_MS):
            break

    # The page notes the time of the change, and again one frame after the paint: the frame
    # of the screencast has the time of the paint, which is between the two. A slow machine
    # sends that frame a few frames late.
    changed = _page_time(vision_session, "shownChanged")
    assert changed - 20 <= seen.at_ms <= _page_time(vision_session, "shown") + 100
    # Only a frame gives this accuracy: pictures taken one after the other give half of
    # the time between two of them.
    assert seen.accuracy_ms == pytest.approx(FRAME_MS)


def test_a_thing_that_is_there_from_the_start_took_no_time(
    vision_session: WebSession, site: str
) -> None:
    vision_session.page.goto(site + "/vision")
    began_ms = cv_page.now_ms()

    seen = cv_page.watch(
        vision_session, _logo_on(vision_session), "The logo", limit_ms=10_000, pause=lambda: None
    )

    # The time of the first frame: on a loaded machine it comes some frames after the question.
    assert 0 <= seen.at_ms - began_ms < 200


def test_a_page_with_two_pixels_for_each_css_pixel_is_timed_by_its_pictures(site: str) -> None:
    # The frames of the screencast are then smaller than a picture and cannot be searched.
    session = WebSession(BrowserSettings(width=640, height=400, device_scale_factor=2.0))
    try:
        session.page.goto(site + "/flash")
        session.page.evaluate("window.flash(0, 0)")
        _page_time(session, "shown")
        shown = cv_search.screenshot(actions.page_picture(session, timeout_ms=5000))
        logo = ImageSearch(shown.crop((200, 160, 64, 64)), 0.9, True)
        # Where the frames have the size of a picture after all (macOS), a loaded machine may
        # get the frame of the change too late once, as in the test above.
        for _ in range(6):
            session.page.goto(site + "/flash")
            session.page.evaluate("window.flash(300, 0)")
            seen = cv_page.watch(
                session,
                lambda screen: cv_search.find_image(screen, logo)[0] or None,
                "The logo",
                limit_ms=10_000,
                pause=lambda: None,
            )
            late_ms = abs(seen.at_ms - _page_time(session, "shown"))
            if late_ms < 2 * seen.accuracy_ms + 300:
                break

        # The logo is twice as large in the picture as on the page.
        assert seen.found[0][0][2:] == (64, 64)
        # Near the moment the page drew the logo; a slow machine shows it a few frames later.
        assert late_ms < 2 * seen.accuracy_ms + 300
    finally:
        session.close()


def test_a_still_page_is_looked_at_only_now_and_then(
    vision_session: WebSession, site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pictures = 0
    take = WebSession.screenshot

    def count(session: WebSession, *args: Any, **kwargs: Any) -> bytes:
        nonlocal pictures
        pictures += 1
        return take(session, *args, **kwargs)

    monkeypatch.setattr(WebSession, "screenshot", count)
    vision_session.page.goto(site + "/flash")

    with pytest.raises(VisionNotFound):
        cv_page.watch(
            vision_session, _logo_on(vision_session), "The logo", limit_ms=2000, pause=lambda: None
        )

    # One picture at the start, then one every half second while no frame comes.
    assert 3 <= pictures <= 8


def test_a_frame_is_decoded_with_its_colours(vision_session: WebSession, site: str) -> None:
    vision_session.page.goto(site + "/vision")
    frame = Screenshot.from_jpeg(vision_session.page.screenshot(type="jpeg", quality=90))

    assert (frame.width, frame.height) == (1280, 720)
    # The logo is found only with its colours in the right order.
    found = _logo_on(vision_session)(frame)
    assert found is not None


def test_the_video_of_the_run_goes_on_after_the_frames(site: str, tmp_path: Path) -> None:
    def filmed(folder: Path, after_ms: int) -> int:
        folder.mkdir()
        session = WebSession(BrowserSettings(width=640, height=400))
        session.record(Recording(folder, video=True))
        try:
            session.page.goto(site + "/flash")
            with session.frames() as frames:
                assert frames is not None
                # A page that stands still gives no frame at all, and a loaded machine may lose
                # the frame of one change: the logo comes and goes until a frame is taken.
                for _ in range(20):
                    session.page.evaluate("window.flash(0, 150)")
                    frames.wait(300)
                    if frames.taken:
                        break
                assert frames.taken
            session.page.evaluate("window.move()")
            session.page.wait_for_timeout(after_ms)
        finally:
            session.close()
        return sum(file.stat().st_size for file, _ in session.videos)

    # A video that ended with the frames would not grow with what the page did after them.
    assert filmed(tmp_path / "long", 2500) > 2 * filmed(tmp_path / "short", 100)


# The detections and the measure of vision.object --------------------------------------------


def _flash(shown: int, hidden: int) -> dict[str, Any]:
    return script("flash", f"window.flash({shown}, {hidden})")


def test_the_measure_of_an_object_is_the_time_until_the_page_showed_it(
    vision_session: WebSession, site: str
) -> None:
    # The page gives its times when the frame that shows the logo was painted.
    painted = (
        "new Promise(done => { const look = () => window.times.shown"
        " ? done(window.times) : requestAnimationFrame(look); look(); })"
    )
    done = run(
        vision_session,
        [
            goto(site, "/flash"),
            _flash(600, 0),
            _object("find", _order()[:1]),
            script("times", painted),
        ],
        ["find.found => found", "times.result => times"],
    )

    found, times = done.seen
    assert found is True
    assert isinstance(times, dict)
    span, told = done.span("find"), done.span("flash")
    # What the page really did: a loaded machine runs its timers late, and starts the node late.
    # The page was told at some moment of the step before, so the node began this long after.
    shown_ms = times["shown"] - times["told"]
    began_ms = (span["start_offset_us"] - told["start_offset_us"]) / 1000
    earliest_ms = shown_ms - began_ms
    latest_ms = earliest_ms + told["wall_us"] / 1000
    assert earliest_ms - 150 <= span["duration_us"] / 1000 <= latest_ms + 150
    assert span["duration_us"] < span["wall_us"]
    assert span["attributes"]["accuracy_ms"] == pytest.approx(FRAME_MS, abs=0.1)


@pytest.mark.parametrize(
    ("detection", "since", "early_ms", "late_ms"),
    [
        # From the moment the logo appeared (300 ms) until it went away (1000 ms); a slow
        # machine sees the appearance late.
        ("disappear", "shown", 250, 150),
        # From the start of the node, a moment after the page was told.
        ("appear_disappear", "told", 150, 150),
    ],
)
def test_a_disappearance_is_measured_from_the_appearance_or_from_the_start(
    vision_session: WebSession, site: str, detection: str, since: str, early_ms: int, late_ms: int
) -> None:
    done = run(
        vision_session,
        [
            goto(site, "/flash"),
            _flash(300, 1000),
            _object("find", _order()[:1], inputs={"detection": detection}),
            script("times", "window.times"),
        ],
        ["find.found => found", "find.main_area => main", "times.result => times"],
    )

    assert done.result.error_code is None, done.ended()
    found, main, times = done.seen
    # The outputs are those of the object as it appeared.
    assert (found, main) == (True, {"x": 100, "y": 80, "width": 32, "height": 32})
    span = done.span("find")
    # What the page really did: a loaded machine runs its timers late, and the measure with them.
    assert isinstance(times, dict)
    real_ms = times["hidden"] - times[since]
    assert real_ms - early_ms <= span["duration_us"] / 1000 <= real_ms + late_ms
    assert span["attributes"]["accuracy_ms"] < 100
    # The score is the one of the look in which the object appeared, not of a later one.
    assert span["attributes"]["score_logo"] == pytest.approx(1, abs=0.001)


def test_an_object_that_stays_fails_a_disappearance_at_the_time_limit(
    vision_session: WebSession, site: str
) -> None:
    done = run(
        vision_session,
        [
            goto(site, "/vision"),
            _object("find", _order()[:1], inputs={"detection": "disappear"}, timeout_ms=1500),
        ],
    )

    status, code, message = done.failure("find")
    assert (status, code) == ("timed_out", "vision_not_gone")
    assert re.fullmatch(r"The object was still on the page after 1\.\d seconds\.", message)


@pytest.mark.parametrize("detection", ["disappear", "appear_disappear"])
def test_a_disappearance_cannot_be_seen_on_a_given_picture(
    vision_session: WebSession, detection: str
) -> None:
    done = run(
        vision_session,
        [_object("find", _order(), inputs={"detection": detection, "image": lit(LOGO)})],
    )
    assert done.failure("find") == (
        "failed",
        "detection_needs_page",
        f"The detection '{detection}' watches the page: it cannot look at a given picture.",
    )
    assert not vision_session.started


# The picture an object was drawn on -------------------------------------------------------

_SYSTEM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def _drawn(
    lines: list[tuple[str, str]], width: int = 1280, height: int = 720, **context: Any
) -> WebSession:
    """A browser whose test case has the logo and the definition screenshot `s0`, captured
    as this browser shows a page but for `context`. `lines` gets the log of the run."""
    drawing = {
        "id": "s0",
        "store": "definition.axs",
        "frame": 0,
        "width": width,
        "height": height,
        "context": {
            "viewport": {"width": width, "height": height},
            "device_scale_factor": 1,
            "browser_engine": "chromium",
            "color_scheme": "light",
            "locale": "en-US",
            "operating_system": _SYSTEM,
            "font_rendering": "directwrite",
        }
        | context,
    }
    return WebSession(
        BrowserSettings(),
        log=lambda level, message: lines.append((level, message)),
        templates=TEMPLATES.get,
        definitions={"s0": drawing}.get,
    )


def _find_drawn(session: WebSession, site: str) -> Any:
    try:
        return run(
            session,
            [goto(site, "/vision"), _object("find", _order()[:1], screenshot_id="s0")],
            ["find.found => found"],
        )
    finally:
        session.close()


def test_a_page_of_another_size_than_the_drawing_is_a_failure_of_its_own(site: str) -> None:
    done = _find_drawn(_drawn([], height=800), site)

    assert done.failure("find") == (
        "failed",
        "screenshot_geometry_mismatch",
        "The picture is 1280 by 720 pixels, but the object was drawn on a picture of 1280 by "
        "800 pixels. Give the page the viewport and the scale factor of the drawing.",
    )


def test_a_page_of_another_scale_than_the_drawing_is_a_failure_of_its_own(site: str) -> None:
    done = _find_drawn(_drawn([], device_scale_factor=2), site)

    assert done.failure("find") == (
        "failed",
        "screenshot_geometry_mismatch",
        "The page has the scale factor 1, but the object was drawn at the scale factor 2.",
    )


def test_a_drawing_of_another_browser_is_searched_and_the_log_says_so(site: str) -> None:
    lines: list[tuple[str, str]] = []
    done = _find_drawn(_drawn(lines, browser_engine="webkit", locale="it-IT"), site)

    assert done.seen == [True]
    assert (
        "warning",
        "The object was drawn on a page with browser engine webkit, here chromium; locale "
        "it-IT, here en-US: the page of this run may look different.",
    ) in lines


def test_a_page_as_the_drawing_says_nothing(site: str) -> None:
    lines: list[tuple[str, str]] = []
    done = _find_drawn(_drawn(lines), site)

    assert done.seen == [True]
    # A place that does not let the sandbox of the browser start says so at every start.
    assert not [m for level, m in lines if level == "warning" and "sandbox" not in m]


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


def test_a_component_that_cannot_be_used_is_named_as_the_user_sees_it() -> None:
    """The problems of a test case and the failure of a search say which component it is: by
    its id, and by the name the user gave it when it has one."""
    components = _order()
    components[1]["text"].update(mode="check")
    message = "This text needs a pattern to look for."

    def problems() -> list[str]:
        logic = document(graph([START, _object("find", components)], ["start.then -> find"]))
        return [issue.message for issue in check(logic, None)]

    def failure() -> tuple[str, str]:
        with pytest.raises(VisionFailure) as raised:
            cv_search.object_of(components, lambda _name: b"")
        # The id goes with the failure too, for an editor that selects the component.
        assert raised.value.component == "number"
        return raised.value.code, raised.value.message

    assert problems() == [f"The component 'number': {message}"]
    assert failure() == ("pattern_missing", f"The component 'number': {message}")
    components[1]["name"] = "Order number"
    assert problems() == [f"The component 'Order number' (number): {message}"]
    assert failure() == ("pattern_missing", f"The component 'Order number' (number): {message}")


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
