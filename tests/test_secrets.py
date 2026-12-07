# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The value of a secret never leaves the run: not in the report file, not in the events of
the run, not in the technical log, and not in the pictures of the page, also when the page
gives the value back as a plain text."""

import itertools
import json
import logging
import zlib
from pathlib import Path
from typing import Any

import pytest
from code_cases import code_case, python, run_code
from flows import START, graph, node
from specs import FIXTURES, load_json

from alyvix import testcase
from alyvix._native import Archive
from alyvix.session import Run, RunOptions, new_run_id
from alyvix.web import WebSession, actions

HIDDEN = "Open-Sesame-4821"
PAGES: dict[str, str | bytes] = {
    "/login": """<title>Login</title>
        <input id="password" style="position:absolute;left:20px;top:20px;width:200px;height:30px">
        <p style="position:absolute;left:20px;top:120px">Sign in</p>""",
    "/framed": """<title>Framed</title>
        <iframe src="/login"
            style="position:absolute;left:0;top:0;border:0;width:300px;height:100px"></iframe>""",
    "/other": "<title>Other</title><h1>Other</h1>",
}
PASSWORD = {"strategy": "css", "value": "#password"}
# The colour of the box that covers an element in a picture: the default of the library.
COVER = b"\xff\x00\xff"


def _logic(site: str) -> dict[str, Any]:
    """Fill the secret, read it back, write it in the log and as an output, take a picture,
    then fail with the value in the message."""
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    logic["settings"]["browser"]["viewport"] = {"width": 400, "height": 200}
    logic["parameters"] = [{"name": "password", "type": "secret"}]
    steps = [
        START,
        node("open", "web.goto", inputs={"url": site + "/login"}),
        node(
            "fill",
            "web.fill",
            inputs={"locator": {"value": PASSWORD}, "value": {"param": "password"}},
        ),
        node("read", "web.get_value", inputs={"locator": {"value": PASSWORD}}),
        node("keep", "util.set_output", inputs={"name": "read"}),
        node("say", "util.log"),
        node("shot", "web.screenshot"),
        node("stop", "flow.fail", inputs={"code": "login_failed"}),
    ]
    said = node(
        "said", "string.format", inputs={"template": "The field holds ${value} after the login."}
    )
    logic["graphs"]["main"] = graph(
        [*steps, said],
        [
            *(f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(steps)),
            "read.value => keep.value",
            "read.value => said.value",
            "said.text => say.message",
            "said.text => stop.message",
        ],
    )
    return logic


def test_a_secret_read_back_from_the_page_leaves_the_run_nowhere(
    site: str, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    pictures: list[bytes] = []
    take = WebSession.screenshot

    def keep_picture(session: WebSession, *args: Any, **kwargs: Any) -> bytes:
        pictures.append(take(session, *args, **kwargs))
        return pictures[-1]

    monkeypatch.setattr(WebSession, "screenshot", keep_picture)
    events: list[tuple[str, dict[str, Any]]] = []
    options = RunOptions(testcase_name="login", secrets={"password": HIDDEN}, report_dir=tmp_path)
    run = Run(
        testcase.new(_logic(site)), options, new_run_id(), lambda *event: events.append(event)
    )
    outcome = run.execute()

    assert (outcome.exit, outcome.error_code) == ("failed", "login_failed")
    assert outcome.error_message == "The field holds *** after the login."
    assert outcome.report_path is not None
    archive = Archive.read(outcome.report_path.read_bytes())
    for entry in archive.paths():
        assert HIDDEN.encode() not in (archive.get(entry) or b""), entry
    written = {name: (archive.get(name) or b"").decode() for name in ("run.json", "values.jsonl")}
    assert json.loads(written["run.json"])["error_message"] == outcome.error_message
    assert '"name":"read","type":"string","value":"***"' in written["values.jsonl"]

    assert HIDDEN not in json.dumps(events)
    assert ("log", "The field holds *** after the login.") in [
        (event, record.get("message")) for event, record in events
    ]
    assert HIDDEN not in caplog.text

    (picture,) = pictures
    assert _covered(picture)


def test_a_covered_field_stays_covered_on_its_page_and_a_new_document_does_not_stop_a_picture(
    session: WebSession, site: str
) -> None:
    session.page.set_viewport_size({"width": 400, "height": 200})
    session.page.goto(site + "/login")
    actions.fill(session, PASSWORD, "plain-but-sensitive", sensitive=True, timeout_ms=5000)
    assert _covered(session.screenshot(session.page, timeout_ms=5000))
    session.page.goto(site + "/other")
    # The covered locator finds nothing in this document: the picture is taken all the same.
    assert not _covered(session.screenshot(session.page, timeout_ms=5000))
    session.page.goto(site + "/login")
    assert _covered(session.screenshot(session.page, timeout_ms=5000))

    # A field inside a frame, and a frame that is gone.
    session.page.goto(site + "/framed")
    framed = {"strategy": "frame", "value": "iframe", "locator": PASSWORD}
    actions.type_text(session, framed, "typed-sensitive", sensitive=True, timeout_ms=5000)
    assert _covered(session.screenshot(session.page, timeout_ms=5000))
    session.page.goto(site + "/other")
    session.screenshot(session.page, full_page=True, timeout_ms=5000)
    # Another page is not covered by the elements of the first one.
    other = session.new_page()
    other.set_viewport_size({"width": 400, "height": 200})
    other.goto(site + "/login")
    assert not _covered(session.screenshot(other, timeout_ms=5000))


def test_the_technical_log_masks_the_secrets_of_a_run_also_after_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    logic["parameters"] = [
        {"name": "token", "type": "secret"},
        {"name": "pin", "type": "secret"},
    ]
    options = RunOptions(testcase_name="quiet", secrets={"token": "tok-9f2e-77", "pin": "123"})
    assert Run(testcase.new(logic), options, new_run_id()).execute().exit == "ok"
    assert "the secret parameter pin is shorter than 4 characters" in caplog.text

    logger = logging.getLogger("alyvix.web.session")
    logger.info("the library said: value %s was refused", "TOK-9F2E-77")
    try:
        raise RuntimeError("cannot type tok-9f2e-77 here")
    except RuntimeError:
        logging.getLogger("another.library").exception("a call failed")
    logger.info("a line with %d values", "the wrong type")
    assert "tok-9f2e-77" not in caplog.text.lower()
    assert "the library said: value *** was refused" in caplog.text
    assert "RuntimeError: cannot type *** here" in caplog.text
    assert "a line of the technical log could not be formatted" in caplog.text


REVEALING = """
from alyvix import node, perf

@node
def run(ctx) -> {"token": str}:
    token = ctx.params["token"].reveal()
    ctx.log(f"the token is {token}")
    with perf.measure(f"login with {token}"):
        perf.mark(f"sent {token}")
    if ctx.params["fail"]:
        raise ValueError(f"the server refused {token}")
    return {"token": token}
"""


@pytest.mark.parametrize("fail", [False, True])
def test_a_secret_that_code_reveals_is_masked_in_what_the_code_gives(
    fail: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    case = code_case(
        [
            python("n1", outputs=[{"id": "token", "type": "string"}]),
            node("keep", "util.set_output", inputs={"name": "token"}),
        ],
        {"code/n1.py": REVEALING},
        ["n1.token => keep.value"],
        parameters=[
            {"name": "token", "type": "secret"},
            {"name": "fail", "type": "boolean", "default": False},
        ],
    )
    done = run_code(case, secrets={"token": HIDDEN}, arguments={"fail": fail})

    assert HIDDEN not in json.dumps(done.events)
    assert HIDDEN not in caplog.text
    assert done.logs() == ["the token is ***"]
    measure = done.span("login with ***")
    assert measure["ref"]["detail"] == "login with ***"
    assert done.span("sent ***")["attributes"] == {"mark": True}
    if fail:
        assert done.outcome.error_code == "code_error"
        assert "ValueError: the server refused ***" in caplog.text
    else:
        assert done.outputs() == {"token": "***"}


def _covered(png: bytes) -> bool:
    """True when the box of the field of `/login` at the top left is all of the colour of a
    cover in the picture, and a place outside it is not."""
    channels, rows = _pixels(png)
    inside = {
        rows[y][x * channels : x * channels + 3] for y in range(25, 46) for x in range(25, 216)
    }
    outside = rows[150][350 * channels : 350 * channels + 3]
    return inside == {COVER} and outside != COVER


def _pixels(png: bytes) -> tuple[int, list[bytes]]:
    """The bytes for each pixel and the rows of pixels of a PNG of the browser: 8 bits for each
    channel, RGB or RGBA, not interlaced (PNG specification, chapters 7 to 9)."""
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = int.from_bytes(png[16:20]), int.from_bytes(png[20:24])
    assert (png[24], png[28]) == (8, 0)
    channels = {2: 3, 6: 4}[png[25]]
    data, at = b"", 8
    while at < len(png):
        size = int.from_bytes(png[at : at + 4])
        if png[at + 4 : at + 8] == b"IDAT":
            data += png[at + 8 : at + 8 + size]
        at += size + 12
    raw = zlib.decompress(data)
    stride = width * channels
    rows: list[bytes] = []
    above = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind, row = raw[start], bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride):
            left = row[i - channels] if i >= channels else 0
            corner = above[i - channels] if i >= channels else 0
            up = above[i]
            if kind == 1:
                row[i] = (row[i] + left) & 0xFF
            elif kind == 2:
                row[i] = (row[i] + up) & 0xFF
            elif kind == 3:
                row[i] = (row[i] + (left + up) // 2) & 0xFF
            elif kind == 4:
                guess = left + up - corner
                nearest = min(
                    (abs(guess - left), 0, left),
                    (abs(guess - up), 1, up),
                    (abs(guess - corner), 2, corner),
                )[2]
                row[i] = (row[i] + nearest) & 0xFF
        rows.append(bytes(row))
        above = row
    return channels, rows
