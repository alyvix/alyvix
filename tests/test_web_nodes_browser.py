# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The web nodes that start, set or close the browser, or that need none. Each test has a
browser session of its own, which starts only when a step needs a page."""

import base64
import json
import logging
import socket
from pathlib import Path
from typing import Any

import pytest
from flows import node
from web_cases import css, goto, lit, run, script, step

from alyvix.flow import Secret
from alyvix.web import BrowserSettings, WebFailure, WebSession, actions

HIDDEN = "basic-pass-7731"
PAGES = {
    "/": "<title>Home</title><h1>Home</h1>",
    "/second": "<title>Second</title><h1>Second</h1>",
    "/mobile": "<meta name='viewport' content='width=device-width'><title>Mobile</title>",
    "/touch": """<meta name='viewport' content='width=device-width'><title>Touch</title>
        <p id="log"></p>
        <button id="target" style="position:absolute;top:100px"
            ontouchstart="event.stopPropagation(); log.textContent += 'target;'">Target</button>
        <script>
            document.addEventListener('touchstart', () => { log.textContent += 'page;'; });
        </script>""",
}


# Inputs, browser and context ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "inputs", "code"),
    [
        ("web.wait_for", {"state": "gone"}, "state_invalid"),
        ("web.assert_text", {"expected": "x", "match": "like"}, "match_invalid"),
        ("web.assert_text", {"expected": "(", "match": "pattern"}, "pattern_invalid"),
        ("web.click", {"button": "fourth"}, "button_invalid"),
        ("web.click", {"modifiers": ["Hyper"]}, "modifier_invalid"),
        ("web.click", {"position": lit({"x": "1", "y": 2})}, "position_invalid"),
        ("web.type", {"value": "x", "delay_ms": -1}, "delay_invalid"),
        ("web.press", {"key": ""}, "key_empty"),
        ("web.get_attribute", {"name": ""}, "name_empty"),
    ],
)
def test_a_node_checks_what_it_is_given(
    session: WebSession, kind: str, inputs: dict[str, Any], code: str
) -> None:
    done = run(session, [step("check", kind, locator=css("h1"), **inputs)])
    assert done.failure("check")[:2] == ("failed", code)
    # The node checks its inputs before it needs the browser.
    assert not session.started


def test_close_browser_ends_the_browser_and_a_later_step_starts_it_again(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            goto(site, "/"),
            step("close", "web.close_browser"),
            step("page", "web.close_page"),
            goto(site, "/second", "again"),
        ],
    )
    assert done.recorder.exit == "ok"
    assert session.page.title() == "Second"
    session.close()
    # What the report says about the browser is still known after it closed.
    assert session.info() is not None


def test_emulate_changes_the_context_before_the_browser_starts(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            step(
                "phone",
                "web.emulate",
                device="iPhone 13",
                locale="it-IT",
                timezone="Asia/Tokyo",
                color_scheme="dark",
            ),
            goto(site, "/mobile"),
            script(
                "seen",
                "[innerWidth, devicePixelRatio, navigator.language,"
                " Intl.DateTimeFormat().resolvedOptions().timeZone,"
                " matchMedia('(prefers-color-scheme: dark)').matches,"
                " /iPhone/.test(navigator.userAgent)]",
            ),
            step("size", "web.set_viewport", width=500, height=400),
            script("width", "innerWidth"),
        ],
        ["seen.result => r1", "width.result => r2"],
    )
    assert done.seen == [[390, 3, "it-IT", "Asia/Tokyo", True, True], 500]
    # The library fixes these settings when it makes the context of the browser.
    late = run(session, [step("late", "web.emulate", locale="de-DE")])
    assert late.ended()[0] == "browser_started"
    info = session.info()
    assert info is not None
    assert info["viewport"] == {"width": 390, "height": 664}


def test_emulate_refuses_a_device_it_does_not_know(session: WebSession) -> None:
    done = run(session, [step("phone", "web.emulate", device="Nokia 3310")])
    assert done.ended() == ("device_unknown", "The browser does not know this device.")
    assert not session.started


def test_emulate_gives_a_user_agent_and_http_credentials_with_a_secret_password(
    session: WebSession, site: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    done = run(
        session,
        [
            step(
                "agent",
                "web.emulate",
                user_agent="Probe/1.0",
                http_username="ada",
                http_password={"param": "password"},
            ),
            goto(site, "/echo?auth=1"),
            script("sent", "JSON.parse(document.body.innerText).headers"),
        ],
        ["sent.result => r"],
        parameters=[{"name": "password", "type": "secret"}],
        secrets={"password": HIDDEN},
    )
    assert done.recorder.exit == "ok", done.ended()
    (headers,) = done.seen
    assert isinstance(headers, dict)
    assert headers["user-agent"] == "Probe/1.0"
    assert (
        headers["authorization"] == "Basic " + base64.b64encode(f"ada:{HIDDEN}".encode()).decode()
    )
    assert HIDDEN not in caplog.text
    assert HIDDEN not in repr(done.recorder.spans) + repr(done.recorder.logs)


def test_http_credentials_need_a_user_name_and_a_secret_password(session: WebSession) -> None:
    done = run(session, [step("half", "web.emulate", http_username="ada")])
    assert done.ended() == (
        "credentials_invalid",
        "The HTTP credentials need a user name and a password, and the password must be a secret.",
    )
    assert not session.started


def test_tap_touches_the_page_of_a_device_with_a_touch_screen(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            step("phone", "web.emulate", device="iPhone 13"),
            goto(site, "/touch"),
            step("element", "web.tap", locator=css("#target")),
            step("point", "web.tap", position=lit({"x": 5, "y": 5})),
            step("log", "web.get_text", locator=css("#log")),
        ],
        ["log.text => r"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == ["target;page;"]


def test_a_pdf_needs_chromium_without_a_window() -> None:
    other = WebSession(BrowserSettings(engine="firefox"))
    with pytest.raises(WebFailure) as raised:
        actions.pdf(other)
    assert (raised.value.code, raised.value.message) == (
        "pdf_not_supported",
        "Only Chromium without a window (headless) can make a PDF.",
    )
    assert not other.started


# Context settings --------------------------------------------------------------------------


def test_the_settings_of_the_context_change_while_the_browser_runs(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            goto(site, "/"),
            step("allow", "web.set_permissions", permissions=["geolocation"]),
            step("where", "web.set_geolocation", latitude=45.5, longitude=9.25, accuracy=10.0),
            script(
                "position",
                "new Promise((done) => navigator.geolocation.getCurrentPosition("
                "(found) => done([found.coords.latitude, found.coords.longitude])))",
            ),
            step("headers", "web.set_headers", headers=lit({"X-Probe": "yes"})),
            script("sent", "fetch('/echo').then((answer) => answer.json())"),
            step("print", "web.emulate_media", media="print", color_scheme="dark"),
            script(
                "media",
                "[matchMedia('print').matches, matchMedia('(prefers-color-scheme: dark)').matches]",
            ),
            step("offline", "web.set_offline"),
            script("online", "navigator.onLine"),
            step("online_again", "web.set_offline", offline=False),
            step("none", "web.set_permissions"),
        ],
        ["position.result => r1", "sent.result => r2", "media.result => r3", "online.result => r4"],
    )
    assert done.recorder.exit == "ok", done.ended()
    position, sent, media, online = done.seen
    assert position == [45.5, 9.25]
    assert isinstance(sent, dict) and sent["headers"]["x-probe"] == "yes"
    assert (media, online) == ([True, True], False)


@pytest.mark.parametrize(
    ("kind", "inputs", "code"),
    [
        ("web.set_geolocation", {"latitude": 91.0, "longitude": 0.0}, "position_invalid"),
        ("web.set_geolocation", {"latitude": 1.0}, "position_invalid"),
        ("web.set_permissions", {"permissions": ["telepathy"]}, "permission_invalid"),
        ("web.emulate_media", {"media": "paper"}, "media_invalid"),
        ("web.clock", {"action": "pause_at"}, "time_missing"),
        ("web.clock", {"action": "run_for", "duration_ms": -1}, "duration_invalid"),
        ("web.clock", {"action": "rewind"}, "action_invalid"),
    ],
)
def test_a_setting_of_the_context_checks_what_it_is_given(
    session: WebSession, kind: str, inputs: dict[str, Any], code: str
) -> None:
    done = run(session, [step("set", kind, **inputs)])
    assert done.ended()[0] == code


def test_the_clock_of_the_pages_is_driven_by_the_test(session: WebSession, site: str) -> None:
    done = run(
        session,
        [
            step("install", "web.clock", action="install", time="2030-01-01T00:00:00Z"),
            goto(site, "/"),
            step("pause", "web.clock", action="pause_at", time="2030-01-01T10:00:00Z"),
            script("paused", "new Date().toISOString()"),
            step("forward", "web.clock", action="fast_forward", duration_ms=60000),
            script("later", "new Date().toISOString()"),
            step("fixed", "web.clock", action="set_fixed_time", time="2031-05-06T07:08:09Z"),
            script("fixed_at", "new Date().toISOString()"),
        ],
        ["paused.result => r1", "later.result => r2", "fixed_at.result => r3"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == [
        "2030-01-01T10:00:00.000Z",
        "2030-01-01T10:01:00.000Z",
        "2031-05-06T07:08:09.000Z",
    ]


# Cookies and storage -----------------------------------------------------------------------


def test_cookies_are_given_read_as_secrets_and_cleared(session: WebSession, site: str) -> None:
    done = run(
        session,
        [
            goto(site, "/"),
            step("add", "web.add_cookie", name="flavour", value="chocolate"),
            script("sent", "fetch('/echo').then((answer) => answer.json())"),
            step("read", "web.get_cookies"),
            step("clear", "web.clear_cookies", name="flavour"),
            step("left", "web.get_cookies", url=site + "/"),
        ],
        ["sent.result => r1", "read.cookies => r2", "left.cookies => r3"],
    )
    assert done.recorder.exit == "ok", done.ended()
    sent, read, left = done.seen
    assert isinstance(sent, dict) and sent["headers"]["cookie"] == "flavour=chocolate"
    # The answer of /echo gave a cookie too.
    assert read == {"flavour": Secret("chocolate"), "visit": Secret("1")}
    assert left == {"visit": Secret("1")}
    # The report has the names of the cookies, never their values.
    shown = [value["value"] for value in done.recorder.values if value["name"] == "r2"]
    assert shown == [{"flavour": "***", "visit": "***"}]
    assert done.span("add")["attributes"] == {"name": "flavour"}


def test_the_storage_of_the_page_and_the_storage_state_of_the_browser(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            goto(site, "/"),
            step("local", "web.set_storage", name="theme", value="dark"),
            # `kind` is also the argument of `step` that names the node type.
            node(
                "session",
                "web.set_storage",
                inputs={"kind": "session", "name": "step", "value": "2"},
            ),
            step("cookie", "web.add_cookie", name="flavour", value="chocolate"),
            step("read", "web.get_storage"),
            node("read_session", "web.get_storage", inputs={"kind": "session"}),
            step("save", "web.save_storage_state"),
            step("forget", "web.clear_storage"),
            node("forget_session", "web.clear_storage", inputs={"kind": "session", "name": "step"}),
            step("no_cookies", "web.clear_cookies"),
            step("empty", "web.get_storage"),
            step("load", "web.load_storage_state"),
            step("again", "web.get_storage"),
            step("cookies", "web.get_cookies"),
        ],
        [
            "read.items => r1",
            "read_session.items => r2",
            "empty.items => r3",
            "again.items => r4",
            "cookies.cookies => r5",
            "save.path => r6",
        ],
        links=["save.path => load.file"],
    )
    assert done.recorder.exit == "ok", done.ended()
    read, read_session, empty, again, cookies, path = done.seen
    assert read == {"theme": Secret("dark")}
    assert read_session == {"step": Secret("2")}
    assert (empty, again) == ({}, {"theme": Secret("dark")})
    assert cookies == {"flavour": Secret("chocolate")}
    # The file holds credentials: it is given by its path, in the folder of the run, which
    # goes away with the browser.
    assert isinstance(path, str) and Path(path).name == "storage-state.json"
    session.close()
    assert not Path(path).exists()


def test_a_storage_state_must_be_one(site: str) -> None:
    files = {"state.json": b"[1, 2]"}
    own = WebSession(BrowserSettings(), assets=files.get)
    try:
        with pytest.raises(WebFailure) as raised:
            actions.load_storage_state(own, "state.json")
        assert (raised.value.code, raised.value.message) == (
            "file_invalid",
            "The file is not a storage state of the browser.",
        )
        with pytest.raises(WebFailure) as raised:
            actions.get_storage(own, "cloud")
        assert raised.value.code == "storage_invalid"
    finally:
        own.close()


# Network -----------------------------------------------------------------------------------


def test_routes_answer_abort_or_send_on_the_requests_of_the_pages(
    session: WebSession, site: str
) -> None:
    fetch = "fetch('{}').then((answer) => answer.text(), () => 'failed')"
    done = run(
        session,
        [
            goto(site, "/"),
            step(
                "answer",
                "web.route",
                url="**/api",
                body='{"a": 1}',
                content_type="application/json",
            ),
            step("abort", "web.route", url="**/blocked", action="abort", error="connectionrefused"),
            step(
                "more",
                "web.route",
                url="**/echo",
                action="continue",
                headers=lit({"X-Added": "1"}),
            ),
            script("api", fetch.format("/api")),
            script("blocked", fetch.format("/blocked")),
            script("echo", "fetch('/echo').then((answer) => answer.json())"),
            step("remove", "web.unroute", url="**/api"),
            script("api_again", "fetch('/api').then((answer) => answer.status)"),
            step("remove_all", "web.unroute"),
            script("blocked_again", "fetch('/blocked').then((answer) => answer.status)"),
        ],
        [
            "api.result => r1",
            "blocked.result => r2",
            "echo.result => r3",
            "api_again.result => r4",
            "blocked_again.result => r5",
        ],
    )
    assert done.recorder.exit == "ok", done.ended()
    api, blocked, echo, api_again, blocked_again = done.seen
    assert (api, blocked, api_again, blocked_again) == ('{"a": 1}', "failed", 404, 404)
    assert isinstance(echo, dict) and echo["headers"]["x-added"] == "1"


def _har(url: str, **more: Any) -> bytes:
    """A network log with one answer inside it."""
    content = {"size": 5, "mimeType": "text/plain", "text": "saved", **more}
    entry = {
        "startedDateTime": "2030-01-01T00:00:00.000Z",
        "time": 1,
        "request": {
            "method": "GET",
            "url": url,
            "httpVersion": "HTTP/1.1",
            "cookies": [],
            "headers": [],
            "queryString": [],
            "headersSize": -1,
            "bodySize": 0,
        },
        "response": {
            "status": 200,
            "statusText": "OK",
            "httpVersion": "HTTP/1.1",
            "cookies": [],
            "headers": [{"name": "Content-Type", "value": "text/plain"}],
            "content": content,
            "redirectURL": "",
            "headersSize": -1,
            "bodySize": 5,
        },
        "cache": {},
        "timings": {"send": 0, "wait": 0, "receive": 0},
    }
    log = {"version": "1.2", "creator": {"name": "test", "version": "1"}, "entries": [entry]}
    return json.dumps({"log": log}).encode()


def test_a_network_log_of_the_test_case_answers_the_requests(site: str, tmp_path: Path) -> None:
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("from the disk")
    files = {
        "site.har": _har(site + "/saved"),
        "outside.har": _har(site + "/saved", _file=str(secret_file)),
        "broken.har": b"not json",
    }
    own = WebSession(BrowserSettings(), assets=files.get)
    try:
        done = run(
            own,
            [
                goto(site, "/"),
                step("log", "web.route_from_har", file="site.har"),
                script("saved", "fetch('/saved').then((answer) => answer.text())"),
                script("other", "fetch('/second').then(() => 'answered', () => 'aborted')"),
            ],
            ["saved.result => r1", "other.result => r2"],
        )
        assert done.recorder.exit == "ok", done.ended()
        assert done.seen == ["saved", "aborted"]
        for name, code in (
            ("outside.har", "har_invalid"),
            ("broken.har", "har_invalid"),
            (str(secret_file), "file_not_allowed"),
            ("missing.har", "file_not_found"),
        ):
            with pytest.raises(WebFailure) as raised:
                actions.route_from_har(own, name)
            assert raised.value.code == code, name
    finally:
        own.close()


def test_a_web_socket_route_keeps_the_socket_away_from_the_server(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            goto(site, "/"),
            step("socket", "web.route_web_socket", url="ws://127.0.0.1:1/socket", reply="pong"),
            script(
                "answer",
                "new Promise((done) => { const socket = new WebSocket('ws://127.0.0.1:1/socket');"
                " socket.onopen = () => socket.send('ping');"
                " socket.onmessage = (message) => done(message.data); })",
            ),
        ],
        ["answer.result => r"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == ["pong"]


# HTTP and one-time codes ------------------------------------------------------------------


def test_the_request_node_calls_a_server_with_its_own_cookies(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            step(
                "post",
                "web.request",
                method="POST",
                url=site + "/echo",
                headers=lit({"X-Test": "yes"}),
                body='{"a": 1}',
                expected_status=200,
            ),
            step("get", "web.request", url=site + "/echo?status=201"),
        ],
        [
            "post.status => r1",
            "post.body => r2",
            "get.status => r3",
            "get.body => r4",
            "get.headers => r5",
        ],
    )
    assert done.recorder.exit == "ok"
    status, sent, second, again, headers = done.seen
    assert (status, second) == (200, 201)
    assert isinstance(sent, str) and '"method": "POST"' in sent and '"body": "{\\"a\\": 1}"' in sent
    assert '"x-test": "yes"' in sent
    # The cookie of the first answer goes with the second request.
    assert isinstance(again, str) and '"cookie": "visit=1"' in again
    assert isinstance(headers, dict) and headers["content-type"] == "application/json"
    # The browser was not needed, and its cookies are apart.
    assert not session.started


@pytest.mark.parametrize(
    ("inputs", "fields", "failure"),
    [
        (
            {"url": "/echo?status=500", "expected_status": 200},
            {},
            ("failed", "status_unexpected", "The server answered with the status 500, not 200."),
        ),
        (
            {"url": "/echo?delay=2"},
            {"timeout_ms": 300},
            ("timed_out", "web_timeout", "The server did not answer within 0.3 seconds."),
        ),
        (
            {"url": "/echo", "method": "TRACE"},
            {},
            (
                "failed",
                "method_invalid",
                "The method must be one of GET, POST, PUT, PATCH, DELETE, HEAD.",
            ),
        ),
    ],
)
def test_a_request_that_does_not_go_as_expected_is_a_failure(
    session: WebSession,
    site: str,
    inputs: dict[str, Any],
    fields: dict[str, Any],
    failure: tuple[str, str, str],
) -> None:
    inputs["url"] = site + inputs["url"]
    done = run(session, [node("call", "web.request", inputs=inputs, **fields)])
    assert done.failure("call") == failure


def test_a_server_that_cannot_be_reached_is_a_failure_of_the_request(
    session: WebSession,
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    done = run(session, [step("call", "web.request", url=f"http://127.0.0.1:{closed_port}/")])
    assert done.failure("call") == (
        "failed",
        "request_failed",
        "The HTTP request could not be made.",
    )


def test_totp_gives_the_codes_of_rfc_6238() -> None:
    # The SHA-1 key of the RFC, "12345678901234567890", in base32.
    key = Secret("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ")
    assert actions.totp(key, at=59, digits=8) == Secret("94287082")
    assert actions.totp(key, at=1111111109, digits=8) == Secret("07081804")
    assert actions.totp(key, at=59) == Secret("287082")
    # Spaces and small letters, as sites often show the key.
    assert actions.totp(Secret("gezd gnbv gy3t qojq gezd gnbv gy3t qojq"), at=59) == Secret(
        "287082"
    )


def test_the_totp_node_gives_a_secret(session: WebSession) -> None:
    done = run(
        session,
        [step("code", "web.totp", secret={"param": "key"})],
        ["code.code => code"],
        parameters=[{"name": "key", "type": "secret"}],
        secrets={"key": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"},
    )
    (code,) = done.seen
    assert isinstance(code, Secret)
    assert code.reveal().isdigit() and len(code.reveal()) == 6
    # The report shows the output, masked.
    assert [value["value"] for value in done.recorder.values if value["name"] == "code"] == ["***"]
    bad = run(session, [node("bad", "web.totp", inputs={"secret": lit("not base32!")})])
    assert bad.ended() == ("secret_invalid", "The secret is not a valid base32 text.")
    assert not session.started
