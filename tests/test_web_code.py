# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The example of "Measures in hand-written code" on local pages: a code node whose calls of
`alyvix.web` are measured without a line of code for it, and one named measure with its
limits."""

import json
from typing import Any

import pytest
from code_cases import CodeRun, code_case, python, run_code
from flows import node

PAGES: dict[str, str | bytes] = {
    "/all": """<title>All</title>
        <input id="field" value="old" aria-label="Field">
        <label><input type="checkbox" id="box"> Box</label>
        <select id="many" multiple>
            <option value="r" selected>Red</option><option value="g">Green</option>
        </select>
        <div id="zone" style="width:100px;height:50px" ondragover="event.preventDefault()"
            ondrop="event.preventDefault();
                out.textContent = 'dropped ' + event.dataTransfer.files[0].name"></div>
        <input type="file" id="upload"
            onchange="out.textContent = this.files[0].name + ':' + this.files[0].size">
        <button id="choose" onclick="upload.click()">Choose</button>
        <a id="report" href="/report.txt">Report</a>
        <button id="say" onclick="console.log('said'); fetch('/echo')">Say</button>
        <p id="out"></p>""",
    "/report.txt": b"a report\n",
    "/orders": (
        '<input placeholder="Order"'
        " onkeydown=\"if (event.key === 'Enter') location.href = '/orders/' + this.value\">"
    ),
    "/orders/42": '<p>Order 42</p><span data-testid="total">12.50</span>',
    "/menu": '<a href="/orders/42" onclick="event.preventDefault()">Orders</a>',
    # The DOM changes 300 ms after the load event.
    "/late": """<p id="late">waiting</p><script>
        addEventListener("load", () => setTimeout(() => {
            document.getElementById("late").textContent = "loaded";
        }, 300));
        </script>""",
}

EXAMPLE = """
from alyvix import node, perf, web

@node
def run(ctx, order_id: str) -> {"total": float}:
    web.goto(ctx.params["shop"] + "/orders")
    with perf.measure("search order", warning_ms=2000, critical_ms=4000):
        web.fill(web.placeholder("Order"), order_id)
        web.press("Enter")
        web.expect_url("**/orders/*")
    total = web.get_text(web.test_id("total"))
    return {"total": float(total)}
"""


def example(shop: str) -> CodeRun:
    case = code_case(
        [
            python(
                "order",
                {"order_id": "42"},
                inputs=[{"id": "order_id", "type": "string"}],
                outputs=[{"id": "total", "type": "float"}],
            ),
            node("show", "util.set_output", inputs={"name": "total"}),
        ],
        {"code/order.py": EXAMPLE},
        ["order.total => show.value"],
        parameters=[{"name": "shop", "type": "string"}],
    )
    return run_code(case, arguments={"shop": shop})


def tree(done: CodeRun) -> list[tuple[str, str, str, str]]:
    """Each span inside the code node: (kind, name, status, name of its parent)."""
    names = {span["span_id"]: span["name"] for span in done.spans}
    return [
        (span["kind"], span["name"], span["status"], names[span["parent_span_id"]])
        for span in done.spans
        if span["kind"] in ("node", "detail") and span["ref"].get("node") == "order"
    ]


def test_the_example_gives_one_span_per_call_and_the_named_measure(site: str) -> None:
    done = example(site)
    address = site.partition("://")[2]
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert done.outputs() == {"total": 12.5}
    assert tree(done) == [
        ("node", "Python code order", "ok", "main"),
        ("detail", f"goto {address}/orders", "ok", "Python code order"),
        ("detail", "search order", "ok", "Python code order"),
        ("detail", 'fill "Order"', "ok", "search order"),
        ("detail", "press Enter", "ok", "search order"),
        ("detail", "expect url **/orders/*", "ok", "search order"),
        ("detail", 'get text "total"', "ok", "Python code order"),
    ]
    measure: dict[str, Any] = done.span("search order")
    assert (measure["warning_ms"], measure["critical_ms"]) == (2000, 4000)
    assert measure["ref"] == {"graph": "main", "node": "order", "detail": "search order"}
    # The calls are timed in the page, as the web nodes are.
    assert done.span(f"goto {address}/orders")["timing_source"] == "browser"
    assert done.span('fill "Order"')["timing_source"] == "browser"


def test_the_named_measure_is_not_executed_when_the_first_line_fails() -> None:
    # Nothing listens on port 1: the page cannot be opened.
    done = example("http://127.0.0.1:1")
    assert done.outcome.error_code == "navigation_failed"
    assert tree(done) == [
        ("node", "Python code order", "failed", "main"),
        ("detail", "goto 127.0.0.1:1/orders", "failed", "Python code order"),
        ("detail", "search order", "not_executed", "Python code order"),
    ]
    assert done.span("goto 127.0.0.1:1/orders")["error_code"] == "navigation_failed"
    assert "duration_us" not in done.span("search order")


@pytest.mark.parametrize("handled", [False, True])
def test_a_wrong_locator_of_the_code_is_a_failure_of_the_node(handled: bool) -> None:
    source = (
        "from alyvix import web\n"
        "try:\n"
        "    web.click({'strategy': 'nowhere'})\n"
        "except web.WebFailure:\n"
        f"    {'pass' if handled else 'raise'}\n"
    )
    done = run_code(code_case([node("n1", "code.script")], {"code/n1.py": source}))
    assert done.outcome.error_code == (None if handled else "locator_invalid")


WATCHED = """
from alyvix import node, perf, web

@node
def run(ctx) -> None:
    shop = ctx.params["shop"]
    perf.watch_request("orders page", shop + "/orders", warning_ms=60000)
    with perf.measure("open", detail="web_vitals"):
        web.goto(shop + "/orders")
    web.goto(shop + "/orders/42")
"""


def test_the_code_names_a_request_and_asks_for_a_detail_level(site: str) -> None:
    case = code_case(
        [python("order")],
        {"code/order.py": WATCHED},
        parameters=[{"name": "shop", "type": "string"}],
    )
    done = run_code(case, arguments={"shop": site})
    address = site.partition("://")[2]
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert tree(done) == [
        ("node", "Python code order", "ok", "main"),
        ("detail", "open", "ok", "Python code order"),
        ("detail", f"goto {address}/orders", "ok", "open"),
        # The request that the watch takes: a measure of its own, under the node.
        ("detail", "orders page", "ok", "Python code order"),
        ("detail", f"goto {address}/orders/42", "ok", "Python code order"),
    ]
    # The level of the block is the level of the calls inside it, and of no other call.
    inside = done.span(f"goto {address}/orders")
    assert {"ttfb_ms", "dom_content_loaded_ms"} <= set(inside["attributes"])
    assert "attributes" not in done.span(f"goto {address}/orders/42")
    watched = done.span("orders page")
    assert watched["warning_ms"] == 60000
    assert watched["timing_source"] == "browser"


def test_the_code_follows_the_link_whose_click_opens_a_menu(site: str) -> None:
    source = (
        "from alyvix import web\n"
        f"web.goto({site + '/menu'!r})\n"
        "web.click(web.text('Orders'), follow_href=True)\n"
        "assert web.evaluate('location.pathname') == '/orders/42'\n"
    )
    done = run_code(code_case([node("n1", "code.script")], {"code/n1.py": source}))
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert done.span('click "Orders"')["timing_source"] == "browser"


FULL = """
from alyvix import node, perf, web

@node
def run(ctx) -> None:
    web.goto(ctx.params["shop"] + "/orders")
    with perf.measure("open", detail="full"):
        web.goto(ctx.params["shop"] + "/late", wait_until="load")
"""


def test_the_wait_of_level_full_in_code_is_in_no_measure(site: str) -> None:
    case = code_case(
        [python("order")],
        {"code/order.py": FULL},
        parameters=[{"name": "shop", "type": "string"}],
    )
    done = run_code(case, arguments={"shop": site})
    assert done.outcome.exit == "ok", done.outcome.error_message
    call = done.span(f"goto {site.partition('://')[2]}/late")
    stable = call["attributes"]["dom_stable_ms"]
    # The change comes 300 ms after the load event. The two times are not taken by the same
    # clock, so a few milliseconds may be missing.
    assert stable >= call["attributes"]["load_ms"] + 250
    # The call and the measure around it ended before the DOM changed: the wait of 500 ms
    # after the change is in neither of them.
    for measured in (call, done.span("open")):
        assert measured["wall_us"] < stable * 1000


EVERY_ACTION = """
from alyvix import web

site = {site!r}
field = web.css("#field")
web.goto(site + "/all")
web.assert_page("title", "All")
web.assert_state(field, "editable")
web.assert_count(web.css("option"), 2)
web.assert_property(field, "accessible_name", "Field")
web.assert_js_property(field, "value", "old")
web.assert_values(web.css("#many"), ["r"])
web.assert_text(web.css("#out"), "x", negate=True)
web.assert_value(field, "x", negate=True)
web.assert_snapshot(web.css("#out"), "- paragraph: x", negate=True)
assert web.get_state(field, "enabled")
assert '<option value="g">Green</option>' in web.get_html(web.css("#many"))
assert "<title>All</title>" in web.get_html()
assert web.get_page() == ("All", site + "/all")
assert web.get_box(field)["width"] > 0
assert web.get_texts(web.css("option")) == ["Red", "Green"]
web.clear(field)
web.focus(field)
web.insert_text("typed")
web.key("Shift")
web.key("Shift", action="up")
web.select_text(field)
web.blur(field)
web.set_checked(web.css("#box"), True)
web.dispatch_event(web.css("#box"), "click")
web.assert_state(web.css("#box"), "enabled")
web.mouse("move", position={{"x": 1, "y": 1}})
web.mouse("click", position={{"x": 1, "y": 1}})
try:
    web.tap(field)
except web.WebFailure as failure:
    assert failure.code == "touch_not_enabled"
web.upload_file(web.css("#upload"), "notes.txt")
web.assert_text(web.css("#out"), "notes.txt:5")
path, name = web.download(web.css("#report"))
web.upload_file(web.css("#upload"), path)
web.assert_text(web.css("#out"), "report.txt:9")
web.upload_file(web.css("#choose"), "notes.txt", chooser=True)
web.assert_text(web.css("#out"), "notes.txt:5")
web.drop(web.css("#zone"), files=[path])
web.assert_text(web.css("#out"), "dropped report.txt")
web.click(web.css("#say"))
assert web.wait_for_message("said") == "said"
web.click(web.css("#say"))
assert web.wait_for_request("**/echo")[1] == 200
web.wait_for_load()
assert web.wait_for_function("(n) => n + 1", 6) == 7
web.add_style("#out {{ color: rgb(1, 2, 3) }}")
web.add_script("document.title = 'Changed'")
web.assert_page("title", "Changed")
assert web.pdf(name="all").read_bytes().startswith(b"%PDF")
web.set_content(
    "<script>setTimeout(() => document.body.append(document.createElement('iframe')), 500)"
    "</script>"
)
web.wait_for_event("frameattached")
"""


def test_every_action_of_the_browser_library_is_a_function_of_the_code(site: str) -> None:
    case = code_case([node("n1", "code.script")], {"code/n1.py": EVERY_ACTION.format(site=site)})
    case.archive.insert("assets/files/notes.txt", b"notes")
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    names = [name for name, _, _ in done.details()]
    # Each call is a measure of its own, named after the call and its target.
    for name in (
        'assert editable "#field"',
        'assert count "option"',
        'get texts "option"',
        "insert text",
        "key down Shift",
        "mouse click",
        'upload file "#upload"',
        'drop "#zone"',
        "wait for message",
        "wait for request **/echo",
        "pdf",
        "wait for event frameattached",
    ):
        assert name in names, name


EVERY_SETTING = """
from datetime import UTC, datetime

from alyvix import web

site = {site!r}
web.emulate(user_agent="Probe/2.0")
web.set_permissions(["geolocation"])
web.goto(site + "/all")
web.set_geolocation(1.5, 2.5)
position = web.evaluate(
    "new Promise((done) => navigator.geolocation.getCurrentPosition("
    "(found) => done(found.coords.latitude)))"
)
assert position == 1.5
web.set_headers({{"X-Probe": "yes"}})
sent = web.evaluate("fetch('/echo').then((answer) => answer.json())")["headers"]
assert (sent["x-probe"], sent["user-agent"]) == ("yes", "Probe/2.0")
web.set_offline()
assert web.evaluate("navigator.onLine") is False
web.set_offline(False)
web.emulate_media(media="print")
assert web.evaluate("matchMedia('print').matches")
web.clock("set_fixed_time", at=datetime(2031, 5, 6, tzinfo=UTC))
assert web.evaluate("new Date().toISOString()") == "2031-05-06T00:00:00.000Z"
web.add_cookie("flavour", "chocolate")
assert web.get_cookies()["flavour"].reveal() == "chocolate"
web.set_storage("theme", "dark")
state = web.save_storage_state()
web.clear_cookies()
web.clear_storage()
assert web.get_storage() == {{}}
web.load_storage_state(state)
assert web.get_storage()["theme"].reveal() == "dark"
web.route("**/api", body="routed")
assert web.evaluate("fetch('/api').then((answer) => answer.text())") == "routed"
web.unroute("**/api")
web.unroute()
web.route_from_har("site.har")
assert web.evaluate("fetch('/saved').then((answer) => answer.text())") == "saved"
web.unroute()
web.route_web_socket("ws://127.0.0.1:1/socket", reply="pong")
web.handle_overlay(web.css("#banner"), click=web.css("#close"))
web.handle_overlay(web.css("#banner"), remove=True)
try:
    web.insert_text(web.get_cookies()["flavour"])
except web.WebFailure as failure:
    assert failure.code == "secret_refused"
else:
    raise AssertionError("a secret went into the page")
"""


def test_every_setting_of_the_browser_library_is_a_function_of_the_code(site: str) -> None:
    case = code_case([node("n1", "code.script")], {"code/n1.py": EVERY_SETTING.format(site=site)})
    case.archive.insert("assets/files/site.har", _har(site + "/saved"))
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    names = [name for name, _, _ in done.details()]
    assert {"get cookies", "save storage state", "get local storage"} <= set(names)
    # A setting is not a step of the page: it is in no measure.
    assert not [name for name in names if name.startswith(("route", "set geolocation"))]


def _har(url: str) -> bytes:
    """A network log with one answer, `saved`, inside it."""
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
            "content": {"size": 5, "mimeType": "text/plain", "text": "saved"},
            "redirectURL": "",
            "headersSize": -1,
            "bodySize": 5,
        },
        "cache": {},
        "timings": {"send": 0, "wait": 0, "receive": 0},
    }
    log = {"version": "1.2", "creator": {"name": "test", "version": "1"}, "entries": [entry]}
    return json.dumps({"log": log}).encode()


def test_a_detail_level_that_does_not_exist_fails_the_node() -> None:
    source = "from alyvix import perf\nwith perf.measure('all', detail='everything'):\n    pass\n"
    done = run_code(code_case([node("n1", "code.script")], {"code/n1.py": source}))
    assert done.outcome.error_code == "detail_invalid"
