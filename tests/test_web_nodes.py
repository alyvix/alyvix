# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The web nodes that work on pages, each in a small test case that runs in one headless
browser against the server of `conftest.py`. The cases taken from the tests of Alyvix 4 say
so. The nodes that start, set or close the browser are in `test_web_nodes_browser.py`."""

import logging
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from flows import node
from playwright.sync_api import Request
from web_cases import css, goto, lit, run, script, step

from alyvix.web import BrowserSettings, WebFailure, WebSession, actions

HIDDEN = "hunter2-very-secret"
PNG = b"\x89PNG\r\n\x1a\n"

PAGES: dict[str, str | bytes] = {
    "/": "<title>Home</title><h1>Home</h1><a id='next' href='/second'>Second</a>",
    "/second": "<title>Second</title><h1>Second</h1>",
    "/slow": "<title>Slow</title><h1>Slow</h1>",
    "/pointer": """<title>Pointer</title>
        <script>
            const log = (text) => { document.getElementById('log').textContent += text + ';'; };
        </script>
        <button id="target" style="width:100px;height:40px"
            onclick="log('click ' + (event.shiftKey ? 'shift ' + event.offsetX : 'plain'))"
            ondblclick="log('dblclick')"
            oncontextmenu="event.preventDefault(); log('right')">Target</button>
        <div id="menu" onmouseenter="document.getElementById('item').hidden = false">Menu</div>
        <a id="item" href="/second" hidden>Item</a>
        <p id="log"></p>""",
    "/form": """<title>Form</title>
        <label>Name <input id="name"></label>
        <label>Password <input id="password" type="password"></label>
        <input id="locked" disabled>
        <label>Typed
            <input id="typed" onkeydown="this.dataset.keys = (+this.dataset.keys || 0) + 1">
        </label>
        <label><input type="checkbox" id="agree"> Agree</label>
        <label><input type="checkbox" id="news" checked> News</label>
        <select id="colors" multiple>
            <option value="r">Red</option><option value="g">Green</option>
            <option value="b">Blue</option>
        </select>
        <form onsubmit="event.preventDefault(); out.textContent = 'sent'">
            <input id="query"><button>Search</button>
        </form>
        <p id="out" title="Output"></p>""",
    "/assert": """<title>Assert</title>
        <button>Start</button>
        <p id="late" hidden>Later</p>
        <p id="gone">Going</p>
        <script>
            setTimeout(() => { document.getElementById('late').hidden = false; }, 200);
            setTimeout(() => { document.getElementById('gone').remove(); }, 200);
        </script>
        <nav aria-label="Main"><a href="/">Home</a></nav>
        <a id="link" href="/second" data-kind="inner">Second  page</a>""",
    "/drag": """<title>Drag</title>
        <div id="source" draggable="true" style="width:50px;height:50px"
            ondragstart="event.dataTransfer.setData('text', 'x')">Source</div>
        <div id="target" style="width:100px;height:100px"
            ondragover="event.preventDefault()"
            ondrop="event.preventDefault(); this.textContent = 'Dropped'">Target</div>""",
    "/tall": """<title>Tall</title><div style="height:5000px">Top</div><p id="bottom">Bottom</p>""",
    "/overlay": """<title>Overlay</title><div class="elementor-background-overlay"
        style="position:absolute;top:40px;left:0;width:400px;height:420px;background:#c00"
        onmouseenter="document.title = 'hovered'"></div>""",
    "/popup": "<title>Popup</title><a id='open' href='/second' target='_blank'>Open</a>",
    "/dialog": """<title>Dialog</title>
        <button id="ask" onclick="out.textContent = String(prompt('Your name?'))">Ask</button>
        <button id="sure" onclick="out.textContent = String(confirm('Sure?'))">Sure</button>
        <p id="out"></p>""",
    "/files": """<title>Files</title>
        <a id="report" href="/report.txt">Report</a>
        <input type="file" id="upload" onchange="out.textContent = this.files[0].name">
        <p id="out"></p>""",
    "/report.txt": b"a report\n",
    "/twice": "<title>Twice</title><button>Same</button><button>Same</button>",
    # A menu as page builders make it: the click of the link opens the menu in place of its
    # page.
    "/menu": """<title>Menu</title>
        <a id="products" href="/slow"
            onclick="event.preventDefault(); document.getElementById('items').hidden = false">
            <span id="label">Products</span></a>
        <ul id="items" hidden><li>Item</li></ul>
        <a id="late" href="/late">Late</a>
        <button id="plain" onclick="out.textContent = 'clicked'">Plain</button>
        <a id="part" href="#part">Part</a>
        <a id="script" href="javascript:void (out.textContent = 'script')">Script</a>
        <p id="out"></p>""",
    "/late": "<title>Late</title>",
    "/false": "<a id='link' href='/'>Second page</a><h1 hidden>Hidden</h1><input type='checkbox'>",
}
# /late answers after the probe of `follow_href` is over.
DELAYS = {"/slow": 0.25, "/late": 0.8}


@pytest.fixture(scope="module")
def shared_browser() -> Iterator[WebSession]:
    """One browser for the module. A thread can run only one browser library at a time, so
    the tests here do not take `session`."""
    made = WebSession(BrowserSettings())
    yield made
    made.close()


@pytest.fixture
def browser(shared_browser: WebSession) -> WebSession:
    """The browser of the module, back to one page of the usual size: starting a browser
    for each test would take a second."""
    pages = shared_browser.pages()
    for page in pages[1:]:
        page.close()
    shared_browser.page.set_viewport_size({"width": 1280, "height": 720})
    return shared_browser


# Navigation --------------------------------------------------------------------------------


def test_the_history_nodes_move_in_the_history_and_are_measured(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            goto(site, "/slow", "slow"),
            step("back", "web.back"),
            script("at_back", "location.pathname"),
            step("forward", "web.forward", wait_until="load"),
            script("at_forward", "location.pathname"),
            step("reload", "web.reload"),
            script("after_reload", "performance.getEntriesByType('navigation')[0].type"),
        ],
        ["at_back.result => r1", "at_forward.result => r2", "after_reload.result => r3"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["/", "/slow", "reload"]
    for node_id in ("back", "forward", "reload"):
        assert done.span(node_id)["timing_source"] == "browser"
    # The server waits 250 ms before /slow; the history may take it from the cache.
    assert done.span("slow")["duration_us"] >= 240_000


def test_expect_url_ignores_the_hash_and_a_final_slash(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            script("hash", "location.hash = 'part'"),
            step("same", "web.expect_url", url=site + "/"),
            step("no_slash", "web.expect_url", url=site),
            step("click", "web.click", locator=css("#next")),
            step("pattern", "web.expect_url", url="*/sec*/"),
        ],
    )
    assert done.recorder.exit == "ok"
    assert done.span("pattern")["attributes"] == {"url": "*/sec*/"}


def test_expect_url_on_the_current_page_does_not_wait(browser: WebSession, site: str) -> None:
    # From Alyvix 4: the URL the page is already at.
    browser.page.goto(site + "/")
    started = time.monotonic()
    actions.expect_url(browser, browser.page.url, timeout_ms=5000)
    assert time.monotonic() - started < 2


def test_expect_url_fails_after_its_time_when_the_page_is_elsewhere(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            node("other", "web.expect_url", inputs={"url": site + "/x"}, timeout_ms=300),
        ],
    )
    assert done.failure("other") == (
        "timed_out",
        "web_timeout",
        "The page did not reach the URL within 0.3 seconds.",
    )


# Pointer and keyboard ----------------------------------------------------------------------


def test_the_pointer_nodes_use_button_modifiers_and_position(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/pointer"),
            step(
                "shift",
                "web.click",
                locator=css("#target"),
                modifiers=["Shift"],
                position=lit({"x": 10, "y": 5}),
            ),
            step("right", "web.click", locator=css("#target"), button="right"),
            step("double", "web.dblclick", locator=css("#target")),
            step("hover", "web.hover", locator=css("#menu")),
            step("item", "web.assert_visible", locator=css("#item")),
            step("log", "web.get_text", locator=css("#log")),
        ],
        ["log.text => r"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["click shift 10;right;click plain;click plain;dblclick;"]
    span = done.span("shift")
    assert span["attributes"] == {"locator": '{"strategy":"css","value":"#target"}'}
    assert span["timing_source"] == "browser"


def test_hovering_an_overlay_larger_than_the_viewport_does_not_time_out(
    browser: WebSession, site: str
) -> None:
    # From Alyvix 4: a background overlay taller than the window, as page builders make.
    browser.page.set_viewport_size({"width": 400, "height": 300})
    browser.page.goto(site + "/overlay")
    started = time.monotonic()
    actions.hover(
        browser, {"strategy": "css", "value": ".elementor-background-overlay"}, timeout_ms=3000
    )
    assert time.monotonic() - started < 2.5
    assert browser.page.title() == "hovered"


def test_a_click_on_a_missing_element_stays_inside_one_timeout(
    browser: WebSession, site: str
) -> None:
    # From Alyvix 4: the probes before an action do not add their own waits.
    started = time.monotonic()
    done = run(
        browser,
        [
            goto(site, "/"),
            node(
                "missing",
                "web.click",
                inputs={
                    "locator": lit(
                        {"strategy": "role", "role": "link", "name": "Systems Management"}
                    )
                },
                timeout_ms=2000,
            ),
        ],
    )
    elapsed = time.monotonic() - started
    assert 1.5 < elapsed < 3.5
    assert done.failure("missing") == (
        "timed_out",
        "web_timeout",
        "The element was not found or not ready within 2 seconds.",
    )
    assert done.recorder.exit == "failed"


def test_a_locator_that_finds_two_elements_is_a_failure(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/twice"),
            step("click", "web.click", locator=lit({"strategy": "text", "name": "Same"})),
        ],
    )
    assert done.failure("click") == (
        "failed",
        "locator_not_unique",
        "The locator finds more than one element.",
    )


def test_follow_href_opens_the_link_whose_click_opens_a_menu(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/menu"),
            step("stay", "web.click", locator=css("#products")),
            step("menu", "web.assert_visible", locator=css("#items")),
            script("here", "location.pathname"),
            # The element inside the link: its closest link is followed.
            step("follow", "web.click", locator=css("#label"), follow_href=True),
            script("there", "location.pathname"),
        ],
        ["here.result => r1", "there.result => r2"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["/menu", "/slow"]
    span = done.span("follow")
    # The measure is the navigation to the link, which the server delays by 250 ms; the
    # click and the probe before it are only in the time of the program.
    assert span["timing_source"] == "browser"
    assert 240_000 <= span["duration_us"] <= span["wall_us"] - 400_000


def test_follow_href_does_not_open_twice_a_link_that_navigates_by_itself(
    browser: WebSession, site: str
) -> None:
    page = browser.page
    page.goto(site + "/menu")
    sent: list[str] = []

    def seen(request: Request) -> None:
        sent.append(request.url)

    page.on("request", seen)
    try:
        actions.click(
            browser, {"strategy": "css", "value": "#late"}, follow_href=True, timeout_ms=5000
        )
        # The server answers after the probe: the navigation had started, so it is not
        # repeated.
        page.wait_for_url("**/late")
    finally:
        page.remove_listener("request", seen)
    assert sent == [site + "/late"]


@pytest.mark.parametrize(
    ("target", "out"), [("#plain", "clicked"), ("#part", ""), ("#script", "script")]
)
def test_follow_href_only_clicks_an_element_without_an_address_to_follow(
    browser: WebSession, site: str, target: str, out: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/menu"),
            step("click", "web.click", locator=css(target), follow_href=True),
            # The browser runs the script of a `javascript:` link some time after the click.
            step("out", "web.assert_text", locator=css("#out"), expected=out, match="equals"),
            script("seen", "[location.pathname, out.textContent]"),
        ],
        ["seen.result => r"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == [["/menu", out]]


def test_the_form_nodes_fill_type_press_check_and_select(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/form"),
            step(
                "name", "web.fill", locator=lit({"strategy": "label", "name": "Name"}), value="Ada"
            ),
            step("typed", "web.type", locator=css("#typed"), value="abc", delay_ms=5),
            step("agree", "web.check", locator=lit({"strategy": "label", "name": "Agree"})),
            step("news", "web.uncheck", locator=css("#news")),
            step("colors", "web.select", locator=css("#colors"), values=["Red", "b"]),
            step("focus", "web.focus", locator=css("#query")),
            step("letter", "web.press", key="x"),
            step("submit", "web.press", locator=css("#query"), key="Enter"),
            step("name_is", "web.assert_value", locator=css("#name"), expected="Ada"),
            step("agreed", "web.assert_checked", locator=css("#agree")),
            step("no_news", "web.assert_checked", locator=css("#news"), checked=False),
            step("out", "web.assert_text", locator=css("#out"), expected="sent", match="equals"),
            step("query", "web.get_value", locator=css("#query")),
            script(
                "state",
                "[typed.value, typed.dataset.keys, [...colors.selectedOptions].map(o => o.value)]",
            ),
        ],
        ["query.value => r1", "state.result => r2"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["x", ["abc", "3", ["r", "b"]]]
    assert done.span("letter")["attributes"] == {"key": "x"}


def test_a_secret_is_written_into_a_field_and_nowhere_else(
    browser: WebSession, site: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    password = {"param": "password"}
    done = run(
        browser,
        [
            goto(site, "/form"),
            step("fill", "web.fill", locator=css("#password"), value=password),
            step("type", "web.type", locator=css("#typed"), value=password),
            script(
                "check",
                f"password.value.length === {len(HIDDEN)} && typed.value === password.value",
            ),
            # Elements that cannot take a text: the library repeats the value in what it says,
            # when it gives up at once and when its time is over.
            node(
                "refused",
                "web.fill",
                inputs={"locator": css("form"), "value": password},
                on_failure="continue",
            ),
            node(
                "late",
                "web.fill",
                inputs={"locator": css("#locked"), "value": password},
                timeout_ms=500,
                on_failure="continue",
            ),
        ],
        ["check.result => r"],
        parameters=[{"name": "password", "type": "secret"}],
        secrets={"password": HIDDEN},
    )
    assert done.seen == [True]
    assert done.failure("refused")[:2] == ("failed", "web_error")
    assert done.failure("late")[:2] == ("timed_out", "web_timeout")
    assert HIDDEN not in caplog.text
    assert HIDDEN not in repr(done.recorder.spans)
    assert HIDDEN not in repr(done.recorder.logs)
    assert HIDDEN not in repr(done.recorder.values)


def test_a_sensitive_text_stays_out_of_the_log(
    browser: WebSession, site: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    browser.page.goto(site + "/form")
    form = {"strategy": "css", "value": "form"}
    with pytest.raises(WebFailure):
        actions.fill(browser, form, "plain-but-sensitive", sensitive=True, timeout_ms=1000)
    assert "plain-but-sensitive" not in caplog.text
    # Without the flag, the log of the program keeps the whole message of the library.
    with pytest.raises(WebFailure):
        actions.fill(browser, form, "plain-text", timeout_ms=1000)
    assert "plain-text" in caplog.text


def test_drag_and_drop_and_scroll(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/drag"),
            step("drag", "web.drag_and_drop", source=css("#source"), target=css("#target")),
            step("dropped", "web.get_text", locator=css("#target")),
            goto(site, "/tall", "tall"),
            step("down", "web.scroll", delta_y=300),
            script("y1", "scrollY"),
            step("bottom", "web.scroll", locator=css("#bottom")),
            script("y2", "scrollY > 4000"),
        ],
        ["dropped.text => r1", "y1.result => r2", "y2.result => r3"],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["Dropped", 300, True]


# Waits and assertions ----------------------------------------------------------------------


def test_wait_and_assert_nodes_wait_until_the_page_says_so(browser: WebSession, site: str) -> None:
    start = lit({"strategy": "role", "role": "button", "name": "Start"})
    done = run(
        browser,
        [
            goto(site, "/assert"),
            # From Alyvix 4: wait for a button, then assert it and its text.
            step("wait", "web.wait_for", locator=start),
            step("visible", "web.assert_visible", locator=start),
            step("text", "web.assert_text", locator=start, expected="Start"),
            step("late", "web.assert_visible", locator=css("#late")),
            step("gone", "web.wait_for", locator=css("#gone"), state="detached"),
            step("hidden", "web.assert_visible", locator=css("#gone"), visible=False),
            step(
                "contains",
                "web.assert_text",
                locator=css("#link"),
                expected="SECOND",
                ignore_case=True,
            ),
            # Runs of white space are one space, as the page shows them.
            step(
                "equals",
                "web.assert_text",
                locator=css("#link"),
                expected="Second page",
                match="equals",
            ),
            step(
                "pattern",
                "web.assert_text",
                locator=css("#link"),
                expected="^Sec.*e$",
                match="pattern",
            ),
            step(
                "tree",
                "web.assert_snapshot",
                locator=css("nav"),
                expected='- navigation "Main":\n  - link "Home"',
            ),
        ],
    )
    assert done.recorder.exit == "ok"
    assert done.span("late")["timing_source"] == "browser"


@pytest.mark.parametrize(
    ("kind", "inputs", "message"),
    [
        (
            "web.assert_visible",
            {"visible": False},
            "The element was still visible after 0.3 seconds.",
        ),
        (
            "web.assert_visible",
            {"locator": css("h1")},
            "The element did not become visible within 0.3 seconds.",
        ),
        (
            "web.assert_text",
            {"expected": "nothing"},
            "The text of the element does not contain the expected text.",
        ),
        (
            "web.assert_text",
            {"expected": "Second", "match": "equals"},
            "The text of the element is not the expected text.",
        ),
        (
            "web.assert_text",
            {"expected": "^x", "match": "pattern"},
            "The text of the element does not match the pattern.",
        ),
        (
            "web.assert_value",
            {"locator": css("input"), "expected": "x"},
            "The value of the field is not the expected one.",
        ),
        ("web.assert_checked", {"locator": css("input")}, "The element is not checked."),
        (
            "web.assert_snapshot",
            {"expected": "- button"},
            "The accessibility tree of the element does not match the snapshot.",
        ),
    ],
)
def test_an_assertion_that_stays_false_is_a_failure_of_its_node(
    browser: WebSession, site: str, kind: str, inputs: dict[str, Any], message: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/false"),
            node("check", kind, inputs={"locator": css("#link"), **inputs}, timeout_ms=300),
        ],
    )
    assert done.failure("check") == ("failed", "assertion_failed", message)


def test_wait_for_names_the_state_it_waited_for(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            node(
                "wait",
                "web.wait_for",
                inputs={"locator": css("h1"), "state": "hidden"},
                timeout_ms=300,
            ),
        ],
    )
    assert done.failure("wait") == (
        "timed_out",
        "web_timeout",
        "The element was not hidden within 0.3 seconds.",
    )


# Reading -----------------------------------------------------------------------------------


def test_the_reading_nodes_give_texts_values_attributes_and_counts(
    browser: WebSession, site: str
) -> None:
    link = css("#link")
    done = run(
        browser,
        [
            goto(site, "/assert"),
            step("text", "web.get_text", locator=link),
            step("kind", "web.get_attribute", locator=link, name="data-kind"),
            step("none", "web.get_attribute", locator=link, name="title"),
            step("links", "web.count", locator=lit({"strategy": "role", "role": "link"})),
            step("zero", "web.count", locator=css("table")),
            step("expression", "web.evaluate", expression="document.title"),
            step("function", "web.evaluate", expression="(n) => n * 2", argument=21),
            step(
                "promise",
                "web.evaluate",
                expression="new Promise((done) => setTimeout(() => done({a: [1]}), 50))",
            ),
        ],
        [
            "text.text => r1",
            "kind.value => r2",
            "kind.found => r3",
            "none.value => r4",
            "none.found => r5",
            "links.count => r6",
            "zero.count => r7",
            "expression.result => r8",
            "function.result => r9",
            "promise.result => r10",
        ],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == ["Second page", "inner", True, "", False, 2, 0, "Assert", 42, {"a": [1]}]


def test_a_script_that_does_not_end_is_a_timeout(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            node(
                "wait",
                "web.evaluate",
                inputs={"expression": "new Promise(() => {})"},
                timeout_ms=300,
            ),
        ],
    )
    assert done.failure("wait") == (
        "timed_out",
        "web_timeout",
        "The script did not finish within 0.3 seconds.",
    )


def test_a_script_that_throws_is_a_failure(browser: WebSession, site: str) -> None:
    done = run(browser, [goto(site, "/"), step("throw", "web.evaluate", expression="missing.name")])
    assert done.failure("throw") == ("failed", "web_error", "The browser could not do this step.")


def test_the_screenshot_node_gives_a_png_of_the_viewport_page_or_element(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/tall"),
            step("viewport", "web.screenshot"),
            step(
                "page",
                "web.screenshot",
                scope="full_page",
                mask=[{"strategy": "css", "value": "#bottom"}],
            ),
            step("element", "web.screenshot", scope="element", locator=css("#bottom")),
        ],
    )
    assert done.recorder.exit == "ok"
    # An image has no text form for the report, so the pictures are looked at here.
    bottom = {"strategy": "css", "value": "#bottom"}
    sizes = [
        _png_size(actions.screenshot(browser, timeout_ms=5000, **options)[0])
        for options in (
            {},
            {"scope": "full_page", "mask": [bottom]},
            {"scope": "element", "locator": bottom},
        )
    ]
    assert sizes[0] == (1280, 720)
    assert sizes[1][1] > 5000
    assert sizes[2][1] < 100


def _png_size(image: object) -> tuple[int, int]:
    assert isinstance(image, bytes)
    assert image.startswith(PNG)
    return int.from_bytes(image[16:20], "big"), int.from_bytes(image[20:24], "big")


def test_a_screenshot_of_an_element_needs_a_locator(browser: WebSession, site: str) -> None:
    done = run(browser, [goto(site, "/"), step("shot", "web.screenshot", scope="element")])
    assert done.failure("shot") == (
        "failed",
        "locator_missing",
        "A picture of an element needs a locator.",
    )


# Files -------------------------------------------------------------------------------------


def test_upload_and_download(browser: WebSession, site: str, tmp_path: Path) -> None:
    upload = tmp_path / "invoice.pdf"
    upload.write_bytes(b"%PDF-1.7\n")
    done = run(
        browser,
        [
            goto(site, "/files"),
            step("upload", "web.upload_file", locator=css("#upload"), file=str(upload)),
            step("uploaded", "web.get_text", locator=css("#out")),
            step("download", "web.download", locator=css("#report")),
        ],
        [
            "uploaded.text => r1",
            "download.file_name => r2",
            "download.size_bytes => r3",
            "download.path => r4",
        ],
    )
    assert done.recorder.exit == "ok"
    assert done.seen[:3] == ["invoice.pdf", "report.txt", 9]
    path = done.seen[3]
    assert isinstance(path, str)
    assert Path(path).read_bytes() == b"a report\n"


def test_a_file_to_upload_must_exist(browser: WebSession, site: str, tmp_path: Path) -> None:
    done = run(
        browser,
        [
            goto(site, "/files"),
            step("upload", "web.upload_file", locator=css("#upload"), file=str(tmp_path / "no")),
        ],
    )
    assert done.failure("upload") == (
        "failed",
        "file_not_found",
        "The file to upload was not found.",
    )


# Pages and browser -------------------------------------------------------------------------


def test_the_page_nodes_open_switch_and_close_pages(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/popup"),
            step("tab", "web.new_page", url=site + "/"),
            step("first", "web.switch_page", page_index=0),
            step("pop", "web.click", locator=css("#open")),
            # The pop-up opens a moment after the click.
            step("popup", "web.switch_page", url_or_title="Second"),
            script("where", "document.title"),
            step("close", "web.close_page"),
            script("back_to", "document.title"),
            step("by_url", "web.switch_page", url_or_title="/popup"),
        ],
        [
            "tab.page_index => r1",
            "first.page_index => r2",
            "popup.page_index => r3",
            "where.result => r4",
            "back_to.result => r5",
            "by_url.page_index => r6",
        ],
    )
    assert done.recorder.exit == "ok"
    assert done.seen == [1, 0, 2, "Second", "Home", 0]
    assert len(browser.pages()) == 2


def test_switch_page_fails_when_no_page_matches_in_its_time(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            node("none", "web.switch_page", inputs={"url_or_title": "nowhere"}, timeout_ms=300),
        ],
    )
    assert done.failure("none") == (
        "timed_out",
        "web_timeout",
        "No open page matched within 0.3 seconds.",
    )


def test_switch_page_needs_one_way_to_find_the_page(browser: WebSession, site: str) -> None:
    done = run(
        browser, [goto(site, "/"), step("both", "web.switch_page", page_index=0, url_or_title="x")]
    )
    assert done.failure("both")[:2] == ("failed", "page_choice_invalid")


def test_dialog_answers_the_next_dialog_and_gives_its_message(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/dialog"),
            step("answer", "web.dialog", prompt_text="Ada"),
            step("ask", "web.click", locator=css("#ask")),
            step("named", "web.get_text", locator=css("#out")),
            step("refuse", "web.dialog", action="dismiss"),
            step("sure", "web.click", locator=css("#sure")),
            step("refused", "web.get_text", locator=css("#out")),
        ],
        ["named.text => r1", "answer.message => r2", "refused.text => r3", "refuse.message => r4"],
    )
    assert done.seen == ["Ada", "Your name?", "false", "Sure?"]
