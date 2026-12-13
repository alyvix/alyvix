# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later
"""The video of a page shows each picture at the moment it was taken.

A page draws the clock of the machine as a code of bars, and the test reads that code back from
the pictures of the video: the time a picture says must be the time the report gives it.
"""

from __future__ import annotations

import statistics
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from alyvix.web import BrowserSettings, Recording, WebFailure, WebSession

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
PAGES = {"/clock": _CLOCK, "/still": _STILL, "/reader": "<video muted></video>"}

_ENGINES = ("chromium", "firefox", "webkit")
# The code of bars turns once in 655.36 seconds.
_TURN_MS = 655_360
# Every bar white: a page without the clock.
_BLANK = 0xFFFF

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
  return { code, red: red > 128 && green < 128, length: video.duration };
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


def _recorder_made(video: Path) -> datetime | None:
    """When the recorder of the browser library was made: it writes that in the file. Only
    for the sentence of a failure: the video begins later, with its first picture."""
    head = video.read_bytes()[:4096]
    at = head.find(b"\x44\x61\x88")
    if at < 0 or at + 11 > len(head):
        return None
    (nanoseconds,) = struct.unpack(">q", head[at + 3 : at + 11])
    return datetime(2001, 1, 1, tzinfo=UTC) + timedelta(microseconds=nanoseconds / 1000)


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
            codes = [(at, int(reader.at(at)["code"])) for at in moments]
        finally:
            reader.close()
        # Without the pictures of the empty page that a browser shows before the address.
        ages = [
            _apart_ms(code, began + timedelta(seconds=at)) for at, code in codes if code != _BLANK
        ]
        said = (
            f"{engine}, page {number}: ages in ms {[round(age) for age in ages]}; the video is "
            f"{length:.2f} s long and began {(closing - began).total_seconds():.2f} s before "
            "the browser was asked to close"
        )
        assert len(ages) >= 5, said
        # A picture is some hundredths of a second old when the next one comes, more with a
        # browser that takes few pictures a second; it is never of a later moment.
        assert min(ages) > -80, said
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
        session.page.wait_for_timeout(1000)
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
    finally:
        reader.close()
    said = (
        f"{engine}: the video is {length:.2f} s long and turns red at {red} s; it began "
        f"{(pressed - began).total_seconds():.2f} s before the press; the page was asked to "
        f"close {(closing - pressed).total_seconds():.2f} s after the press and was closed "
        f"{(closed - pressed).total_seconds():.2f} s after it"
    )
    assert red is not None, said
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
    finally:
        reader.close()
    made = _recorder_made(video)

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
