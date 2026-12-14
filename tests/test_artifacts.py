# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The screenshots and the artifacts of a run in its report: the pictures of the nodes, the
videos, the network log and the diagnostic trace, by the settings of the test case, and never
with the value of a secret in them."""

import base64
import io
import itertools
import json
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from flows import START, graph, node
from playwright.sync_api import Error as LibraryError
from specs import FIXTURES, load_json

from alyvix import report, testcase
from alyvix._native import Store
from alyvix.session import Run, RunOptions, new_run_id
from alyvix.web import BrowserSettings, Recording, WebSession, actions

WIDTH, HEIGHT = 400, 200
# The value of the secret, with characters that a form encodes.
HIDDEN = "Open Sesame-4821&"
PAGES: dict[str, str | bytes] = {
    "/page": "<title>Page</title><button id='ok'>OK</button>",
    "/login": """<title>Login</title>
        <input id="password" type="password"
            style="position:absolute;left:20px;top:20px;width:200px;height:30px">
        <input id="plain" style="position:absolute;left:20px;top:70px;width:200px;height:30px">
        <button id="send" style="position:absolute;left:20px;top:120px">Send</button>
        <script>
        document.querySelector("#send").onclick = async () => {
            const value = document.querySelector("#password").value
                || document.querySelector("#plain").value;
            await fetch("/echo", {
                method: "POST",
                headers: {
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Authorization": "Bearer " + value,
                },
                body: new URLSearchParams({password: value}).toString(),
            });
            document.body.insertAdjacentHTML("beforeend", "<p id='sent'>Sent</p>");
        };
        </script>""",
    # A page that says again what was typed into its field.
    "/repeat": """<title>Repeat</title>
        <input id="plain" style="position:absolute;left:20px;top:20px;width:200px;height:30px">
        <button id="show" style="position:absolute;left:20px;top:70px">Show</button>
        <p id="said" style="position:absolute;left:20px;top:110px;width:300px;height:30px;margin:0">
        </p>
        <script>
        document.querySelector("#show").onclick = () => {
            document.querySelector("#said").textContent =
                "You typed " + document.querySelector("#plain").value;
        };
        </script>""",
    # A password field with a button that shows what was typed.
    "/toggle": """<title>Toggle</title>
        <input id="password" type="password">
        <button id="eye" onclick="document.querySelector('#password').type = 'text'">Show</button>
        """,
    # A token that the page keeps, and that its source does not hold in one piece.
    "/token": "<title>Token</title><script>localStorage.setItem('token', 'tok-' + 'ZQ93-unique')"
    "</script>",
}
# The box of each field of `/login`, inside its border: left, top, right, bottom.
FIELDS = {"password": (25, 25, 215, 45), "plain": (25, 75, 215, 95)}
# The same for the field and the text of `/repeat`.
REPEATED = {"plain": (25, 25, 215, 45), "said": (25, 115, 315, 135)}
# The colour of the box that covers an element in a picture: the default of the library.
COVER = b"\xff\x00\xff"
ARTIFACTS = ("artifacts/video.webm", "artifacts/network.har", "artifacts/diagnostic.zip")
MISSING = node(
    "missing",
    "web.click",
    inputs={"locator": {"value": {"strategy": "css", "value": "#missing"}}},
    timeout_ms=500,
)


def _css(node_id: str, kind: str, selector: str, **inputs: Any) -> dict[str, Any]:
    locator = {"value": {"strategy": "css", "value": selector}}
    return node(node_id, kind, inputs={"locator": locator, **inputs})


def _logic(
    steps: list[dict[str, Any]],
    *,
    policy: str | None = None,
    on_success: bool = False,
    parameters: tuple[dict[str, str], ...] = (),
) -> dict[str, Any]:
    """The steps one after the other. Without `policy` the artifacts have the default
    policies of a new test case: video and network log on failure, no trace."""
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    settings = logic["settings"]
    settings["browser"]["viewport"] = {"width": WIDTH, "height": HEIGHT}
    settings["screenshots"]["on_success"] = on_success
    if policy is not None:
        settings["artifacts"] = dict.fromkeys(settings["artifacts"], policy)
    logic["parameters"] = list(parameters)
    order = [START, *steps]
    edges = [f"{a['id']}.then -> {b['id']}" for a, b in itertools.pairwise(order)]
    logic["graphs"]["main"] = graph(order, edges)
    return logic


def _report(logic: dict[str, Any], folder: Path, **options: Any) -> report.Report:
    """Run the test case and read its report: `report.read` checks `run.json` and every span
    against the schema."""
    run_options = RunOptions(testcase_name="artifacts", report_dir=folder, **options)
    outcome = Run(testcase.new(logic), run_options, new_run_id()).execute()
    assert outcome.report_path is not None
    found = report.read(outcome.report_path)
    found.archive.verify()
    return found


def test_the_browser_starts_ahead_of_the_flow_and_is_in_no_measure(
    site: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warm_up = WebSession.warm_up
    starts: list[float] = []

    def slow(session: WebSession) -> None:
        began = time.monotonic()
        time.sleep(4)
        warm_up(session)
        starts.append(time.monotonic() - began)

    monkeypatch.setattr(WebSession, "warm_up", slow)
    logic = _logic(_steps(site, fail=False))
    logic["graphs"]["main"]["groups"] = [
        {"id": "g1", "name": "Open", "nodes": ["open", "press"], "measure": {"enabled": True}}
    ]
    began = time.monotonic()
    found = _report(logic, tmp_path)
    # What the whole run took without the start of the browser: the steps, on a loaded
    # machine too, and what the run does around them.
    rest_us = (time.monotonic() - began - starts[0]) * 1_000_000
    assert found.run["exit"] == "ok"
    group = next(span for span in found.spans if span["kind"] == "group")
    # Neither the group that holds the first step in the browser nor the run pays for the
    # start of the browser: with it, each would be longer than everything else together.
    assert group["wall_us"] < rest_us
    assert found.run["duration_us"] < rest_us
    assert found.spans[0]["attributes"]["unmeasured_ms"] >= 4000


def test_a_test_case_without_a_step_in_the_browser_starts_no_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[WebSession] = []
    monkeypatch.setattr(WebSession, "warm_up", started.append)
    monkeypatch.setattr(WebSession, "start", started.append)
    found = _report(
        _logic([node("say", "util.log", inputs={"message": {"value": "hello"}})]), tmp_path
    )
    assert found.run["exit"] == "ok"
    assert "browser" not in found.run
    assert started == []


def _trace(found: report.Report) -> dict[str, bytes]:
    """The entries of the diagnostic trace of a report."""
    data = found.archive.get("artifacts/diagnostic.zip")
    assert data is not None
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _colours(pixels: bytes, box: tuple[int, int, int, int]) -> set[bytes]:
    """The colours of a picture of the page inside a box: left, top, right, bottom."""
    left, top, right, bottom = box
    rows = [pixels[y * WIDTH * 3 : (y + 1) * WIDTH * 3] for y in range(top, bottom)]
    return {row[x * 3 : x * 3 + 3] for row in rows for x in range(left, right)}


def _span(found: report.Report, node_id: str) -> dict[str, Any]:
    return next(span for span in found.spans if span["ref"].get("node") == node_id)


def _log(found: report.Report) -> list[str]:
    lines = (found.archive.get("log.jsonl") or b"").splitlines()
    return [json.loads(line)["message"] for line in lines]


def _steps(site: str, fail: bool) -> list[dict[str, Any]]:
    opened = node("open", "web.goto", inputs={"url": site + "/page"})
    return [opened, _css("press", "web.click", "#ok"), *([MISSING] if fail else [])]


@pytest.mark.parametrize("fail", [True, False])
def test_the_default_settings_keep_the_picture_the_video_and_the_network_log_of_a_failure(
    fail: bool, site: str, tmp_path: Path
) -> None:
    found = _report(_logic(_steps(site, fail)), tmp_path)
    entries = set(found.archive.paths())
    assert found.run["exit"] == ("failed" if fail else "ok")
    if not fail:
        assert not entries & {"screenshots/run.axs", *ARTIFACTS}
        assert not [span for span in found.spans if "screenshots" in span]
        return

    failed = _span(found, "missing")
    assert failed["status"] == "timed_out"
    frame = failed["screenshots"]["on_failure"]
    picture = Store(found.archive.get("screenshots/run.axs") or b"").rebuild(frame)
    assert (picture.width, picture.height) == (WIDTH, HEIGHT)
    # The nodes that ended well have no picture with the default settings.
    assert [span["ref"]["node"] for span in found.spans if "screenshots" in span] == ["missing"]

    assert (found.archive.get("artifacts/video.webm") or b"").startswith(b"\x1a\x45\xdf\xa3")
    har = json.loads(found.archive.get("artifacts/network.har") or b"")
    assert [entry["request"]["url"] for entry in har["log"]["entries"]] == [site + "/page"]
    assert "artifacts/diagnostic.zip" not in entries


def test_always_keeps_every_artifact_also_of_a_run_that_ends_well(
    site: str, tmp_path: Path
) -> None:
    found = _report(_logic(_steps(site, False), policy="always", on_success=True), tmp_path)
    assert found.run["exit"] == "ok"
    assert set(ARTIFACTS) <= set(found.archive.paths())
    assert (found.archive.get("artifacts/diagnostic.zip") or b"").startswith(b"PK\x03\x04")
    frames = [_span(found, step)["screenshots"]["on_success"] for step in ("open", "press")]
    store = Store(found.archive.get("screenshots/run.axs") or b"")
    assert frames == [0, 1]
    assert len(store) == 2


def test_a_host_that_stores_no_screenshot_gets_no_picture_no_video_and_no_trace(
    site: str, tmp_path: Path
) -> None:
    logic = _logic(_steps(site, True), policy="always", on_success=True)
    found = _report(logic, tmp_path, store_screenshots=False)
    assert found.run["exit"] == "failed"
    assert not [span for span in found.spans if "screenshots" in span]
    entries = set(found.archive.paths())
    assert "screenshots/run.axs" not in entries
    assert entries & set(ARTIFACTS) == {"artifacts/network.har"}


def test_a_picture_that_cannot_be_taken_does_not_change_the_run(
    site: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def closed(*_args: Any, **_kwargs: Any) -> bytes:
        raise LibraryError("Target page, context or browser has been closed")

    monkeypatch.setattr(WebSession, "screenshot", closed)
    found = _report(_logic(_steps(site, True)), tmp_path)
    assert (found.run["exit"], found.run["error_code"]) == ("failed", "web_timeout")
    assert "screenshots" not in _span(found, "missing")
    assert "screenshots/run.axs" not in found.archive.paths()
    assert "A screenshot of the run could not be taken." in _log(found)


@pytest.mark.parametrize("field", ["password", "plain"])
def test_a_secret_that_was_posted_is_in_no_artifact(field: str, site: str, tmp_path: Path) -> None:
    steps = [
        node("open", "web.goto", inputs={"url": site + "/login"}),
        _css("fill", "web.fill", f"#{field}", value={"param": "password"}),
        _css("send", "web.click", "#send"),
        _css("wait", "web.wait_for", "#sent"),
        MISSING,
    ]
    logic = _logic(steps, parameters=({"name": "password", "type": "secret"},))
    logic["settings"]["artifacts"]["diagnostic_trace"] = "always"
    found = _report(logic, tmp_path, secrets={"password": HIDDEN})

    for entry in found.archive.paths():
        assert b"Sesame-4821" not in (found.archive.get(entry) or b""), entry
    # The field showed dots while it had the secret, so the video and the trace are kept;
    # the trace has the call that gave the value, with the mask in its place.
    assert not [line for line in _log(found) if "is not stored" in line]
    assert "artifacts/video.webm" in found.archive.paths()
    trace = _trace(found)
    assert b"***" in trace["trace.trace"]
    for name, content in trace.items():
        assert b"Sesame-4821" not in content, name

    har = json.loads(found.archive.get("artifacts/network.har") or b"")
    (posted,) = [entry for entry in har["log"]["entries"] if entry["request"]["method"] == "POST"]
    # The library leaves out the bodies, but gives the fields of a form.
    assert posted["request"]["postData"]["text"] == ""
    assert posted["request"]["postData"]["params"] == [{"name": "password", "value": "***"}]
    for message in (posted["request"], posted["response"]):
        hidden = [
            header["value"]
            for header in message["headers"]
            if header["name"].lower() in ("authorization", "set-cookie")
        ]
        assert hidden == ["***"]
    assert [cookie["value"] for cookie in posted["response"]["cookies"]] == ["***"]

    picture = Store(found.archive.get("screenshots/run.axs") or b"").rebuild(
        _span(found, "missing")["screenshots"]["on_failure"]
    )
    assert _colours(picture.pixels, FIELDS[field]) == {COVER}


def test_a_field_shows_dots_for_a_private_value_while_the_browser_films(
    site: str, tmp_path: Path
) -> None:
    plain = {"strategy": "css", "value": "#plain"}

    def pictures(session: WebSession) -> list[bytes]:
        """The page after each of two values of the same length went into its field."""
        try:
            actions.goto(session, site + "/login", timeout_ms=5000)
            shots = []
            for value in ("first private value", "other private value"):
                actions.fill(session, plain, value, sensitive=True, timeout_ms=5000)
                shots.append(session.page.screenshot())
            return shots
        finally:
            session.close()

    filming = WebSession(BrowserSettings(width=WIDTH, height=HEIGHT))
    filming.record(Recording(tmp_path, video=True))
    first, other = pictures(filming)
    assert first == other
    assert not filming.revealed
    # A run that records no pictures of its pages does not touch the field.
    first, other = pictures(WebSession(BrowserSettings(width=WIDTH, height=HEIGHT)))
    assert first != other


def test_a_page_that_repeats_a_secret_has_it_covered_in_the_picture_and_loses_its_recordings(
    site: str, tmp_path: Path
) -> None:
    steps = [
        node("open", "web.goto", inputs={"url": site + "/repeat"}),
        _css("fill", "web.fill", "#plain", value={"param": "password"}),
        _css("show", "web.click", "#show"),
        MISSING,
    ]
    logic = _logic(steps, parameters=({"name": "password", "type": "secret"},))
    logic["settings"]["artifacts"]["diagnostic_trace"] = "always"
    found = _report(logic, tmp_path, secrets={"password": HIDDEN})

    picture = Store(found.archive.get("screenshots/run.axs") or b"").rebuild(
        _span(found, "missing")["screenshots"]["on_failure"]
    )
    for box in REPEATED.values():
        assert _colours(picture.pixels, box) == {COVER}
    assert not {"artifacts/video.webm", "artifacts/diagnostic.zip"} & set(found.archive.paths())
    reason = "The {} of the run is not stored: a page showed a secret or sensitive value in clear."
    assert [line for line in _log(found) if "is not stored" in line] == [
        reason.format("video"),
        reason.format("diagnostic trace"),
    ]


def test_a_button_that_shows_the_password_still_shows_dots(site: str, tmp_path: Path) -> None:
    steps = [
        node("open", "web.goto", inputs={"url": site + "/toggle"}),
        _css("fill", "web.fill", "#password", value={"param": "password"}),
        _css("eye", "web.click", "#eye"),
        MISSING,
    ]
    logic = _logic(steps, parameters=({"name": "password", "type": "secret"},))
    found = _report(logic, tmp_path, secrets={"password": HIDDEN})
    assert found.run["exit"] == "failed"
    assert "artifacts/video.webm" in found.archive.paths()
    assert not [line for line in _log(found) if "is not stored" in line]


def test_a_sensitive_value_is_masked_in_the_trace_and_a_short_one_drops_it(
    site: str, tmp_path: Path
) -> None:
    def trace_of(value: str, folder: Path) -> report.Report:
        steps = [
            node("open", "web.goto", inputs={"url": site + "/login"}),
            _css("fill", "web.fill", "#plain", value={"value": value}, sensitive={"value": True}),
        ]
        logic = _logic(steps)
        logic["settings"]["artifacts"]["diagnostic_trace"] = "always"
        logic["settings"]["artifacts"]["network_log"] = "always"
        return _report(logic, folder)

    long = trace_of("badge 7731-K", tmp_path / "long")
    for name, content in _trace(long).items():
        assert b"7731-K" not in content, name
    assert "artifacts/network.har" in long.archive.paths()
    short = trace_of("77", tmp_path / "short")
    # A form sends so short a text in the address and in the fields of its request too.
    for name in ("diagnostic trace", "network log"):
        assert (
            f"The {name} of the run is not stored: a secret or sensitive value shorter "
            "than 4 characters cannot be masked in it." in _log(short)
        )
    assert not {"artifacts/diagnostic.zip", "artifacts/network.har"} & set(short.archive.paths())


KEPT = "tok-ZQ93-unique"
GIVEN = """
from alyvix import web

site = {site!r}
web.goto(site + "/token")
token = web.get_storage()["token"]
web.set_headers({{"X-Token": token}})
web.add_cookie("session", token)
web.set_storage("copy", token)
web.route("**/answer", body=token)
assert web.evaluate("fetch('/echo').then((answer) => answer.ok)")
assert web.evaluate("fetch('/answer').then((answer) => answer.text())") == token.reveal()
"""


def test_a_secret_that_a_step_gives_to_the_browser_is_in_no_artifact(
    site: str, tmp_path: Path
) -> None:
    logic = _logic([node("n1", "code.script")], policy="always")
    made = testcase.new(logic)
    made.archive.insert("code/n1.py", GIVEN.format(site=site).encode())
    outcome = Run(
        made, RunOptions(testcase_name="artifacts", report_dir=tmp_path), new_run_id()
    ).execute()
    assert outcome.report_path is not None
    found = report.read(outcome.report_path)
    assert found.run["exit"] == "ok", found.run.get("error_message")
    # A header, a cookie, an item of the storage and the body of a route: the value that was
    # read from the page as a secret stays a secret wherever it goes.
    for entry in found.archive.paths():
        assert KEPT.encode() not in (found.archive.get(entry) or b""), entry
    assert "artifacts/diagnostic.zip" in found.archive.paths()
    for name, content in _trace(found).items():
        assert KEPT.encode() not in content, name
    har = json.loads(found.archive.get("artifacts/network.har") or b"")
    (echo,) = [
        entry for entry in har["log"]["entries"] if entry["request"]["url"].endswith("/echo")
    ]
    headers = {header["name"].lower(): header["value"] for header in echo["request"]["headers"]}
    assert headers["x-token"] == "***"


def test_the_http_credentials_are_in_no_artifact_also_as_the_browser_sends_them(
    site: str, tmp_path: Path
) -> None:
    logic = _logic(
        [node("open", "web.goto", inputs={"url": site + "/echo?auth=1"})],
        policy="always",
        parameters=({"name": "password", "type": "secret"},),
    )
    logic["settings"]["browser"]["http_credentials"] = {
        "username": "ada",
        "password_parameter": "password",
    }
    found = _report(logic, tmp_path, secrets={"password": HIDDEN})

    assert found.run["exit"] == "ok", found.run.get("error_message")
    # The header of the request holds the user name and the password together, in base 64.
    sent = base64.b64encode(f"ada:{HIDDEN}".encode())
    for entry in found.archive.paths():
        content = found.archive.get(entry) or b""
        assert HIDDEN.encode() not in content and sent not in content, entry
    # The page of the test shows the headers it got, so it shows that text in clear: the
    # video and the trace, which would hold it, are not stored.
    assert len([line for line in _log(found) if "is not stored" in line]) == 2
    assert "artifacts/diagnostic.zip" not in found.archive.paths()
    assert "artifacts/video.webm" not in found.archive.paths()


def test_every_page_of_the_run_has_its_video(site: str, tmp_path: Path) -> None:
    steps = [
        node("open", "web.goto", inputs={"url": site + "/page"}),
        node("tab", "web.new_page", inputs={"url": {"value": site + "/login"}}),
    ]
    found = _report(_logic(steps, policy="always"), tmp_path)
    videos = sorted(path for path in found.archive.paths() if path.endswith(".webm"))
    assert videos == ["artifacts/video-2.webm", "artifacts/video.webm"]
    first, second = found.run["videos"]
    assert (first["file"], second["file"]) == ("video.webm", "video-2.webm")
    # A video begins with the first picture of its page: the first page opens while the
    # browser starts, the second one when its node opens it.
    began = {
        line["ref"]["node"]: line["start_offset_us"] + line["unmeasured_us"] for line in found.flow
    }
    assert 0 < first["start_us"] < second["start_us"]
    assert began["tab"] <= second["start_us"]
    for path in videos:
        assert (found.archive.get(path) or b"").startswith(b"\x1a\x45\xdf\xa3")


def test_a_secret_for_a_field_that_is_not_there_keeps_the_video_of_the_failure(
    site: str, tmp_path: Path
) -> None:
    fill = _css("fill", "web.fill", "#nowhere", value={"param": "password"})
    steps = [node("open", "web.goto", inputs={"url": site + "/login"}), {**fill, "timeout_ms": 500}]
    logic = _logic(steps, parameters=({"name": "password", "type": "secret"},))
    found = _report(logic, tmp_path, secrets={"password": HIDDEN})
    assert found.run["exit"] == "failed"
    # Nothing received the secret, so nothing can show it.
    assert "artifacts/video.webm" in found.archive.paths()
    assert not [line for line in _log(found) if "is not stored" in line]


def _code_report(
    source: str,
    folder: Path,
    *,
    exit: str = "failed",
    policy: str | None = None,
    on_success: bool = False,
) -> report.Report:
    """Run a test case of one code node, `code.script` unless the file has a `@node`
    function, with the secret parameter `password`, and read its report."""
    step = node("code", "code.script")
    if "@node" in source:
        step = node("code", "code.python", config={"inputs": [], "outputs": []})
    parameters = ({"name": "password", "type": "secret"},)
    logic = _logic([step], policy=policy, on_success=on_success, parameters=parameters)
    case = testcase.new(logic)
    case.archive.insert("code/code.py", source.encode())
    run_options = RunOptions(
        testcase_name="artifacts", report_dir=folder, secrets={"password": HIDDEN}
    )
    outcome = Run(case, run_options, new_run_id()).execute()
    if exit == "ok" and outcome.error_code == "browser_not_installed":
        pytest.skip("the browser of the code is not installed")
    assert outcome.exit == exit
    assert outcome.report_path is not None
    found = report.read(outcome.report_path)
    found.archive.verify()
    return found


def _failure_picture(found: report.Report) -> bytes:
    store = Store(found.archive.get("screenshots/run.axs") or b"")
    return store.rebuild(_span(found, "code")["screenshots"]["on_failure"]).pixels


RAW_PAGE = """
from alyvix import node, web

@node
def run(ctx) -> None:
    web.goto("{site}/repeat")
    page = web.raw_page()
    {typing}
    page.locator("#missing").click(timeout=300)
"""


def test_a_secret_that_code_fills_through_the_raw_page_is_covered_and_shows_dots(
    site: str, tmp_path: Path
) -> None:
    typing = 'page.locator("#plain").fill(ctx.params["password"].reveal())'
    found = _code_report(RAW_PAGE.format(site=site, typing=typing), tmp_path)
    assert _colours(_failure_picture(found), REPEATED["plain"]) == {COVER}
    # The field showed dots while the browser filmed it: the video is safe to store.
    assert "artifacts/video.webm" in found.archive.paths()
    assert not [line for line in _log(found) if "is not stored" in line]


def test_a_secret_that_code_types_with_the_keyboard_of_the_raw_page_drops_the_video(
    site: str, tmp_path: Path
) -> None:
    typing = 'page.locator("#plain").click(); page.keyboard.type(ctx.params["password"].reveal())'
    found = _code_report(RAW_PAGE.format(site=site, typing=typing), tmp_path)
    assert "artifacts/video.webm" not in found.archive.paths()
    assert [line for line in _log(found) if "is not stored" in line] == [
        "The video of the run is not stored: a page showed a secret or sensitive value in clear."
    ]


OWN_BROWSER = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.chromium.launch()
    page = browser.new_page(viewport={{"width": {width}, "height": {height}}})
    page.goto("{site}/repeat")
    page.locator("#plain").fill("{secret}")
    page.locator("#show").click()
    page.locator("#missing").click(timeout=300)
"""


def test_a_script_with_its_own_browser_gets_the_picture_of_its_failure_without_the_secret(
    site: str, tmp_path: Path
) -> None:
    source = OWN_BROWSER.format(site=site, secret=HIDDEN, width=WIDTH, height=HEIGHT)
    found = _code_report(source, tmp_path)
    picture = _failure_picture(found)
    # The field that got the secret, and the text of the page that repeats it.
    for box in REPEATED.values():
        assert _colours(picture, box) == {COVER}
    # The page showed the secret in clear while it was filmed: the video is not stored.
    assert "artifacts/video.webm" not in found.archive.paths()
    assert [line for line in _log(found) if "The video of the run is not stored" in line]


SCRIPT = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.{engine}.launch()
    context = browser.new_context()
    page = context.new_page()
    page.goto("{site}/page")
    page.locator("#ok").click()
    page.close()
    context.close()
    browser.close()
"""


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_the_browser_of_a_script_is_in_the_video_the_trace_and_the_picture_of_the_run(
    engine: str, site: str, tmp_path: Path
) -> None:
    source = SCRIPT.format(site=site, engine=engine)
    found = _code_report(source, tmp_path, exit="ok", policy="always", on_success=True)
    (video,) = found.run["videos"]
    assert video["file"] == "video.webm"
    assert (found.archive.get("artifacts/video.webm") or b"").startswith(b"\x1a\x45\xdf\xa3")
    # The video begins inside the node, before the first thing the script does to its page.
    (line,) = [line for line in found.flow if line["ref"]["node"] == "code"]
    began = line["start_offset_us"] + line["unmeasured_us"]
    first = min(span["start_offset_us"] for span in found.spans if span["kind"] == "detail")
    # The video is placed with the clock of the day, which before Python 3.13 moves in steps
    # of up to 16 ms on Windows.
    assert began < video["start_us"] <= first + line["unmeasured_us"] + 16_000
    assert "trace.trace" in _trace(found)
    har = json.loads(found.archive.get("artifacts/network.har") or b"{}")
    assert [entry["request"]["url"] for entry in har["log"]["entries"]] == [site + "/page"]
    # The browser is gone when the node ends: its picture was taken before it closed.
    store = Store(found.archive.get("screenshots/run.axs") or b"")
    assert _span(found, "code")["screenshots"] == {"on_success": 0}
    assert len(store) == 1
    assert not [line for line in _log(found) if "not stored" in line or "not recorded" in line]


def test_a_script_that_starts_a_browser_that_is_not_installed_says_how_to_install_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "none"))
    source = SCRIPT.format(site="http://127.0.0.1:9", engine="firefox")
    found = _code_report(source, tmp_path / "report")
    assert (found.run["error_code"], found.run["error_message"]) == (
        "browser_not_installed",
        "The browser firefox is not installed. Install it with: alyvix browsers install firefox",
    )


OWN_TRACE = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.chromium.launch()
    context = browser.new_context()
    context.tracing.start(screenshots=True)
    page = context.new_page()
    page.goto("{site}/page")
    context.tracing.stop(path=r"{trace}")
    browser.close()
"""


def test_a_script_that_records_a_trace_itself_keeps_it_and_the_run_says_so(
    site: str, tmp_path: Path
) -> None:
    trace = tmp_path / "own.zip"
    source = OWN_TRACE.format(site=site, trace=trace)
    found = _code_report(source, tmp_path / "report", exit="ok", policy="always")
    assert trace.read_bytes().startswith(b"PK\x03\x04")
    assert "artifacts/diagnostic.zip" not in found.archive.paths()
    assert [line for line in _log(found) if "records a diagnostic trace of its browser" in line]
    # The video of the page is still the one of the run.
    assert [video["file"] for video in found.run["videos"]] == ["video.webm"]


TWO_CONTEXTS = """
from playwright.sync_api import sync_playwright

from alyvix import node, web


@node
def run(ctx) -> None:
    web.goto("{site}/page")
    browser = web.raw_page().context.browser
    page = browser.new_page()
    page.goto("{site}/login")
    page.close()
    # The code leaves this one open: the run closes it with its browser.
    browser.new_page().goto("{site}/repeat")
"""


def test_the_contexts_that_code_makes_are_joined_with_the_recordings_of_the_run(
    site: str, tmp_path: Path
) -> None:
    found = _code_report(TWO_CONTEXTS.format(site=site), tmp_path, exit="ok", policy="always")
    videos = [video["file"] for video in found.run["videos"]]
    assert videos == ["video.webm", "video-2.webm", "video-3.webm"]
    starts = [video["start_us"] for video in found.run["videos"]]
    assert starts == sorted(starts)
    for name in videos:
        assert (found.archive.get("artifacts/" + name) or b"").startswith(b"\x1a\x45\xdf\xa3")
    # One trace for the viewer of the library: the parts of each context have its number.
    parts = sorted(name for name in _trace(found) if name.endswith(".trace"))
    assert parts == ["0-trace.trace", "1-trace.trace", "2-trace.trace"]
    har = json.loads(found.archive.get("artifacts/network.har") or b"{}")
    asked = [entry["request"]["url"] for entry in har["log"]["entries"]]
    assert asked == [site + path for path in ("/page", "/login", "/repeat")]


LEFT_OPEN = """
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    page = library.chromium.launch().new_page(
        viewport={{"width": {width}, "height": {height}}}
    )
    page.goto("{site}/login")
    page.locator("#plain").fill("{text}")
    {then}
"""


def test_a_script_that_fails_and_closes_nothing_keeps_its_video_and_its_picture(
    site: str, tmp_path: Path
) -> None:
    # No call of the library fails: the picture is the one of the page that the script left.
    source = LEFT_OPEN.format(
        site=site, text=HIDDEN, width=WIDTH, height=HEIGHT, then='raise ValueError("no")'
    )
    found = _code_report(source, tmp_path)
    # The field got the secret through the library and showed dots while it was filmed.
    assert _colours(_failure_picture(found), FIELDS["plain"]) == {COVER}
    assert [video["file"] for video in found.run["videos"]] == ["video.webm"]
    assert "artifacts/network.har" in found.archive.paths()
    assert not [line for line in _log(found) if "is not stored" in line]


def test_a_secret_that_a_script_types_with_the_keyboard_drops_its_video(
    site: str, tmp_path: Path
) -> None:
    then = f'page.keyboard.type("{HIDDEN}")\n    raise ValueError("no")'
    source = LEFT_OPEN.format(site=site, text="public", width=WIDTH, height=HEIGHT, then=then)
    found = _code_report(source, tmp_path)
    assert "artifacts/video.webm" not in found.archive.paths()
    assert [line for line in _log(found) if "The video of the run is not stored" in line]
