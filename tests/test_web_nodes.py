# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The web nodes that work on pages, each in a small test case that runs in one headless
browser against the server of `conftest.py`. The cases taken from the tests of Alyvix 4 say
so. The nodes that start, set or close the browser are in `test_web_nodes_browser.py`."""

import logging
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from flows import node
from playwright.sync_api import Request
from web_cases import css, goto, lit, run, script, step

from alyvix.flow import Secret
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
        <button id="choose" onclick="upload.click()">Choose</button>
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
    "/state": """<title>State</title>
        <input id="on" value="a" aria-label="On field" aria-describedby="help" class="big wide"
            style="color: rgb(255, 0, 0)" data-kind="x">
        <p id="help">Type a word</p>
        <input id="off" disabled>
        <p id="empty"></p>
        <p id="hid" hidden>Hidden</p>
        <select id="many" multiple>
            <option value="r" selected>Red</option><option value="g">Green</option>
            <option value="b" selected>Blue</option>
        </select>
        <button id="later" disabled>Later</button>
        <script>
            setTimeout(() => { document.getElementById('later').disabled = false; }, 200);
        </script>
        <div style="height:3000px"></div><p id="far">Far</p>""",
    "/act": """<title>Act</title>
        <script>
            const log = (text) => { document.getElementById('log').textContent += text + ';'; };
        </script>
        <input id="field" value="old text" onfocus="log('focus')" onblur="log('blur')">
        <label><input type="checkbox" id="box"> Box</label>
        <div id="zone" style="width:200px;height:100px" ondragover="event.preventDefault()"
            ondrop="event.preventDefault(); log('drop ' + [...event.dataTransfer.files].map(
                (file) => file.name + ':' + file.size).join(',') + ' '
                + event.dataTransfer.getData('text/plain'))">Zone</div>
        <button id="custom" onclick="log('clicked ' + event.isTrusted)">Custom</button>
        <p id="log"></p>""",
    "/keys": """<title>Keys</title>
        <script>
            const log = (text) => { document.getElementById('log').textContent += text + ';'; };
        </script>
        <input id="keys" onkeydown="log('down ' + event.key)" onkeyup="log('up ' + event.key)"
            oninput="log('input ' + this.value)">
        <div id="pad" style="position:absolute;left:0;top:100px;width:200px;height:100px"
            onmouseenter="log('enter')" onmousedown="log('press ' + event.button)"
            onmouseup="log('release')" onclick="log('click ' + event.offsetX)"></div>
        <p id="log" style="position:absolute;top:250px"></p>""",
    "/wait": """<title>Wait</title>
        <button id="fetch" onclick="fetch('/echo?x=1', {method: 'POST', body: 'a'})">Fetch</button>
        <button id="say" onclick="console.log('hello from page');
            setTimeout(() => { throw new Error('boom'); }, 0)">Say</button>
        <button id="frame" onclick="setTimeout(() => document.body.append(
            document.createElement('iframe')), 1000)">Frame</button>
        <script>setTimeout(() => { window.ready = 42; }, 150);</script>""",
    "/banner": """<title>Banner</title>
        <button id="go" onclick="out.textContent = 'went'">Go</button>
        <p id="out"></p>
        <div id="banner" hidden style="position:fixed;inset:0;background:#fff">
            <button id="close" onclick="banner.hidden = true">Close</button></div>
        <script>setTimeout(() => { banner.hidden = false; }, 100);</script>""",
}
# /late answers after the probe of `follow_href` is over.
DELAYS = {"/slow": 0.25, "/late": 0.8}
# The files of the test case that steps may send to a page.
ASSETS = {"invoice.pdf": b"%PDF-1.7\n", "notes.txt": b"notes"}


@pytest.fixture(scope="module")
def shared_browser() -> Iterator[WebSession]:
    """One browser for the module. A thread can run only one browser library at a time, so
    the tests here do not take `session`."""
    made = WebSession(BrowserSettings(), assets=ASSETS.get)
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


def test_the_element_actions_clear_blur_select_dispatch_set_checked_and_drop(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/act"),
            step("clear", "web.clear", locator=css("#field")),
            script("cleared", "field.value"),
            step("fill", "web.fill", locator=css("#field"), value="abc"),
            step("blur", "web.blur", locator=css("#field")),
            step("select", "web.select_text", locator=css("#field")),
            script("selected", "[field.selectionStart, field.selectionEnd]"),
            step("on", "web.set_checked", locator=css("#box")),
            script("checked", "box.checked"),
            step("off", "web.set_checked", locator=css("#box"), checked=False),
            step(
                "drop",
                "web.drop",
                locator=css("#zone"),
                files=["notes.txt"],
                data=lit({"text/plain": "hello"}),
            ),
            # An event sent by a script, not by the user.
            step("event", "web.dispatch_event", locator=css("#custom"), event="click"),
            step("log", "web.get_text", locator=css("#log")),
        ],
        ["cleared.result => r1", "selected.result => r2", "checked.result => r3", "log.text => r4"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == [
        "",
        [0, 3],
        True,
        # The click on the checkbox takes the focus away from the field.
        "focus;blur;focus;blur;drop notes.txt:5 hello;clicked false;",
    ]
    assert done.span("event")["attributes"]["event"] == "click"


def test_tap_needs_a_page_with_a_touch_screen(browser: WebSession, site: str) -> None:
    done = run(browser, [goto(site, "/act"), step("tap", "web.tap", locator=css("#custom"))])
    assert done.failure("tap") == (
        "failed",
        "touch_not_enabled",
        "The page has no touch screen: emulate a device that has one first.",
    )
    nowhere = run(browser, [step("tap", "web.tap")])
    assert nowhere.failure("tap")[:2] == ("failed", "position_invalid")


def test_the_keyboard_and_the_mouse_of_the_page(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/keys"),
            step("focus", "web.focus", locator=css("#keys")),
            step("down", "web.key", key="Shift"),
            step("up", "web.key", key="Shift", action="up"),
            step("insert", "web.insert_text", value="hé"),
            step("move", "web.mouse", action="move", position=lit({"x": 10, "y": 150})),
            step("press", "web.mouse", action="down"),
            step("release", "web.mouse", action="up"),
            step("click", "web.mouse", position=lit({"x": 20, "y": 150})),
            step("log", "web.get_text", locator=css("#log")),
        ],
        ["log.text => r"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == [
        "down Shift;up Shift;input hé;enter;press 0;release;click 10;press 0;release;click 20;"
    ]
    assert done.span("down")["attributes"] == {"key": "Shift"}
    late = run(browser, [step("move", "web.mouse", action="move")])
    assert late.failure("move") == (
        "failed",
        "position_invalid",
        "Moving and clicking the mouse need a position.",
    )


def test_insert_text_refuses_a_secret(browser: WebSession, site: str) -> None:
    browser.page.goto(site + "/keys")
    with pytest.raises(WebFailure) as raised:
        actions.insert_text(browser, Secret(HIDDEN))
    assert (raised.value.code, raised.value.message) == (
        "secret_refused",
        "A secret cannot be given by Insert text: give it to its field with Fill or Type.",
    )
    assert browser.page.evaluate("keys.value") == ""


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
        (
            "web.assert_text",
            {"expected": "Second", "negate": True},
            "The text of the element contains the text it must not contain.",
        ),
        (
            "web.assert_snapshot",
            {"expected": '- link "Second page"', "negate": True},
            "The accessibility tree of the element matches the snapshot it must not match.",
        ),
        (
            "web.assert_state",
            {"state": "disabled"},
            "The element did not become disabled within 0.3 seconds.",
        ),
        (
            "web.assert_state",
            {"state": "attached", "negate": True},
            "The element was still attached to the page after 0.3 seconds.",
        ),
        (
            "web.assert_count",
            {"expected": 2},
            "The locator did not find 2 elements within 0.3 seconds.",
        ),
        (
            "web.assert_property",
            {"property": "attribute", "name": "href", "expected": "/x"},
            "The attribute of the element is not the expected one.",
        ),
        (
            "web.assert_property",
            {"property": "role", "expected": "link", "negate": True},
            "The role of the element is the one it must not be.",
        ),
        (
            "web.assert_js_property",
            {"name": "id", "expected": "other"},
            "The JavaScript property of the element is not the expected value.",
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


def test_the_assertions_of_states_counts_properties_and_the_page(
    browser: WebSession, site: str
) -> None:
    field = css("#on")

    def state(node_id: str, selector: str, name: str, negate: bool = False) -> dict[str, Any]:
        return step(node_id, "web.assert_state", locator=css(selector), state=name, negate=negate)

    def has(node_id: str, kind: str, expected: str | None, **inputs: Any) -> dict[str, Any]:
        found = {"expected": expected} if expected is not None else {}
        return step(node_id, "web.assert_property", locator=field, property=kind, **found, **inputs)

    done = run(
        browser,
        [
            goto(site, "/state"),
            # The button becomes enabled 200 ms after the load.
            state("later", "#later", "enabled"),
            state("off", "#off", "disabled"),
            state("editable", "#on", "editable"),
            state("missing", "#nothing", "hidden"),
            state("empty", "#empty", "empty"),
            state("attached", "#hid", "attached"),
            state("far", "#far", "in_viewport", negate=True),
            step("focus", "web.focus", locator=field),
            state("focused", "#on", "focused"),
            step("two", "web.assert_count", locator=css("input"), expected=2),
            step("not_three", "web.assert_count", locator=css("input"), expected=3, negate=True),
            has("there", "attribute", None, name="data-kind"),
            has("kind", "attribute", "x", name="data-kind"),
            has("class", "class", "big wide"),
            has("one_class", "contains_class", "wide"),
            has("colour", "css", "rgb(255, 0, 0)", name="color"),
            has("id", "id", "on"),
            has("role", "role", "textbox"),
            has("name", "accessible_name", "On field"),
            has("description", "accessible_description", "Type a word"),
            has("not_id", "id", "other", negate=True),
            step("js", "web.assert_js_property", locator=field, name="value", expected="a"),
            step(
                "not_js",
                "web.assert_js_property",
                locator=field,
                name="value",
                expected="b",
                negate=True,
            ),
            step("values", "web.assert_values", locator=css("#many"), expected=["r", "b"]),
            step(
                "not_values",
                "web.assert_values",
                locator=css("#many"),
                expected=["g"],
                negate=True,
            ),
            step("title", "web.assert_page", property="title", expected="State"),
            step("url", "web.assert_page", property="url", expected="/state$", match="pattern"),
            step("not_title", "web.assert_page", expected="Other", negate=True),
            step("not_text", "web.assert_text", locator=css("#help"), expected="No", negate=True),
            step("not_value", "web.assert_value", locator=field, expected="b", negate=True),
        ],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.span("later")["timing_source"] == "browser"


@pytest.mark.parametrize(
    ("kind", "inputs", "message"),
    [
        (
            "web.assert_page",
            {"property": "title", "expected": "Other"},
            "The title of the page is not the expected one.",
        ),
        (
            "web.assert_page",
            {"property": "url", "expected": "/state", "match": "pattern", "negate": True},
            "The URL of the page is the one it must not be.",
        ),
        (
            "web.assert_values",
            {"locator": css("#many"), "expected": ["g"]},
            "The selected values of the field are not the expected ones.",
        ),
        (
            "web.assert_value",
            {"locator": css("#on"), "expected": "a", "negate": True},
            "The value of the field is the one it must not be.",
        ),
    ],
)
def test_an_assertion_of_the_page_or_of_a_list_that_stays_false_is_a_failure(
    browser: WebSession, site: str, kind: str, inputs: dict[str, Any], message: str
) -> None:
    done = run(browser, [goto(site, "/state"), node("check", kind, inputs=inputs, timeout_ms=300)])
    assert done.failure("check") == ("failed", "assertion_failed", message)


@pytest.mark.parametrize(
    ("kind", "inputs", "code"),
    [
        ("web.assert_state", {"state": "shiny"}, "state_invalid"),
        ("web.assert_count", {"expected": -1}, "count_invalid"),
        ("web.assert_property", {"property": "colour", "expected": "x"}, "property_invalid"),
        ("web.assert_property", {"property": "css", "expected": "x"}, "name_empty"),
        ("web.assert_property", {"property": "id"}, "expected_missing"),
        ("web.assert_js_property", {"name": "", "expected": 1}, "name_empty"),
        ("web.get_state", {"state": "shiny"}, "state_invalid"),
    ],
)
def test_the_new_element_nodes_check_what_they_are_given(
    browser: WebSession, kind: str, inputs: dict[str, Any], code: str
) -> None:
    done = run(browser, [step("check", kind, locator=css("#on"), **inputs)])
    assert done.failure("check")[:2] == ("failed", code)


def test_the_wait_nodes_wait_for_the_load_a_script_a_request_a_message_and_an_event(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/wait"),
            step("load", "web.wait_for_load", state="load"),
            step("ready", "web.wait_for_function", expression="() => window.ready"),
            step(
                "twice",
                "web.wait_for_function",
                expression="(n) => window.ready * n",
                argument=2,
                polling_ms=20,
            ),
            # What the click causes comes a moment after it: the wait after the click finds it.
            step("fetch", "web.click", locator=css("#fetch")),
            step("sent", "web.wait_for_request", url="**/echo?x=1", method="POST", answered=False),
            step("again", "web.click", locator=css("#fetch")),
            step("answer", "web.wait_for_request", url="**/echo?x=1"),
            step("say", "web.click", locator=css("#say")),
            step("message", "web.wait_for_message", text="hello"),
            step("say_again", "web.click", locator=css("#say")),
            step("error", "web.wait_for_message", text="boom", error=True),
            step("frame", "web.click", locator=css("#frame")),
            step("attached", "web.wait_for_event", event="frameattached"),
        ],
        [
            "ready.result => r1",
            "twice.result => r2",
            "sent.url => r3",
            "sent.status => r4",
            "answer.status => r5",
            "message.message => r6",
            "error.message => r7",
        ],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == [42, 84, site + "/echo?x=1", 0, 200, "hello from page", "boom"]
    assert done.span("attached")["attributes"] == {"event": "frameattached"}


@pytest.mark.parametrize(
    ("kind", "inputs", "message"),
    [
        (
            "web.wait_for_function",
            {"expression": "() => false"},
            "The script did not give a true value within 0.3 seconds.",
        ),
        (
            "web.wait_for_request",
            {"url": "**/nowhere"},
            "No answer matched within 0.3 seconds.",
        ),
        (
            "web.wait_for_message",
            {"text": "never"},
            "No message of the page came within 0.3 seconds.",
        ),
        (
            "web.wait_for_event",
            {"event": "popup"},
            "The event popup did not come within 0.3 seconds.",
        ),
    ],
)
def test_a_wait_that_does_not_end_is_a_timeout_that_says_what_it_waited_for(
    browser: WebSession, site: str, kind: str, inputs: dict[str, Any], message: str
) -> None:
    done = run(browser, [goto(site, "/wait"), node("wait", kind, inputs=inputs, timeout_ms=300)])
    status, code, said = done.failure("wait")
    assert (status, code) == ("timed_out", "web_timeout")
    # The sentence has the time that was left when the wait began: a slow machine has used
    # some of the 300 ms by then.
    assert re.fullmatch(re.escape(message).replace(r"0\.3", r"0\.[1-3]"), said), said


def test_handle_overlay_clicks_away_what_shows_up_before_an_action(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            step("handle", "web.handle_overlay", locator=css("#banner"), click=css("#close")),
            goto(site, "/banner"),
            step(
                "shown",
                "web.wait_for_function",
                expression="() => !document.getElementById('banner').hidden",
            ),
            step("go", "web.click", locator=css("#go")),
            step("out", "web.get_text", locator=css("#out")),
            step("stop", "web.handle_overlay", locator=css("#banner"), action="remove"),
            script("hidden", "document.getElementById('banner').hidden"),
        ],
        ["out.text => r1", "hidden.result => r2"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == ["went", True]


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


def test_the_new_reading_nodes_give_states_html_the_page_boxes_and_texts(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/state"),
            step("off", "web.get_state", locator=css("#off"), state="disabled"),
            step("shown", "web.get_state", locator=css("#hid"), state="visible"),
            # Visible and hidden do not wait for an element that is not there.
            step("none", "web.get_state", locator=css("#nothing"), state="hidden"),
            step("inner", "web.get_html", locator=css("#help")),
            step("whole", "web.get_html"),
            step("page", "web.get_page"),
            step("box", "web.get_box", locator=css("#on")),
            step("no_box", "web.get_box", locator=css("#hid")),
            step("texts", "web.get_texts", locator=css("option")),
        ],
        [
            "off.value => r1",
            "shown.value => r2",
            "none.value => r3",
            "inner.html => r4",
            "page.title => r5",
            "page.url => r6",
            "box.found => r7",
            "no_box.found => r8",
            "no_box.box => r9",
            "texts.texts => r10",
            "whole.html => r11",
            "box.box => r12",
        ],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen[:10] == [
        True,
        False,
        True,
        "Type a word",
        "State",
        site + "/state",
        True,
        False,
        {},
        ["Red", "Green", "Blue"],
    ]
    whole, box = done.seen[10:]
    assert isinstance(whole, str) and "<title>State</title>" in whole
    assert isinstance(box, dict) and set(box) == {"x", "y", "width", "height"}
    assert box["width"] > 0
    assert done.span("off")["attributes"]["state"] == "disabled"


def test_scripts_and_styles_go_into_the_page(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [
            goto(site, "/"),
            step("content", "web.set_content", html="<title>Made</title><p id='made'>Made</p>"),
            step("style", "web.add_style", css="#made { color: rgb(0, 128, 0) }"),
            step(
                "green",
                "web.assert_property",
                locator=css("#made"),
                property="css",
                name="color",
                expected="rgb(0, 128, 0)",
            ),
            step("script", "web.add_script", script="document.body.dataset.added = 'yes'"),
            script("added", "[document.title, document.body.dataset.added]"),
            step("early", "web.add_script", script="window.early = 1", every_document=True),
            goto(site, "/second", "second"),
            script("seen", "window.early"),
        ],
        ["added.result => r1", "seen.result => r2"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen == [["Made", "yes"], 1]
    empty = run(browser, [step("script", "web.add_script", script=" ")])
    assert empty.failure("script")[:2] == ("failed", "script_empty")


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


def test_upload_a_file_of_the_test_case_and_one_that_was_downloaded(
    browser: WebSession, site: str
) -> None:
    done = run(
        browser,
        [
            goto(site, "/files"),
            step("upload", "web.upload_file", locator=css("#upload"), file="invoice.pdf"),
            step("uploaded", "web.get_text", locator=css("#out")),
            step("download", "web.download", locator=css("#report")),
            step("again", "web.upload_file", locator=css("#upload")),
            script("size", "upload.files[0].size"),
            # A button that opens the file chooser of the page.
            step(
                "chooser", "web.upload_file", locator=css("#choose"), file="notes.txt", chooser=True
            ),
            step("chosen", "web.get_text", locator=css("#out")),
        ],
        [
            "uploaded.text => r1",
            "download.file_name => r2",
            "download.size_bytes => r3",
            "size.result => r4",
            "chosen.text => r5",
            "download.path => r6",
        ],
        links=["download.path => again.file"],
    )
    assert done.recorder.exit == "ok", done.ended()
    assert done.seen[:5] == ["invoice.pdf", "report.txt", 9, 9, "notes.txt"]
    path = done.seen[5]
    assert isinstance(path, str)
    assert Path(path).read_bytes() == b"a report\n"


def test_a_pdf_of_the_page_is_a_file_of_the_run(browser: WebSession, site: str) -> None:
    done = run(
        browser,
        [goto(site, "/"), step("pdf", "web.pdf", name="home", landscape=True)],
        ["pdf.path => r1", "pdf.size_bytes => r2"],
    )
    assert done.recorder.exit == "ok", done.ended()
    path, size = done.seen
    assert isinstance(path, str) and Path(path).name == "home.pdf"
    assert Path(path).read_bytes().startswith(b"%PDF")
    assert size == Path(path).stat().st_size
    wrong = run(browser, [step("pdf", "web.pdf", paper="A9")])
    assert wrong.failure("pdf")[:2] == ("failed", "paper_invalid")


NOT_ALLOWED = (
    "failed",
    "file_not_allowed",
    "The file must be a file of the assets of the test case, by its name, the file of a "
    "file parameter, or a file that a step of this run wrote.",
)


@pytest.mark.parametrize(
    ("file", "failure"),
    [
        (
            "nothing.txt",
            (
                "failed",
                "file_not_found",
                "The file was not found among the files of the test case or of this run.",
            ),
        ),
        ("../invoice.pdf", NOT_ALLOWED),
        ("files/invoice.pdf", NOT_ALLOWED),
        ("..", NOT_ALLOWED),
    ],
)
def test_a_file_to_upload_is_a_file_of_the_test_case(
    browser: WebSession, site: str, file: str, failure: tuple[str, str, str]
) -> None:
    done = run(
        browser,
        [
            goto(site, "/files"),
            step("upload", "web.upload_file", locator=css("#upload"), file=file),
        ],
    )
    assert done.failure("upload") == failure


def test_no_other_file_of_the_machine_can_be_uploaded(
    browser: WebSession, site: str, tmp_path: Path
) -> None:
    outside = tmp_path / "private.txt"
    outside.write_bytes(b"private")
    done = run(
        browser,
        [
            goto(site, "/files"),
            node(
                "upload",
                "web.upload_file",
                inputs={"locator": css("#upload"), "file": str(outside)},
                on_failure="continue",
            ),
            step("drop", "web.drop", locator=css("#upload"), files=[str(outside)]),
        ],
    )
    assert done.failure("upload") == NOT_ALLOWED
    assert done.failure("drop") == NOT_ALLOWED
    # A path that starts in the folder of the run and leaves it.
    written = browser.new_file("written.txt")
    escape = str(written.parent / ".." / ".." / outside.name)
    with pytest.raises(WebFailure) as raised:
        browser.input_file(escape)
    assert raised.value.code == "file_not_allowed"
    link = written.parent / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("This machine does not let the tests make a link.")
    with pytest.raises(WebFailure) as raised:
        browser.input_file(str(link))
    assert raised.value.code == "file_not_allowed"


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
