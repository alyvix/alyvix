# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Code that works with the browser library itself is measured call by call: a whole script
that a test case runs as it is, with its own browser, and a code node that takes the page of
the run."""

import pytest
from code_cases import CodeRun, code_case, python, run_code
from flows import node
from playwright._impl.channel_owner import ChannelOwner
from playwright._impl.client_instrumentation import ClientInstrumentation
from playwright.async_api import _context_manager as async_manager
from playwright.sync_api import _context_manager as sync_manager

from alyvix.web import WebSession, library_hook

PAGES: dict[str, str | bytes] = {
    "/form": """<title>Form</title>
        <label>User <input id="user"></label>
        <button onclick="out.textContent = 'hello ' + user.value">Go</button>
        <input id="a"><input id="b">
        <p id="out"></p>""",
}

SYNC = """
from playwright.sync_api import expect, sync_playwright

with sync_playwright() as library:
    # The run has no window: the one that the script asks for is not opened.
    browser = library.chromium.launch(headless=False)
    page = browser.new_page()
    page.goto("{site}/form")
    assert "Headless" in page.evaluate("navigator.userAgent")
    page.get_by_label("User").fill("anna")
    page.get_by_role("button", name="Go").click()
    expect(page.locator("#out")).to_have_text("hello anna")
    assert page.title() == "Form"
    browser.close()
"""

ASYNC = """
import asyncio

from playwright.async_api import async_playwright, expect


async def main() -> None:
    async with async_playwright() as library:
        browser = await library.chromium.launch()
        page = await browser.new_page()
        await page.goto("{site}/form")
        await page.get_by_label("User").fill("anna")
        await page.get_by_role("button", name="Go").click()
        await expect(page.locator("#out")).to_have_text("hello anna")
        # Two calls at the same time, each on its page: one of them is measured.
        other = await browser.new_page()
        await other.goto("{site}/form")
        await asyncio.gather(page.locator("#a").fill("one"), other.locator("#b").fill("two"))
        await expect(page.locator("#a")).to_have_value("one")
        await expect(other.locator("#b")).to_have_value("two")
        await browser.close()


asyncio.run(main())
"""

LATE = """
from playwright.sync_api import TimeoutError, sync_playwright

with sync_playwright() as library:
    browser = library.chromium.launch()
    page = browser.new_page()
    page.goto("{site}/form")
    try:
        page.locator("#never").click(timeout=300)
    except TimeoutError:
        page.get_by_label("User").fill("late")
    browser.close()
"""

RAW = """
from alyvix import node, web

@node
def run(ctx) -> None:
    web.goto(ctx.params["shop"] + "/form")
    page = web.raw_page()
    page.get_by_label("User").fill("anna")
    page.keyboard.press("Tab")
    assert page.locator("#user").input_value() == "anna"
"""


def script(source: str, site: str) -> CodeRun:
    case = code_case([node("n1", "code.script")], {"code/n1.py": source.format(site=site)})
    return run_code(case)


def test_a_script_of_the_library_gives_one_span_per_action(site: str) -> None:
    done = script(SYNC, site)
    address = site.partition("://")[2]
    assert done.outcome.exit == "ok", done.outcome.error_message
    # What only reads the page (`evaluate`, `title`) has no span.
    assert [(name, status) for name, status, _ in done.details()] == [
        (f"goto {address}/form", "ok"),
        ('fill "User"', "ok"),
        ('click "Go"', "ok"),
        ('assert text "#out"', "ok"),
    ]
    # The pages of the browser of the script are timed in the page, as those of the run are.
    assert done.span(f"goto {address}/form")["timing_source"] == "browser"
    assert done.span('click "Go"')["timing_source"] == "browser"


def test_a_script_of_the_asynchronous_interface_is_measured_too(site: str) -> None:
    done = script(ASYNC, site)
    assert done.outcome.exit == "ok", done.outcome.error_message
    names = [name for name, _, _ in done.details()]
    address = site.partition("://")[2]
    assert names[:5] == [
        f"goto {address}/form",
        'fill "User"',
        'click "Go"',
        'assert text "#out"',
        f"goto {address}/form",
    ]
    assert len(names) == 8
    assert names[5] in ('fill "#a"', 'fill "#b"')
    assert names[6:] == ['assert value "#a"', 'assert value "#b"']


def test_a_call_that_ends_its_time_is_a_timed_out_span_and_the_script_goes_on(site: str) -> None:
    done = script(LATE, site)
    # The script got the error of the library and handled it.
    assert done.outcome.exit == "ok", done.outcome.error_message
    late = done.span('click "#never"')
    assert (late["status"], late["error_code"]) == ("timed_out", "web_timeout")
    assert done.span('fill "User"')["status"] == "ok"


def test_the_page_of_the_run_is_measured_in_a_code_node(site: str) -> None:
    case = code_case(
        [python("order")],
        {"code/order.py": RAW},
        parameters=[{"name": "shop", "type": "string"}],
    )
    done = run_code(case, arguments={"shop": site})
    assert done.outcome.exit == "ok", done.outcome.error_message
    # The call of `alyvix.web` is one span, not two.
    assert [name for name, _, _ in done.details()] == [
        f"goto {site.partition('://')[2]}/form",
        'fill "User"',
        "press Tab",
    ]
    assert done.span('fill "User"')["timing_source"] == "browser"


def test_the_library_has_the_names_that_the_hook_needs(monkeypatch: pytest.MonkeyPatch) -> None:
    # The hook is in place: a frame of it has a file name of the library.
    assert ChannelOwner._wrap_api_call.__code__.co_filename.endswith("_alyvix_call_hook.py")
    monkeypatch.setattr(library_hook, "_original", None)
    monkeypatch.delattr(ChannelOwner, "_wrap_api_call")
    with pytest.raises(RuntimeError, match="call hook"):
        library_hook.install()


@pytest.mark.parametrize(
    "name",
    [
        "run_before_create_browser_context",
        "run_after_create_browser_context",
        "run_before_close_browser_context",
    ],
)
def test_the_library_tells_its_listeners_about_the_contexts(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The recording of a browser of the code hangs on these: without one of them the
    # package must not load.
    monkeypatch.setattr(library_hook, "_original", None)
    monkeypatch.delattr(ClientInstrumentation, name)
    with pytest.raises(RuntimeError, match="call hook"):
        library_hook.install()


def test_the_stop_of_the_library_goes_through_the_hook() -> None:
    # A context that the code left open is closed there, so that its video is complete.
    for manager, stop in (
        (sync_manager.PlaywrightContextManager, "__exit__"),
        (async_manager.PlaywrightContextManager, "__aexit__"),
    ):
        assert vars(manager)[stop].__module__ == library_hook.__name__


MIXED = """
from alyvix import web
from playwright.sync_api import sync_playwright

with sync_playwright() as library:
    browser = library.chromium.launch()
    web.goto("{site}/form")
"""

WITH_WEB = """
from alyvix import web

web.goto("{site}/form")
"""

BEFORE = """
from alyvix import node, web

@node
def run(ctx) -> None:
    web.goto(ctx.params["shop"] + "/form")
"""


def test_code_that_starts_the_library_cannot_use_the_browser_of_the_run(site: str) -> None:
    done = script(MIXED, site)
    assert done.outcome.error_code == "browser_apart"
    assert "a browser of its own" in (done.outcome.error_message or "")


def test_a_script_with_its_own_browser_runs_after_a_node_in_the_browser_of_the_run(
    site: str,
) -> None:
    case = code_case(
        [python("order"), node("n1", "code.script")],
        {"code/order.py": BEFORE, "code/n1.py": SYNC.format(site=site)},
        parameters=[{"name": "shop", "type": "string"}],
    )
    done = run_code(case, arguments={"shop": site})
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert [name for name, _, parent in done.details() if parent == "Script 1"][1:] == [
        'fill "User"',
        'click "Go"',
        'assert text "#out"',
    ]


@pytest.mark.parametrize(("source", "started"), [(SYNC, 0), (WITH_WEB, 1)])
def test_the_browser_of_the_run_starts_ahead_only_for_code_that_works_with_it(
    site: str, monkeypatch: pytest.MonkeyPatch, source: str, started: int
) -> None:
    calls: list[WebSession] = []
    warm_up = WebSession.warm_up

    def counted(session: WebSession) -> None:
        calls.append(session)
        warm_up(session)

    monkeypatch.setattr(WebSession, "warm_up", counted)
    done = script(source, site)
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert len(calls) == started


def test_a_helper_module_that_starts_the_library_is_seen(site: str) -> None:
    case = code_case(
        [node("n1", "code.script")],
        {
            "code/lib/pages.py": (
                "from playwright.sync_api import sync_playwright\n"
                "def title(url):\n"
                "    with sync_playwright() as library:\n"
                "        browser = library.chromium.launch()\n"
                "        page = browser.new_page()\n"
                "        page.goto(url)\n"
                "        return page.title()\n"
            ),
            "code/n1.py": f"import pages\nassert pages.title('{site}/form') == 'Form'\n",
        },
    )
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert [name for name, _, _ in done.details()] == [f"goto {site.partition('://')[2]}/form"]


def test_a_secret_in_an_address_is_not_in_the_name_of_the_span(site: str) -> None:
    source = SYNC.replace('"{site}/form"', '"{site}/form#tok-12345"')
    case = code_case(
        [node("n1", "code.script")],
        {"code/n1.py": source.format(site=site)},
        parameters=[{"name": "token", "type": "secret"}],
    )
    done = run_code(case, secrets={"token": "tok-12345"})
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert done.details()[0][0] == f"goto {site.partition('://')[2]}/form#***"
