# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser of a run: start, settings, pages, the timing script, measures on the clock of
the browser, failures. The pages come from a small server on this machine (`conftest.py`).

The browser binaries must be installed: `alyvix browsers install`.
"""

import os
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from flows import DESCRIPTORS, START, document, graph, node
from playwright.sync_api import Error as LibraryError
from specs import validator_for

from alyvix.cli import main
from alyvix.flow import Interpreter, compile_testcase
from alyvix.nodes import builtin
from alyvix.perf import SpanRecorder
from alyvix.web import BrowserSettings, WebFailure, WebSession, WebTimeout, actions, browsers

_SPAN = validator_for("report.schema.json#/$defs/span")
_BROWSER = validator_for("report.schema.json#/$defs/run/properties/browser")

PAGES = {
    "/": "<title>Home</title><h1>Home</h1><a id='next' href='/slow'>Next</a>",
    # The answer of this page comes late.
    "/slow": "<title>Slow</title><h1>Slow</h1>",
    "/never": "<title>Never</title>",
    "/button": """<title>Button</title><script>
        const later = () => setTimeout(() => document.body.append('done'), 150);
        </script><button id="go" onclick="later()">Go</button>""",
    "/frame": "<title>Frame</title><iframe src='/'></iframe>",
    "/popup": "<title>Popup</title><a id='open' href='/' target='_blank'>Open</a>",
    # A page that tries to take the place of the timing object.
    "/hostile": """<title>Hostile</title><script>
        try { window.__alyvix_timing = { start: () => 0, end: () => ({ duration_ms: 1e9 }) }; }
        catch (error) {}
        try { window.__alyvix_timing.end = () => ({ duration_ms: 1e9, navigated: false }); }
        catch (error) {}
        </script><button id="go" onclick="document.body.append('done')">Go</button>""",
}
NO_SANDBOX = ("warning", "The browser was started without its sandbox.")
DELAYS = {"/slow": 0.25, "/never": 2.0}


# Start and settings ------------------------------------------------------------------------


def test_the_browser_starts_when_a_page_is_first_needed(
    session: WebSession, logs: list[tuple[str, str]]
) -> None:
    assert not session.started
    assert session.info() is None
    assert session.page.url == "about:blank"
    assert session.started
    info = session.info()
    _BROWSER.validate(info)
    assert info is not None
    assert (info["engine"], info["headless"]) == ("chromium", True)
    assert info["viewport"] == {"width": 1280, "height": 720}
    # Where the sandbox of the browser cannot start, the log says so before this line.
    assert logs[-1] == ("info", f"Browser started: chromium {info['version']}, headless.")
    assert logs[:-1] == [] if session.sandboxed else [NO_SANDBOX]


def test_the_settings_of_the_test_case_are_those_of_the_browser(site: str) -> None:
    settings = BrowserSettings.of_testcase(
        {
            "engine": "chromium",
            "viewport": {"width": 800, "height": 500},
            "device_scale_factor": 2,
            "locale": "it-IT",
            "timezone": "Europe/Rome",
            "color_scheme": "dark",
        }
    )
    session = WebSession(settings)
    try:
        session.page.goto(site + "/")
        seen = session.page.evaluate(
            """() => [
                innerWidth, innerHeight, devicePixelRatio, navigator.language,
                Intl.DateTimeFormat().resolvedOptions().timeZone,
                matchMedia('(prefers-color-scheme: dark)').matches,
            ]"""
        )
    finally:
        session.close()
    assert seen == [800, 500, 2, "it-IT", "Europe/Rome", True]


def test_a_browser_library_that_does_not_start_is_a_failure_with_the_way_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The program of the library ends at once: this interpreter takes its script for Python.
    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", sys.executable)
    session = WebSession(BrowserSettings())
    with pytest.raises(WebFailure) as raised:
        session.start()
    assert raised.value.code == "browser_start_failed"
    assert raised.value.message.startswith(
        "The browser could not be started: the browser library does not start on this computer."
    )
    assert not session.started
    session.close()


def test_a_browser_that_is_not_installed_is_a_failure_with_the_way_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path))
    session = WebSession(BrowserSettings())
    with pytest.raises(WebFailure) as raised:
        session.start()
    assert raised.value.code == "browser_not_installed"
    assert raised.value.message == (
        "The browser chromium is not installed. Install it with: alyvix browsers install chromium"
    )
    assert not session.started
    # The session can be closed, and closed again.
    session.close()
    session.close()


def test_an_unknown_browser_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown browser"):
        WebSession(BrowserSettings(engine="lynx"))


class _NoSandbox:
    """A launcher whose browser starts only without its sandbox."""

    def __init__(self) -> None:
        self.calls: list[bool | None] = []
        self.browser: Any = object()

    def launch(self, *, headless: bool, chromium_sandbox: bool | None = None) -> Any:
        self.calls.append(chromium_sandbox)
        if chromium_sandbox:
            raise LibraryError("No usable sandbox!")
        return self.browser


def test_the_browser_starts_without_its_sandbox_when_it_must_and_says_so(
    logs: list[tuple[str, str]],
) -> None:
    session = WebSession(
        BrowserSettings(), log=lambda level, message: logs.append((level, message))
    )
    launcher = _NoSandbox()
    assert session._launch(launcher) is launcher.browser
    assert launcher.calls == [True, False]
    assert logs == [NO_SANDBOX]
    assert not session.sandboxed


def test_a_browser_that_is_not_installed_is_not_tried_without_its_sandbox() -> None:
    class _Missing:
        calls = 0

        def launch(self, *, headless: bool, chromium_sandbox: bool | None = None) -> Any:
            self.calls += 1
            raise LibraryError("Executable doesn't exist at /somewhere/chrome")

    launcher = _Missing()
    with pytest.raises(LibraryError):
        WebSession(BrowserSettings())._launch(launcher)
    assert launcher.calls == 1


class _Broken:
    """A launcher whose browser never starts."""

    def launch(self, *, headless: bool, chromium_sandbox: bool | None = None) -> Any:
        raise LibraryError("Target page, context or browser has been closed")


class _Sandboxed:
    """A launcher whose browser starts with its sandbox."""

    def __init__(self) -> None:
        self.browser: Any = MagicMock()

    def launch(self, *, headless: bool, chromium_sandbox: bool | None = None) -> Any:
        return self.browser


def test_the_check_of_the_browser_says_whether_it_starts_and_with_its_sandbox(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def checked(launcher: object) -> tuple[int, str]:
        library = SimpleNamespace(chromium=launcher)
        monkeypatch.setattr(WebSession, "_playwright", lambda _: library)
        code = main(["browsers", "check"])
        captured = capfd.readouterr()
        return code, captured.out + captured.err

    code, said = checked(_Sandboxed())
    assert (code, said) == (0, "The browser starts with its sandbox.\n")
    no_sandbox = _NoSandbox()
    no_sandbox.browser = MagicMock()
    code, said = checked(no_sandbox)
    assert (code, no_sandbox.calls) == (3, [True, False])
    assert said.endswith("The browser starts only without its sandbox.\n")
    code, said = checked(_Broken())
    assert code == 1
    assert said.endswith("The browser does not start: The browser could not be started.\n")


def test_the_check_of_a_browser_that_is_not_installed_says_how_to_install_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert main(["browsers", "check"]) == 1
    assert capfd.readouterr().err.endswith(
        "The browser does not start: The browser chromium is not installed. Install it "
        "with: alyvix browsers install chromium\n"
    )


def test_the_check_of_the_installed_browser_starts_it(monkeypatch: pytest.MonkeyPatch) -> None:
    # The browsers of the data folder, whatever a test before this one set.
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    # Where the sandbox cannot start (a container with the default system call filter, a
    # root user) the browser starts without it.
    assert main(["browsers", "check"]) in (0, 3)


# Pages -------------------------------------------------------------------------------------


def test_a_page_that_the_page_opens_becomes_the_current_page(
    session: WebSession, site: str
) -> None:
    first = session.page
    first.goto(site + "/popup")
    first.click("#open")
    opened = [site + "/popup", site + "/"]
    # The browser tells of the new page some time after the click, more on a busy machine.
    for _ in range(50):
        if [page.url for page in session.pages()] == opened:
            break
        first.wait_for_timeout(100)
    assert session.page is not first
    assert [page.url for page in session.pages()] == opened
    # When the current page closes, the last open page is the current one.
    session.page.close()
    assert session.page is first
    session.activate(first)
    first.close()
    assert session.page.url == "about:blank"


def test_every_page_and_frame_has_the_timing_script(session: WebSession, site: str) -> None:
    page = session.page
    page.goto(site + "/frame")
    assert [frame.evaluate("typeof window.__alyvix_timing.start") for frame in page.frames] == [
        "function",
        "function",
    ]
    # The page does not see it among its own names.
    assert page.evaluate("Object.keys(window).includes('__alyvix_timing')") is False


# Timing ------------------------------------------------------------------------------------


def test_an_action_in_one_document_is_measured_on_the_clock_of_the_browser(
    session: WebSession, site: str
) -> None:
    session.page.goto(site + "/button")

    def click_and_wait(page: Any) -> str:
        page.click("#go")
        page.wait_for_function("document.body.innerText.includes('done')")
        return "clicked"

    result, timing = session.timed(click_and_wait)
    assert result == "clicked"
    assert timing.navigated is False
    assert timing.browser_ms is not None
    # The page waits 150 ms before it writes the text.
    assert 140 <= timing.browser_ms <= timing.wall_ms + 50
    assert timing.wall_ms < 5000
    # The marks of the measure are not left in the page.
    assert session.page.evaluate("performance.getEntriesByType('mark').length") == 0


@pytest.mark.parametrize("until", ["domcontentloaded", "load", "networkidle"])
def test_a_navigation_is_measured_with_the_timing_of_the_new_document(
    session: WebSession, site: str, until: str
) -> None:
    timing = actions.goto(session, site + "/slow", wait_until=until, timeout_ms=10_000)
    assert timing.navigated is True
    assert timing.browser_ms is not None
    # The server waits 250 ms before it answers.
    assert 240 <= timing.browser_ms <= timing.wall_ms + 50
    assert session.page.title() == "Slow"


def test_a_click_that_navigates_is_measured_as_a_navigation(session: WebSession, site: str) -> None:
    session.page.goto(site + "/")

    def follow(page: Any) -> None:
        page.click("#next")
        page.wait_for_url("**/slow", wait_until="domcontentloaded")

    _, timing = session.timed(follow, until="domcontentloaded")
    assert timing.navigated is True
    assert timing.browser_ms is not None
    assert timing.browser_ms >= 240


def test_the_measure_of_a_navigation_ends_with_the_event_the_action_waited_for(
    session: WebSession, site: str
) -> None:
    def open_and_stay(page: Any) -> None:
        page.goto(site + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(400)

    _, timing = session.timed(open_and_stay, until="domcontentloaded")
    assert timing.browser_ms is not None
    # The 400 ms after the event are not in the measure.
    assert timing.browser_ms <= timing.wall_ms - 300
    # An action that waits for something else is measured until it is over.
    _, timing = session.timed(open_and_stay)
    assert timing.browser_ms is not None
    assert timing.browser_ms >= 400


def test_there_is_no_measure_when_nothing_was_started_in_the_document(
    session: WebSession, site: str
) -> None:
    page = session.page
    page.goto(site + "/")
    end = "(origin) => window.__alyvix_timing.end(origin, '')"
    assert page.evaluate(end, page.evaluate("performance.timeOrigin")) is None
    # Another time origin: the document is not the one where the action began.
    assert page.evaluate(end, 1)["navigated"] is True


def test_a_page_cannot_change_the_measure(session: WebSession, site: str) -> None:
    session.page.goto(site + "/hostile")
    _, timing = session.timed(lambda page: page.click("#go"))
    assert timing.browser_ms is not None
    assert timing.browser_ms < 5000


@pytest.mark.parametrize(
    "answer",
    [
        {"duration_ms": -1},
        {"duration_ms": float("inf")},
        {"duration_ms": "12"},
        {"duration_ms": True},
        5,
    ],
)
def test_an_answer_of_the_page_that_is_not_a_sane_number_is_dropped(
    session: WebSession, site: str, monkeypatch: pytest.MonkeyPatch, answer: object
) -> None:
    session.page.goto(site + "/")
    monkeypatch.setattr("alyvix.web.session._evaluate", lambda page, expression, argument: answer)
    _, timing = session.timed(lambda page: page.title())
    assert (timing.browser_ms, timing.navigated) == (None, False)


def test_a_page_that_closes_gives_only_the_time_of_the_program(
    session: WebSession, site: str
) -> None:
    session.page.goto(site + "/")
    _, timing = session.timed(lambda page: page.close())
    assert timing.browser_ms is None
    assert timing.wall_ms >= 0


def test_the_timing_script_keeps_the_entries_that_only_an_observer_gets(
    session: WebSession, site: str
) -> None:
    session.page.goto(site + "/", wait_until="load")
    session.page.wait_for_function(
        "window.__alyvix_timing.take.length === 0 && "
        "performance.getEntriesByType('paint').length > 0"
    )
    taken = session.page.evaluate("__alyvix_timing.take()")
    assert "paint" in {entry["entryType"] for entry in taken}
    # Taking them empties the buffer. A slow machine may have a new entry by now (a long
    # frame), never one that was taken.
    again = session.page.evaluate("window.__alyvix_timing.take()")
    assert all(entry not in taken for entry in again)


# Failures ----------------------------------------------------------------------------------


def test_a_step_that_takes_too_long_is_a_timeout(session: WebSession, site: str) -> None:
    started = time.monotonic()
    with pytest.raises(WebTimeout) as raised:
        actions.goto(session, site + "/never", timeout_ms=300)
    assert time.monotonic() - started < 4
    assert raised.value.code == "web_timeout"
    assert raised.value.message == "The page did not finish loading within 0.3 seconds."
    assert raised.value.timed_out
    with pytest.raises(WebTimeout) as raised:
        session.timed(lambda page: page.click("#nothing", timeout=200))
    assert raised.value.message == "The browser did not finish this step in its time."


def test_a_certificate_that_nobody_trusts_is_refused_unless_the_test_case_accepts_it(
    session: WebSession, secure_site: str
) -> None:
    with pytest.raises(WebFailure) as raised:
        actions.goto(session, secure_site + "/", timeout_ms=5000)
    assert raised.value.code == "navigation_failed"
    assert raised.value.message == "The page could not be opened (ERR_CERT_AUTHORITY_INVALID)."
    with pytest.raises(WebFailure) as raised:
        actions.request(session, secure_site + "/echo", timeout_ms=5000)
    assert raised.value.code == "request_failed"
    session.close()

    logs: list[tuple[str, str]] = []
    browser = {
        "engine": "chromium",
        "viewport": {"width": 800, "height": 600},
        "device_scale_factor": 1,
        "locale": "en-US",
        "ignore_certificate_errors": True,
    }
    trusting = WebSession(
        BrowserSettings.of_testcase(browser), log=lambda level, line: logs.append((level, line))
    )
    try:
        # The client of the requests comes first: it says the same line, and only once.
        status, _, _ = actions.request(trusting, secure_site + "/echo", timeout_ms=5000)
        actions.goto(trusting, secure_site + "/", timeout_ms=5000)
        assert (status, trusting.page.title()) == (200, "Home")
    finally:
        trusting.close()
    unchecked = "The certificates of the sites are not checked: the test case says so."
    assert logs.count(("warning", unchecked)) == 1


def test_the_user_agent_and_the_http_credentials_come_from_the_test_case(site: str) -> None:
    browser = {
        "engine": "chromium",
        "viewport": {"width": 800, "height": 600},
        "device_scale_factor": 1,
        "locale": "en-US",
        "user_agent": "Probe/3.0",
        "http_credentials": {"username": "ada", "password_parameter": "password"},
    }
    settings = BrowserSettings.of_testcase(browser, secrets={"password": "basic-pass-4410"})
    assert settings.user_agent == "Probe/3.0"
    assert settings.http_credentials is not None
    assert settings.http_credentials[1].reveal() == "basic-pass-4410"
    assert not settings.log_page_messages
    # A run without the value of the secret has no credentials.
    assert BrowserSettings.of_testcase(browser).http_credentials is None
    made = WebSession(settings)
    try:
        # The password is a private text of the run, as a secret that went into a field.
        assert "basic-pass-4410" in made.private_texts
        actions.goto(made, site + "/echo?auth=1", timeout_ms=5000)
        sent = made.page.evaluate("JSON.parse(document.body.innerText).headers")
        assert sent["user-agent"] == "Probe/3.0"
        assert sent["authorization"].startswith("Basic ")
    finally:
        made.close()


MESSAGES = """<title>Messages</title><script>
    console.log('hello ' + 'page-secret-' + '5512');
    console.error('x'.repeat(600));
    setTimeout(() => { throw new Error('boom'); }, 0);
    </script>"""


def test_the_messages_of_the_pages_go_to_the_log_only_when_the_test_case_asks(
    session: WebSession, logs: list[tuple[str, str]]
) -> None:
    session.page.set_content(MESSAGES)
    session.page.wait_for_timeout(100)
    assert not [line for _, line in logs if "of the page" in line]
    session.close()

    told: list[tuple[str, str]] = []
    made = WebSession(
        BrowserSettings(log_page_messages=True),
        log=lambda level, line: told.append((level, line)),
        private=["page-secret-5512"],
    )
    try:
        made.page.set_content(MESSAGES)
        made.page.wait_for_timeout(100)
        made.page.evaluate("for (let n = 0; n < 250; n++) { console.log('line ' + n); }")
        made.page.wait_for_timeout(200)
    finally:
        made.close()
    page_lines = [entry for entry in told if "of the page: " in entry[1]]
    # A secret is masked, a long message is cut.
    assert page_lines[:3] == [
        ("info", "A message of the page: hello ***"),
        ("warning", "A message of the page: " + "x" * 500 + "..."),
        ("warning", "An error of the page: boom"),
    ]
    assert len(page_lines) == 200
    assert (
        told.count(("info", "The next messages of the pages are not in the log of the run.")) == 1
    )


def test_a_browser_that_was_warmed_up_has_a_page_and_can_still_be_emulated(
    session: WebSession, site: str
) -> None:
    session.warm_up()
    assert session.started
    first = session.start()
    assert len(first.pages) == 1
    # Nothing used the page: the context is made again with the new settings.
    session.emulate(locale="it-IT")
    assert session.start() is not first
    assert len(session.start().pages) == 1
    actions.goto(session, site + "/", timeout_ms=5000)
    assert session.page.evaluate("navigator.language") == "it-IT"
    with pytest.raises(WebFailure) as raised:
        session.emulate(locale="de-DE")
    assert raised.value.code == "browser_started"


def test_a_page_that_cannot_be_opened_is_a_failure_that_says_why(session: WebSession) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    with pytest.raises(WebFailure) as raised:
        actions.goto(session, f"http://127.0.0.1:{closed_port}/", timeout_ms=5000)
    assert raised.value.code == "navigation_failed"
    assert raised.value.message == "The page could not be opened (ERR_CONNECTION_REFUSED)."


def test_what_the_library_says_is_not_in_the_message(session: WebSession, site: str) -> None:
    session.page.goto(site + "/")
    with pytest.raises(WebFailure) as raised:
        session.timed(lambda page: page.click("a >> nonsense=1"))
    assert (raised.value.code, raised.value.message) == (
        "web_error",
        "The browser could not do this step.",
    )


@pytest.mark.parametrize(
    ("url", "until", "code"),
    [("", "load", "url_empty"), ("http://127.0.0.1/", "ready", "wait_until_invalid")],
)
def test_goto_checks_what_it_is_given(session: WebSession, url: str, until: str, code: str) -> None:
    with pytest.raises(WebFailure) as raised:
        actions.goto(session, url, wait_until=until, timeout_ms=1000)
    assert raised.value.code == code
    assert not session.started


# From a node to the report -----------------------------------------------------------------


def run_goto(
    url: str, *, timing_source: str = "browser", **fields: Any
) -> tuple[SpanRecorder, list[dict[str, Any]]]:
    main_graph = graph(
        [START, node("open", "web.goto", inputs={"url": url}, **fields)], ["start.then -> open"]
    )
    testcase = document(main_graph)
    testcase["settings"]["measures"]["timing_source"] = timing_source
    program = compile_testcase(testcase)
    recorder = SpanRecorder(program, DESCRIPTORS, name="case")
    session = WebSession(
        BrowserSettings.of_testcase(testcase["settings"]["browser"]), log=recorder.runtime_log
    )
    try:
        Interpreter(
            program,
            DESCRIPTORS,
            builtin(),
            observer=recorder,
            services={SpanRecorder: recorder, WebSession: session},
        ).run()
    finally:
        session.close()
    for span in recorder.spans:
        _SPAN.validate(span)
    return recorder, [span for span in recorder.spans if span["kind"] == "node"]


def test_a_web_node_gives_a_span_on_the_clock_of_the_browser(site: str) -> None:
    recorder, (span,) = run_goto(site + "/slow")
    assert (span["name"], span["status"], span["timing_source"]) == ("Go to open", "ok", "browser")
    assert span["attributes"] == {"url": site + "/slow"}
    assert 240_000 <= span["duration_us"] <= span["wall_us"]
    assert recorder.exit == "ok"
    assert {line["source"] for line in recorder.logs} == {"runtime"}
    assert recorder.logs[-1]["level"] == "info"
    assert recorder.logs[-1]["message"].startswith("Browser started: chromium ")


def test_a_test_case_can_ask_for_the_clock_of_the_program(site: str) -> None:
    _, (span,) = run_goto(site + "/slow", timing_source="wall")
    assert span["timing_source"] == "wall"
    assert span["duration_us"] == span["wall_us"]


def test_a_timeout_of_a_web_node_is_charged_to_the_node(site: str) -> None:
    recorder, (span,) = run_goto(site + "/never", timeout_ms=300)
    assert (span["status"], span["error_code"], span["timeout_ms"]) == (
        "timed_out",
        "web_timeout",
        300,
    )
    assert span["error_message"].startswith("The page did not finish loading within 0.")
    assert span["timing_source"] == "wall"
    assert recorder.exit == "failed"


# The browser binaries ----------------------------------------------------------------------


def test_the_data_folder_is_the_one_of_the_user_or_the_one_that_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("ALYVIX_DATA_DIR", raising=False)
    assert browsers.data_dir().name == "alyvix-alpha"
    assert browsers.data_dir().is_absolute()
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path))
    assert browsers.browsers_dir() == tmp_path / "browsers"


def test_the_browsers_that_a_python_brings_are_used_until_the_user_installs_some(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    brought = tmp_path / "python" / "browsers"
    (brought / "chromium-1255").mkdir(parents=True)
    (brought / "ffmpeg-1013").mkdir()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "python"))
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert browsers.browsers_dir() == brought
    commands: list[list[str]] = []

    def installer(command: list[str], *, check: bool) -> SimpleNamespace:
        commands.append(command)
        (tmp_path / "data" / "browsers").mkdir(parents=True)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("subprocess.run", installer)
    # An install goes to the folder of the user, with the browser that was brought.
    assert browsers.install(["firefox"])
    assert commands[0][-2:] == ["firefox", "chromium"]
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "data" / "browsers")
    assert browsers.browsers_dir() == tmp_path / "data" / "browsers"


def test_the_binaries_are_installed_when_every_folder_of_the_installer_is_complete(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folders = [tmp_path / "browsers" / name for name in ("chromium-1255", "ffmpeg-1013")]
    listing = "".join(
        f"Browser {number}\n  Install location:    {folder}\n  Download url: https://x\n\n"
        for number, folder in enumerate(folders)
    )
    calls: list[tuple[list[str], str | None]] = []
    done = SimpleNamespace(returncode=0, stdout=listing)

    def lister(command: list[str], **_: object) -> SimpleNamespace:
        calls.append((command, os.environ.get("PLAYWRIGHT_BROWSERS_PATH")))
        return done

    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("subprocess.run", lister)
    # No folder yet, then one complete and one that a download left half written.
    assert main(["browsers", "installed"]) == 1
    for folder in folders:
        folder.mkdir(parents=True)
    (folders[0] / "INSTALLATION_COMPLETE").touch()
    assert main(["browsers", "installed", "firefox"]) == 1
    assert capsys.readouterr().err == (
        "The browser binaries are not installed. Install them with: alyvix browsers install "
        "chromium\n"
        "The browser binaries are not installed. Install them with: alyvix browsers install "
        "firefox\n"
    )
    (folders[1] / "INSTALLATION_COMPLETE").touch()
    assert main(["browsers", "installed"]) == 0
    assert capsys.readouterr().out == "The browser binaries are installed.\n"
    start = [sys.executable, "-P", "-m", "playwright", "install", "--dry-run"]
    assert calls == [
        ([*start, "chromium"], str(tmp_path / "browsers")),
        ([*start, "firefox"], str(tmp_path / "browsers")),
        ([*start, "chromium"], str(tmp_path / "browsers")),
    ]
    # An installer that fails or names no folder: not installed.
    done.returncode = 1
    assert not browsers.installed()
    done.returncode, done.stdout = 0, ""
    assert not browsers.installed()
    with pytest.raises(SystemExit):
        main(["browsers", "installed", "lynx"])


def test_the_real_installer_names_the_folders_of_the_binaries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The browsers of the data folder, which the tests of this file need anyway.
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert browsers.installed()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert not browsers.installed()


def test_the_install_command_runs_the_installer_in_this_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[list[str], str | None]] = []

    class _Done:
        returncode = 0

    def fake_run(command: list[str], *, check: bool) -> _Done:
        calls.append((command, os.environ.get("PLAYWRIGHT_BROWSERS_PATH")))
        return _Done()

    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("subprocess.run", fake_run)
    assert main(["browsers", "install"]) == 0
    assert main(["browsers", "install", "firefox", "webkit", "--with-deps"]) == 0
    start = [sys.executable, "-P", "-m", "playwright", "install"]
    assert calls == [
        ([*start, "chromium"], str(tmp_path / "browsers")),
        ([*start, "firefox", "webkit", "--with-deps"], str(tmp_path / "browsers")),
    ]
    _Done.returncode = 1
    assert main(["browsers", "install"]) == 1
    assert capsys.readouterr().err == "The browsers could not be installed.\n"
    with pytest.raises(SystemExit):
        main(["browsers", "install", "lynx"])


def test_a_private_text_inside_a_frame_is_covered_in_a_picture() -> None:
    made = WebSession(BrowserSettings(), private=["frame-secret-9917"])
    try:
        page = made.page
        page.set_content(
            "<h1>Key</h1><iframe srcdoc='<p>frame-secret-9917</p>' title='inner'></iframe>"
        )
        page.frame_locator("iframe").get_by_text("frame-secret-9917").wait_for()
        assert made.screenshot(page, timeout_ms=5000) != page.screenshot()
    finally:
        made.close()
