# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The web nodes that start, set or close the browser, or that need none. Each test has a
browser session of its own, which starts only when a step needs a page."""

import socket
from typing import Any

import pytest
from flows import node
from web_cases import css, goto, lit, run, script, step

from alyvix.flow import Secret
from alyvix.web import WebSession, actions

PAGES = {
    "/": "<title>Home</title><h1>Home</h1>",
    "/second": "<title>Second</title><h1>Second</h1>",
    "/mobile": "<meta name='viewport' content='width=device-width'><title>Mobile</title>",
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
