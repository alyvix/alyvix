# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later
"""The video of a page shows each picture at the moment it was taken.

A page draws the clock of the machine as a code of bars, and the test reads that code back from
the pictures of the video: the time a picture says must be the time the report gives it.
"""

from __future__ import annotations

import itertools
import logging
import math
import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from flows import START, graph, node
from playwright.sync_api import Page
from specs import FIXTURES, load_json

from alyvix import report, testcase
from alyvix.session import Run, RunOptions, new_run_id
from alyvix.web import BrowserSettings, Recording, WebFailure, WebSession
from alyvix.web.session import OpenedPage, _video_made


@pytest.fixture(autouse=True)
def _how_each_video_began(caplog: pytest.LogCaptureFixture) -> None:
    """A test that fails shows how the start of each video was worked out, and what could
    not be done to a page."""
    caplog.set_level(logging.DEBUG, logger="alyvix.web")


# The top band is a code of 16 bars: the hundredths of a second of the clock, in binary.
_CLOCK = """
<style>
body { margin: 0; }
#code { display: flex; height: 120px; }
#code i { flex: 1; background: #000; }
#code i.on { background: #fff; }
</style>
<div id="code"></div>
<script>
const code = document.querySelector("#code");
for (let bit = 0; bit < 16; bit += 1) code.append(document.createElement("i"));
function tick() {
  const value = Math.floor(Date.now() / 10) & 0xffff;
  [...code.children].forEach((bar, bit) => bar.classList.toggle("on", ((value >> bit) & 1) === 1));
  requestAnimationFrame(tick);
}
tick();
</script>
"""
# A page that stands still until its button is pressed, and notes when that was.
_STILL = """
<style>body { margin: 0; background: #fff; } button { margin: 150px 250px; }</style>
<button onclick="document.body.style.background = '#f00'; window.pressed = Date.now()">
  Press
</button>
"""
# A page that stands still, and turns red at the first press of its button and green at the
# second.
_COLOURS = """
<style>body { margin: 0; background: #fff; } button { margin: 150px 250px; }</style>
<button>Press</button>
<script>
const colours = ["#f00", "#0f0"];
let pressed = 0;
document.querySelector("button").onclick = () => {
  document.body.style.background = colours[pressed++ % 2];
};
</script>
"""
PAGES = {
    "/clock": _CLOCK,
    "/still": _STILL,
    "/colours": _COLOURS,
    "/reader": "<video muted></video>",
}

_ENGINES = ("chromium", "firefox", "webkit")
# The code of bars turns once in 655.36 seconds.
_TURN_MS = 655_360
# Every bar white, or every bar black: a picture without the clock. A browser shows an
# empty page before the address, and WebKit can begin a video with a black picture.
_BLANK = (0xFFFF, 0)

# Shows the picture of the video at `seconds` and reads it: the code of the bars of the top
# band, and whether the middle of the left edge is red.
_READ = """
async ([seconds]) => {
  const video = document.querySelector("video");
  if (video.src === "") {
    const data = await (await fetch("/video.webm")).blob();
    video.src = URL.createObjectURL(data);
    await new Promise((done) => { video.onloadeddata = done; });
  }
  await new Promise((done) => { video.onseeked = done; video.currentTime = seconds; });
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const context = canvas.getContext("2d");
  context.drawImage(video, 0, 0);
  const at = (x, y) =>
    context.getImageData(Math.round(x * canvas.width), Math.round(y * canvas.height), 1, 1).data;
  let code = 0;
  for (let bit = 0; bit < 16; bit += 1) if (at((bit + 0.5) / 16, 0.15)[0] > 128) code |= 1 << bit;
  const [red, green] = at(0.05, 0.5);
  return {
    code,
    red: red > 128 && green < 128,
    green: green > 128 && red < 128,
    length: video.duration,
  };
}
"""


def _recorded(engine: str, folder: Path) -> WebSession:
    session = WebSession(BrowserSettings(engine=engine, width=640, height=400))
    session.record(Recording(folder, video=True))
    try:
        _ = session.page
    except WebFailure as failure:
        session.close()
        if failure.code == "browser_not_installed":
            pytest.skip(f"{engine} is not installed")
        raise
    return session


class _Reader:
    """Reads the pictures of a video in a page of Chromium."""

    def __init__(self, site: str, video: Path) -> None:
        self._session = WebSession(BrowserSettings())
        page = self._session.page
        page.route("**/video.webm", lambda route: route.fulfill(path=video))
        page.goto(site + "/reader")

    def at(self, seconds: float) -> dict[str, float]:
        found: dict[str, float] = self._session.page.evaluate(_READ, [seconds])
        return found

    def close(self) -> None:
        self._session.close()


def _apart_ms(code: int, moment: datetime) -> float:
    """How many milliseconds the picture with this code is older than `moment`."""
    expected = moment.timestamp() * 1000
    return (expected - code * 10 + _TURN_MS / 2) % _TURN_MS - _TURN_MS / 2


@pytest.mark.parametrize("engine", _ENGINES)
def test_each_picture_of_a_video_is_shown_at_the_moment_it_was_taken(
    engine: str, site: str, tmp_path: Path
) -> None:
    session = _recorded(engine, tmp_path)
    try:
        session.page.goto(site + "/clock")
        session.page.wait_for_timeout(2500)
        # A second page opens while the first is already filmed.
        second = session.new_page()
        opened = datetime.now(UTC)
        second.goto(site + "/clock")
        second.wait_for_timeout(2500)
        closing = datetime.now(UTC)
    finally:
        session.close()
    assert len(session.videos) == 2
    for number, (video, began) in enumerate(session.videos, 1):
        reader = _Reader(site, video)
        try:
            length = reader.at(0)["length"]
            # The first page is read while it was the one in front; the last second of a
            # video repeats its last picture.
            end = (opened - began).total_seconds() if number == 1 else length - 1.2
            moments = [0.1 + 0.2 * index for index in range(int((end - 0.2) / 0.2))]
            assert len(moments) >= 5, (engine, number, began, opened, length)
            codes = [(at, int(reader.at(_place(at))["code"])) for at in moments]
        finally:
            reader.close()
        # Without the pictures that a browser takes before the page of the address is drawn.
        ages = [
            _apart_ms(code, began + timedelta(seconds=at))
            for at, code in codes
            if code not in _BLANK
        ]
        said = (
            f"{engine}, page {number}: ages in ms {[round(age) for age in ages]}; the video is "
            f"{length:.2f} s long and began {(closing - began).total_seconds():.2f} s before "
            f"the browser was asked to close; the codes read were {[code for _, code in codes]}"
        )
        assert len(ages) >= 5, said
        # A picture is some hundredths of a second old when the next one comes, more with a
        # browser that takes few pictures a second; it is never of a later moment. Chromium
        # gives each picture its time; the other browsers are timed within some hundredths.
        # The page of this test writes its clock while a frame is made, which is after the
        # time of that frame: 17 ms on a free machine, more on a busy one without a graphics
        # processor (20 ms seen). The limit is one picture of the video, 40 ms: less cannot
        # be seen in it.
        assert min(ages) > (-40 if engine == "chromium" else -80), said
        # A browser on a busy machine can take no picture for a second, and the old one stays:
        # a late start makes every picture old, so the youngest quarter says it.
        assert statistics.quantiles(ages, n=4)[0] < 200, said


@pytest.mark.parametrize("engine", _ENGINES)
def test_a_video_has_the_picture_of_a_page_that_stands_still_before_its_first_press(
    engine: str, site: str, tmp_path: Path
) -> None:
    session = _recorded(engine, tmp_path)
    try:
        session.page.goto(site + "/still")
        # As a run does after each node.
        session.await_first_pictures()
        session.page.wait_for_timeout(1000)
        # The moment a report shows for the step that presses: the page is still white.
        step = datetime.now(UTC)
        session.page.click("button")
        # The clock of the page is the clock of the machine: a press takes a while to arrive.
        pressed = datetime.fromtimestamp(session.page.evaluate("window.pressed") / 1000, UTC)
        session.page.wait_for_timeout(1000)
        closing = datetime.now(UTC)
    finally:
        session.close()
    closed = datetime.now(UTC)
    ((video, began),) = session.videos
    reader = _Reader(site, video)
    try:
        length = reader.at(0)["length"]
        # The first picture of the video that is red, looking at 25 a second.
        red = next((at / 25 for at in range(int(length * 25)) if reader.at(at / 25)["red"]), None)
        red_at_step = reader.at(max((step - began).total_seconds(), 0.0))["red"]
    finally:
        reader.close()
    made = _video_made(video)
    said = (
        f"{engine}: the video is {length:.2f} s long and turns red at {red} s; it began "
        f"{(pressed - began).total_seconds():.3f} s before the press, the step "
        f"{(pressed - step).total_seconds():.3f} s before it, and the recorder was made "
        f"{'?' if made is None else format((pressed - made).total_seconds(), '.3f')} s before "
        f"it; the page was asked to close {(closing - pressed).total_seconds():.2f} s after "
        f"the press and was closed {(closed - pressed).total_seconds():.2f} s after it"
    )
    assert red is not None, said
    # What a report shows for the step that presses is the page before the press.
    assert not red_at_step, said
    # The moment the report gives to the first red picture, from the press: the page needs
    # some hundredths of a second to answer, and a browser can take few pictures a second.
    late = (began - pressed).total_seconds() + red
    assert -0.05 < late < 0.4, said


@pytest.mark.parametrize("engine", _ENGINES)
def test_a_second_page_that_is_pressed_as_soon_as_it_opens_is_not_red_before_the_press(
    engine: str, site: str, tmp_path: Path
) -> None:
    session = _recorded(engine, tmp_path)
    try:
        session.page.goto(site + "/still")
        session.page.click("button")
        session.page.wait_for_timeout(700)
        asked = datetime.now(UTC)
        second = session.new_page()
        second.goto(site + "/still")
        # As a run does after each node: the video takes its first picture before the press.
        session.await_first_pictures()
        # The moment a report shows for the step that presses: the page is still white.
        step = datetime.now(UTC)
        second.click("button")
        pressed = datetime.fromtimestamp(second.evaluate("window.pressed") / 1000, UTC)
        second.wait_for_timeout(700)
        session.close_page()
        session.page.wait_for_timeout(1500)
    finally:
        session.close()
    _, (video, began) = session.videos
    reader = _Reader(site, video)
    try:
        length = reader.at(0)["length"]
        red = next((at / 25 for at in range(int(length * 25)) if reader.at(at / 25)["red"]), None)
        red_at_step = reader.at(max((step - began).total_seconds(), 0.0))["red"]
    finally:
        reader.close()
    made = _video_made(video)

    def from_press(moment: datetime | None) -> str:
        return "?" if moment is None else f"{(moment - pressed).total_seconds():+.3f}"

    said = (
        f"{engine}: seconds from the press: the page was asked for at {from_press(asked)}, the "
        f"recorder was made at {from_press(made)}, the step began at {from_press(step)}, the "
        f"video is said to begin at {from_press(began)}; it is {length:.2f} s long and turns "
        f"red at {red} s"
    )
    assert red is not None, said
    late = (began - pressed).total_seconds() + red
    assert -0.05 < late < 0.4, said
    # At the moment the step began the video has a picture, and it is not the red one.
    assert 0 <= (step - began).total_seconds() < red, said
    assert not red_at_step, said


def test_a_video_does_not_begin_before_its_recorder_was_made(tmp_path: Path) -> None:
    made = datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC)
    nanoseconds = round((made - datetime(2001, 1, 1, tzinfo=UTC)).total_seconds()) * 10**9
    video = tmp_path / "page.webm"
    video.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x44\x61\x88" + nanoseconds.to_bytes(8, "big"))
    # The browser gave the first picture a time older than the recorder: the recorder puts
    # such a picture at its own start.
    older = OpenedPage(cast(Page, None), made - timedelta(milliseconds=80))
    assert older.film_began(video) == made
    younger = OpenedPage(cast(Page, None), made + timedelta(milliseconds=300))
    assert younger.film_began(video) == made + timedelta(milliseconds=300)
    # A file that does not say when its recorder was made changes nothing.
    video.write_bytes(b"\x1a\x45\xdf\xa3")
    assert older.film_began(video) == made - timedelta(milliseconds=80)


def _place(moment: float) -> float:
    """Where a reader puts a video to show a moment, in seconds from its start: the middle
    of the last picture that was surely taken by the moment (`archive.md`, the videos of a
    run)."""
    return (max(math.floor(moment * 25 - 0.5), 0) + 0.5) / 25


def test_the_video_of_a_run_shows_each_step_as_the_page_was_when_it_began(
    site: str, tmp_path: Path
) -> None:
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    logic["settings"]["browser"]["viewport"] = {"width": 640, "height": 400}
    logic["settings"]["artifacts"] = {
        **dict.fromkeys(logic["settings"]["artifacts"], "off"),
        "video": "always",
    }
    press = {"locator": {"value": {"strategy": "css", "value": "button"}}}
    order = [
        START,
        node("open", "web.goto", inputs={"url": site + "/colours"}),
        node("first", "web.click", inputs=press),
        node("first_wait", "flow.delay", inputs={"duration": 700}),
        node("second", "web.click", inputs=press),
        node("second_wait", "flow.delay", inputs={"duration": 700}),
    ]
    edges = [f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(order)]
    logic["graphs"]["main"] = graph(order, edges)
    options = RunOptions(testcase_name="colours", report_dir=tmp_path)
    outcome = Run(testcase.new(logic), options, new_run_id()).execute()
    assert outcome.report_path is not None
    found = report.read(outcome.report_path)
    (video,) = found.run["videos"]
    file = tmp_path / "video.webm"
    file.write_bytes(found.archive.get("artifacts/video.webm") or b"")
    # As a host that replays the run: the moment a step began, on the clock of the machine,
    # from the start of the video.
    began = {
        line["ref"]["node"]: (line["start_offset_us"] + line["unmeasured_us"] - video["start_us"])
        / 1_000_000
        for line in found.flow
    }
    reader = _Reader(site, file)
    try:
        length = reader.at(0)["length"]
        turns = {
            colour: next(
                (at / 25 for at in range(int(length * 25)) if reader.at(at / 25)[colour]), None
            )
            for colour in ("red", "green")
        }
        shown = {
            step: reader.at(min(_place(began[step] + after), length))
            for step, after in (("first", 0.0), ("second", 0.0), ("second_wait", 0.5))
        }
    finally:
        reader.close()
    made = _video_made(file)
    started = datetime.fromisoformat(found.run["started_at"])
    flow = [
        (line["ref"]["node"], line["start_offset_us"], line["unmeasured_us"]) for line in found.flow
    ]
    said = (
        f"seconds from the start of the video: the steps began at "
        f"{ {step: round(at, 3) for step, at in began.items()} }; the video turns red at "
        f"{turns['red']} and green at {turns['green']}, and is {length:.2f} s long; it is said "
        f"to begin {video['start_us'] / 1_000_000:.3f} s into the run, and its recorder was made "
        f"{'?' if made is None else format((made - started).total_seconds(), '.3f')} s into it; "
        f"the flow: {flow}"
    )
    # Before its first press the page is white, also when the video has no picture yet.
    assert not shown["first"]["red"] and not shown["first"]["green"], said
    # The step that presses again begins on the red page, and its press makes it green.
    assert shown["second"]["red"], said
    assert shown["second_wait"]["green"], said


# A script that starts the browser library itself: its browser is not the one of the run.
_OWN_COLOURS = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.{engine}.launch()
    page = browser.new_page(viewport={{"width": 640, "height": 400}})
    page.goto("{site}/colours")
    page.click("button")
    page.wait_for_timeout(700)
    page.click("button")
    page.wait_for_timeout(700)
    browser.close()
"""
# The same with the asynchronous interface, and nothing is closed: the library stops.
_OWN_COLOURS_ASYNC = """
import asyncio

from playwright.async_api import async_playwright


async def main() -> None:
    async with async_playwright() as library:
        browser = await library.{engine}.launch()
        page = await browser.new_page(viewport={{"width": 640, "height": 400}})
        await page.goto("{site}/colours")
        await page.click("button")
        await page.wait_for_timeout(700)
        await page.click("button")
        await page.wait_for_timeout(700)


asyncio.run(main())
"""
_OWN_CLOCK = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.{engine}.launch()
    context = browser.new_context(viewport={{"width": 640, "height": 400}})
    page = context.new_page()
    page.goto("{site}/clock")
    page.wait_for_timeout(2500)
    context.close()
    browser.close()
"""


def _script_video(source: str, folder: Path) -> tuple[report.Report, Path]:
    """Run a test case of one script node that keeps its video, and give its report and the
    file of its one video. Skips when the browser of the script is not installed."""
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    logic["settings"]["artifacts"] = {
        **dict.fromkeys(logic["settings"]["artifacts"], "off"),
        "video": "always",
    }
    order = [START, node("code", "code.script")]
    logic["graphs"]["main"] = graph(order, ["start.then -> code"])
    case = testcase.new(logic)
    case.archive.insert("code/code.py", source.encode())
    options = RunOptions(testcase_name="script", report_dir=folder)
    outcome = Run(case, options, new_run_id()).execute()
    if outcome.error_code == "browser_not_installed":
        pytest.skip("the browser of the script is not installed")
    assert outcome.exit == "ok", outcome.error_message
    assert outcome.report_path is not None
    found = report.read(outcome.report_path)
    assert [video["file"] for video in found.run["videos"]] == ["video.webm"]
    file = folder / "video.webm"
    file.write_bytes(found.archive.get("artifacts/video.webm") or b"")
    return found, file


@pytest.mark.parametrize(
    ("engine", "source"),
    [
        ("chromium", _OWN_COLOURS),
        ("firefox", _OWN_COLOURS),
        ("webkit", _OWN_COLOURS),
        ("chromium", _OWN_COLOURS_ASYNC),
    ],
    ids=["chromium", "firefox", "webkit", "chromium-async"],
)
def test_the_video_of_the_browser_of_a_script_shows_each_call_as_the_page_was_when_it_began(
    engine: str, source: str, site: str, tmp_path: Path
) -> None:
    found, file = _script_video(source.format(engine=engine, site=site), tmp_path)
    (video,) = found.run["videos"]
    (stood,) = [line["unmeasured_us"] for line in found.flow if line["ref"]["node"] == "code"]
    presses = sorted(
        span["start_offset_us"] for span in found.spans if span["name"] == 'click "button"'
    )
    assert len(presses) == 2
    # As a host that replays the run: the moment a call began, on the clock of the machine,
    # from the start of the video.
    first, second = ((press + stood - video["start_us"]) / 1_000_000 for press in presses)
    reader = _Reader(site, file)
    try:
        length = reader.at(0)["length"]
        shown = {
            name: reader.at(min(_place(moment), length))
            for name, moment in (("first", first), ("second", second), ("later", second + 0.5))
        }
    finally:
        reader.close()
    said = (
        f"{engine}: the presses began {first:.3f} s and {second:.3f} s from the start of the "
        f"video, which is {length:.2f} s long and is said to begin "
        f"{video['start_us'] / 1_000_000:.3f} s into the run"
    )
    # The video begins before the first thing the script does to its page.
    assert first >= 0, said
    assert not shown["first"]["red"] and not shown["first"]["green"], said
    assert shown["second"]["red"], said
    assert shown["later"]["green"], said


@pytest.mark.parametrize("engine", _ENGINES)
def test_each_picture_of_the_video_of_a_script_is_shown_at_the_moment_it_was_taken(
    engine: str, site: str, tmp_path: Path
) -> None:
    found, file = _script_video(_OWN_CLOCK.format(engine=engine, site=site), tmp_path)
    (video,) = found.run["videos"]
    began = datetime.fromisoformat(found.run["started_at"]) + timedelta(
        microseconds=video["start_us"]
    )
    reader = _Reader(site, file)
    try:
        length = reader.at(0)["length"]
        moments = [0.1 + 0.2 * index for index in range(int((length - 1.4) / 0.2))]
        codes = [(at, int(reader.at(_place(at))["code"])) for at in moments]
    finally:
        reader.close()
    ages = [
        _apart_ms(code, began + timedelta(seconds=at)) for at, code in codes if code not in _BLANK
    ]
    said = (
        f"{engine}: ages in ms {[round(age) for age in ages]}; the video is {length:.2f} s "
        f"long; the codes read were {[code for _, code in codes]}"
    )
    assert len(ages) >= 5, said
    # The same limits as for the browser of the run.
    assert min(ages) > (-40 if engine == "chromium" else -80), said
    assert statistics.quantiles(ages, n=4)[0] < 200, said
