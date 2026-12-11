# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The detail levels of the web nodes and the watched requests, on local pages. Each test has
a browser session of its own."""

import json
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from flows import node
from web_cases import css, run, step

from alyvix.web import BrowserSettings, WebFailure, WebSession, actions, details

HIDDEN = "Open-Sesame-4821"
PAGES: dict[str, str | bytes] = {
    # The picture comes late, so the page is painted before its load event ends.
    "/": """<title>Home</title><h1>Home</h1><img src="/picture">
        <script>
        performance.mark("app_ready");
        performance.measure("boot", { start: 0, duration: 5 });
        </script>""",
    "/picture": b"not really a picture",
    "/login": """<title>Login</title><script>
        const login = () => fetch("/echo/login?delay=0.2")
            .then((answer) => answer.text())
            .then(() => document.body.append("done"));
        </script><button id="go" onclick="login()">Go</button>""",
    # Six pictures, each 200 ms slower than the one before.
    "/slow": "".join(f'<img src="/slow/{n}">' for n in range(1, 7)),
    **{f"/slow/{n}": b"not really a picture" for n in range(1, 7)},
    # A request whose URL holds the secret of the run.
    "/secret": f'<img src="/echo/data?token={HIDDEN}&delay=0.1">',
    # The page asks for data 300 ms after its load event; then the DOM changes.
    "/late": """<title>Late</title><p id="late">waiting</p><script>
        addEventListener("load", () => setTimeout(() => fetch("/echo/late")
            .then((answer) => answer.text())
            .then(() => { document.getElementById("late").textContent = "loaded"; }), 300));
        </script>""",
    # A page that asks the server for something every 100 ms, for ever.
    "/busy": """<title>Busy</title><script>
        setInterval(() => fetch("/echo/busy"), 100);
        </script>""",
    # The picture comes late, so the text is painted before the load event ends.
    "/timed": '<p elementtiming="headline">Hello</p><img src="/picture">',
}
# The slow pictures are far enough from each other to keep their order on a loaded machine.
DELAYS = {"/picture": 0.3, **{f"/slow/{n}": n / 5 for n in range(1, 7)}}

_WEB_VITALS = {"ttfb_ms", "fcp_ms", "dom_content_loaded_ms", "load_ms", "cls"}
_PHASES = {"dns_ms", "connect_ms", "tls_ms", "request_ms", "response_ms"}
_FULL = {"mark.app_ready", "measure.boot", "long_tasks", "long_tasks_ms"}


_SETTLED = {"network_idle_ms", "dom_stable_ms"}


def open_home(site: str, detail: str | None = None, path: str = "/") -> dict[str, Any]:
    """A `web.goto` of the home page, or of another page, that waits for its load event."""
    measure = {} if detail is None else {"measure": {"enabled": True, "detail": detail}}
    return node("open", "web.goto", inputs={"url": site + path, "wait_until": "load"}, **measure)


@pytest.mark.parametrize("level", ["none", "basic"])
def test_levels_none_and_basic_add_nothing(session: WebSession, site: str, level: str) -> None:
    done = run(session, [open_home(site, level)])
    assert done.span("open")["attributes"] == {"url": site + "/"}
    assert done.details("open") == []


def test_level_web_vitals_has_the_times_of_the_new_document(session: WebSession, site: str) -> None:
    # The level of the test case is the level of a node without one of its own.
    done = run(session, [open_home(site)], default_detail="web_vitals")
    span = done.span("open")
    found = span["attributes"]
    assert _WEB_VITALS <= set(found)
    assert not (_PHASES | {"requests"}) & set(found)
    assert 0 < found["ttfb_ms"] <= found["fcp_ms"]
    assert found["ttfb_ms"] <= found["dom_content_loaded_ms"] <= found["load_ms"]
    # The load event waits for the picture.
    assert found["load_ms"] >= 300
    assert found["cls"] == 0
    # The measure of the node is the time of the document until its load event.
    assert span["duration_us"] == pytest.approx(found["load_ms"] * 1000, abs=1)


def test_level_network_adds_the_phases_and_the_requests_by_type(
    session: WebSession, site: str
) -> None:
    done = run(session, [open_home(site, "network")])
    found = done.span("open")["attributes"]
    assert (_WEB_VITALS | _PHASES) <= set(found)
    assert not _FULL & set(found)
    assert all(found[name] >= 0 for name in _PHASES)
    # No TLS on a plain HTTP page.
    assert found["tls_ms"] == 0
    assert (found["requests.document"], found["requests.image"]) == (1, 1)
    assert found["requests"] >= 2
    assert found["transfer_bytes.image"] >= len(PAGES["/picture"])
    assert found["transfer_bytes"] >= found["transfer_bytes.document"] > 0
    assert not _SETTLED & set(found)


def test_level_network_names_the_slowest_requests_in_order(session: WebSession, site: str) -> None:
    done = run(session, [open_home(site, "network", "/slow")])
    found = done.span("open")["attributes"]
    urls = [found[f"slowest.{n}.url"] for n in range(1, 6)]
    # The slowest request ends together with the page. The browser may tell of its end a
    # moment after the step, and then it is not a detail of this step.
    last_heard = 6 if urls[0] == f"{site}/slow/6" else 5
    assert urls == [f"{site}/slow/{n}" for n in range(last_heard, last_heard - 5, -1)]
    durations = [found[f"slowest.{n}.ms"] for n in range(1, 6)]
    assert durations == sorted(durations, reverse=True)
    assert durations[0] >= last_heard * 200
    # Five at most.
    assert "slowest.6.url" not in found


def test_the_url_of_a_slow_request_is_masked_like_every_text_of_a_span(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [open_home(site, "network", "/secret")],
        parameters=[{"name": "token", "type": "secret"}],
        secrets={"token": HIDDEN},
    )
    found = done.span("open")["attributes"]
    assert f"{site}/echo/data?token=***&delay=0.1" in found.values()
    assert HIDDEN not in json.dumps(done.recorder.spans)


def test_level_full_adds_the_user_timing_of_the_page(session: WebSession, site: str) -> None:
    done = run(session, [open_home(site, "full")])
    found = done.span("open")["attributes"]
    assert (_WEB_VITALS | _PHASES | _FULL | _SETTLED | {"requests", "slowest.1.url"}) <= set(found)
    assert found["measure.boot"] == 5
    assert 0 < found["mark.app_ready"] <= found["load_ms"]


def test_level_full_gives_the_render_time_of_the_timed_elements(
    session: WebSession, site: str
) -> None:
    found = run(session, [open_home(site, "full", "/timed")]).span("open")["attributes"]
    assert 0 < found["element.headline"] <= found["load_ms"]


def test_level_full_waits_for_the_network_and_the_dom_out_of_every_measure(
    session: WebSession, site: str
) -> None:
    group = {"id": "g1", "name": "Late", "nodes": ["open"], "measure": {"enabled": True}}
    # The browser starts in the first step, outside the group.
    steps = [step("first", "web.goto", url=site + "/login"), open_home(site, "full", "/late")]
    done = run(session, steps, groups=[group])
    span = done.span("open")
    found = span["attributes"]
    # The data comes about 300 ms after the load event; the DOM changes after it. The two
    # times come from different clocks, so a few milliseconds less are possible.
    assert found["network_idle_ms"] >= found["load_ms"] + 250
    assert found["dom_stable_ms"] >= found["load_ms"] + 250
    # The step went on for 500 ms of quiet after both: that time is in no measure.
    (group_span,) = [line for line in done.recorder.spans if line["kind"] == "group"]
    for measured in (span, group_span):
        assert measured["wall_us"] < found["network_idle_ms"] * 1000
    assert span["duration_us"] == pytest.approx(found["load_ms"] * 1000, abs=1)


def test_a_request_of_a_page_that_closed_does_not_keep_the_network_busy(
    session: WebSession, site: str
) -> None:
    first = session.page
    waiting = session.new_page()
    waiting.goto(site + "/login")
    waiting.evaluate("() => { fetch('/echo/never?delay=3'); }")
    waiting.close()
    session.activate(first)
    session.detail_level = "full"
    timing = actions.goto(session, site + "/login", timeout_ms=10_000)
    assert _SETTLED <= set(timing.details)
    assert timing.unmeasured_ms < 2000


@pytest.mark.parametrize("level", ["none", "basic", "web_vitals", "network"])
def test_the_other_levels_wait_for_nothing(session: WebSession, site: str, level: str) -> None:
    session.detail_level = level
    timing = actions.goto(session, site + "/late", wait_until="load", timeout_ms=10_000)
    assert timing.unmeasured_ms == 0
    assert not _SETTLED & set(timing.details)


@pytest.mark.parametrize(("left_ms", "most_ms"), [(None, 5000), (1000, 1000)])
def test_a_page_that_never_stops_asking_has_no_network_idle_and_a_wait_with_an_end(
    session: WebSession, site: str, left_ms: float | None, most_ms: float
) -> None:
    session.detail_level = "full"
    session.remaining_ms = lambda: left_ms
    # The browser starts before the clock of the test.
    assert session.page.url == "about:blank"
    begun = time.monotonic()
    timing = actions.goto(session, site + "/busy", wait_until="load", timeout_ms=10_000)
    took_ms = (time.monotonic() - begun) * 1000
    assert "network_idle_ms" not in timing.details
    assert "dom_stable_ms" in timing.details
    # The wait lasts until its end, and not more.
    assert most_ms - 100 <= timing.unmeasured_ms <= most_ms + 200
    assert took_ms <= most_ms + 1000


def test_a_step_in_one_document_has_no_times_of_the_document(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            open_home(site, "basic"),
            node(
                "click",
                "web.click",
                inputs={"locator": css("h1")},
                measure={"enabled": True, "detail": "full"},
            ),
        ],
    )
    found = done.span("click")["attributes"]
    assert not {"ttfb_ms", "fcp_ms", "load_ms", "dns_ms", "mark.app_ready"} & set(found)
    assert found["cls"] == 0
    assert found["requests"] == 0


def test_a_watched_request_is_a_detail_with_its_duration_and_its_limits(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            step(
                "watch",
                "perf.watch_request",
                name="login API",
                url_pattern="**/echo/login*",
                method="GET",
                warning_ms=100,
                critical_ms=10_000,
            ),
            step("open", "web.goto", url=site + "/echo/login?delay=0.2"),
        ],
    )
    (detail,) = done.details("open")
    assert detail["name"] == "login API"
    assert detail["ref"] == {"graph": "main", "node": "open", "detail": "login API"}
    assert detail["timing_source"] == "browser"
    assert detail["duration_us"] >= 200_000
    assert (detail["warning_ms"], detail["critical_ms"], detail["status"]) == (
        100,
        10_000,
        "warning",
    )
    node_span = done.span("open")
    assert node_span["start_offset_us"] <= detail["start_offset_us"]
    # A node without limits of its own has the worst status inside it.
    assert node_span["status"] == "warning"
    assert done.recorder.exit == "warning"


def test_a_watched_request_is_a_detail_of_the_step_during_which_it_ends(
    session: WebSession, site: str
) -> None:
    done = run(
        session,
        [
            step("watch", "perf.watch_request", name="login API", url_pattern="**/login*"),
            step("open", "web.goto", url=site + "/login"),
            step("click", "web.click", locator=css("#go")),
            step("wait", "web.assert_text", locator=css("body"), expected="done"),
        ],
    )
    # The page itself is a request that the pattern takes.
    assert [span["name"] for span in done.details("open")] == ["login API"]
    assert done.details("click") == []
    (answer,) = done.details("wait")
    assert answer["duration_us"] >= 200_000
    assert answer["status"] == "ok"
    assert "warning_ms" not in answer


def test_a_request_that_no_watch_takes_is_not_a_detail(session: WebSession, site: str) -> None:
    done = run(
        session,
        [
            step("watch", "perf.watch_request", name="api", url_pattern="**/api/*", method="POST"),
            step("open", "web.goto", url=site + "/echo/api/x"),
        ],
    )
    assert done.details("open") == []


@pytest.mark.parametrize(
    ("inputs", "code"),
    [
        ({"name": "", "url_pattern": "*"}, "name_empty"),
        ({"name": "a", "url_pattern": ""}, "url_empty"),
        ({"name": "a", "url_pattern": "*", "method": "TRACE"}, "method_invalid"),
        ({"name": "a", "url_pattern": "*", "warning_ms": -1}, "limit_invalid"),
    ],
)
def test_a_watch_checks_what_it_is_given(inputs: dict[str, Any], code: str) -> None:
    session = WebSession(BrowserSettings())
    with pytest.raises(WebFailure) as raised:
        actions.watch_request(
            session,
            inputs["name"],
            inputs["url_pattern"],
            method=inputs.get("method", "any"),
            warning_ms=inputs.get("warning_ms"),
        )
    assert raised.value.code == code
    # A watch needs no browser.
    assert not session.started


def test_what_the_page_answers_is_checked() -> None:
    found = {
        "entries": [
            {"entryType": "paint", "name": "first-contentful-paint", "startTime": float("nan")},
            {"entryType": "layout-shift", "value": 0.25, "hadRecentInput": False},
            {"entryType": "layout-shift", "value": 0.5, "hadRecentInput": True},
            {"entryType": "layout-shift", "value": "much"},
            {"entryType": "event", "duration": 40, "interactionId": 7},
            {"entryType": "event", "duration": 400, "interactionId": 0},
            "not an entry",
        ],
        "navigation": {"responseStart": -3, "domContentLoadedEventEnd": 0, "loadEventEnd": 1e999},
        "marks": [{"name": "x" * 300, "start": 2}, {"name": 5, "start": 1}, {"name": "late"}],
        "measures": "many",
        "elements": [{"name": "y" * 300, "start": 3}, {"name": "early", "start": -4}, None],
        "heap": True,
    }
    assert details.page("full", True, found) == {
        "cls": 0.25,
        "inp_ms": 40,
        "long_tasks": 0,
        "long_tasks_ms": 0,
        "long_animation_frames": 0,
        "long_animation_frames_ms": 0,
        "mark." + "x" * 100: 2,
        "element." + "y" * 100: 3,
    }
    assert details.page("full", False, {"entries": "none"}) == {
        "cls": 0,
        "long_tasks": 0,
        "long_tasks_ms": 0,
        "long_animation_frames": 0,
        "long_animation_frames_ms": 0,
    }
    assert details.page("basic", True, found) == {}
    assert details.page("network", True, None) == {}


def test_a_watched_request_starts_when_the_browser_says(session: WebSession, site: str) -> None:
    before = datetime.now(UTC)
    actions.watch_request(session, "page", "*/login")
    session.detail_level = "none"
    timing = actions.goto(session, site + "/login", timeout_ms=10_000)
    (request,) = timing.watched
    assert request.name == "page"
    assert before.timestamp() - 1 <= request.started_at.timestamp() <= datetime.now(UTC).timestamp()
    assert timing.details == {}
