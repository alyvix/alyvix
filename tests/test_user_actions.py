# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the recorder sees of a user: the tests are the user, with the mouse and the keyboard
of the browser library, whose events the pages take for real ones."""

import inspect
import json
import logging
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from playwright._impl.browser_context import BrowserContext
from playwright._impl.page import Page as ImplPage
from playwright.sync_api import Locator, Page
from specs import validator_for

from alyvix.web import BrowserSettings, WebSession, user_actions
from alyvix.web.user_actions import (
    Shot,
    UserAction,
    UserActions,
    capture_context,
    to_locator,
)

PASSWORD = "not-a-real-password"  # noqa: S105
FORM = """
<h1>Sign in</h1>
<label>User <input name="user"></label>
<label>Password <input name="password" type="password"></label>
<label><input type="checkbox" name="agree"> I agree</label>
<label>Color <select name="color"><option>red</option><option>green</option></select></label>
<button type="button">Save</button>
<a href="/next">Next page</a>
<iframe srcdoc="<button>Inner</button>" title="inner"></iframe>
"""
PAGES = {
    "/form": FORM,
    "/next": "<h1>Next</h1><button type='button'>Done</button>",
    "/moved": "<script>location.replace('/next')</script>",
}
LOCATOR = validator_for("common.schema.json#/$defs/locator")
CONTEXT = validator_for("screenshots-index.schema.json#/$defs/captureContext")
# Longer than the time the recorder holds back a click and a navigation.
SETTLED_MS = 1500


class Watch:
    """A recording on a headless browser, and what it told."""

    def __init__(self, session: WebSession, *, pictures: bool = True) -> None:
        self.told: list[UserAction] = []
        self.session = session
        self.actions = UserActions(session, self.told.append, pictures=pictures)

    @property
    def page(self) -> Page:
        return self.session.page

    def settle(self, milliseconds: float = SETTLED_MS) -> bool:
        """Let the recorder work for a while. False when the recording is over."""
        going = True
        for _ in range(round(milliseconds / 50)):
            going = self.actions.wait(50)
        return going

    def click(self, element: Locator) -> None:
        """A click of the mouse on the middle of an element, as a user does it."""
        box = element.bounding_box()
        assert box is not None
        self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    def nodes(self) -> list[UserAction]:
        """What was told, with more text in a field as one action."""
        merged: list[UserAction] = []
        for action in self.told:
            if action.updates:
                merged[-1] = action
            else:
                merged.append(action)
        return merged

    def names(self) -> list[str]:
        return [action.name for action in self.nodes()]


@pytest.fixture
def watch() -> Iterator[Callable[..., Watch]]:
    sessions: list[WebSession] = []

    def make(*, pictures: bool = True, scale: float = 1.0) -> Watch:
        session = WebSession(BrowserSettings(device_scale_factor=scale))
        sessions.append(session)
        return Watch(session, pictures=pictures)

    yield make
    for session in sessions:
        session.close()


def test_a_click_that_the_library_tells_late_comes_before_its_navigation(
    watch: Callable[..., Watch], site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle()
    # A busy machine: the library tells the click long after the page arrived.
    tell = made.actions.action_added
    late: list[tuple[Any, ...]] = []
    monkeypatch.setattr(made.actions, "action_added", lambda *told: late.append(told))
    made.click(made.page.get_by_role("link", name="Next page"))
    made.page.wait_for_url("**/next")
    assert made.settle()
    assert made.names() == ["goto", "reached"]

    for told in late:
        tell(*told)
    assert made.settle()
    assert made.names() == ["goto", "reached", "click", "reached"]


def test_a_click_comes_before_its_navigation_when_the_clock_stands_still(
    watch: Callable[..., Watch], site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle()
    # The clock of Windows on Python 3.12 and older moves in steps of 16 ms: the click and
    # the navigation come in at the same time.
    still = time.monotonic()
    with monkeypatch.context() as patch:
        patch.setattr(user_actions, "time", SimpleNamespace(monotonic=lambda: still))
        made.click(made.page.get_by_role("link", name="Next page"))
        made.page.wait_for_url("**/next")
    assert made.settle()
    assert made.names() == ["goto", "reached", "click", "reached"]


def test_a_click_that_leaves_the_page_does_not_wait_for_its_picture(
    watch: Callable[..., Watch], site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle()
    # The browser may never answer a screenshot that it gets while the page leaves:
    # the picture of the link comes long after the next page, and shows that page.
    take = made.actions._picture
    late = iter([True])

    def picture(page: Page, *given: Any) -> Shot | None:
        if next(late, False):
            page.wait_for_timeout(SETTLED_MS + 500)
            return Shot(b"the next page")
        return take(page, *given)

    monkeypatch.setattr(made.actions, "_picture", picture)
    made.click(made.page.get_by_role("link", name="Next page"))
    made.page.wait_for_url("**/next")
    assert made.settle()
    assert made.names() == ["goto", "reached", "click", "reached"]
    # The late picture has come by now, and nothing takes it.
    assert made.settle(1000)
    assert made.nodes()[2].shot is None


ONLY_THE_BAR = "x-alyvix-recorder { display: none !important; }"


def marked(page: Page) -> bool:
    """True when the library draws something over the page: a picture without the bar is
    another one without what the library draws too."""
    return page.screenshot(style=ONLY_THE_BAR) != page.screenshot(style=user_actions._NO_BAR)


def test_the_library_marks_the_element_under_the_mouse_only_while_the_actions_are_told(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form", wait_for_user=True)
    assert made.settle(300)
    box = made.page.get_by_role("button", name="Save").bounding_box()
    assert box is not None
    over = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    # The user still prepares the page: nothing is told, nothing is marked, and the tools
    # of the bar are off.
    made.page.mouse.move(*over)
    assert made.settle(300)
    assert not marked(made.page)
    tools = made.page.locator("x-alyvix-recorder .tool")
    assert tools.count() == 4
    assert made.page.locator("x-alyvix-recorder .tool.disabled").count() == 4

    made.click(made.page.locator("x-alyvix-recorder .main"))
    assert made.settle(700)
    made.page.mouse.move(over[0] + 1, over[1])
    assert made.settle(300)
    assert marked(made.page)
    # The page functions of the library that the bar calls.
    for name in ("__pw_recorderState", "__pw_recorderSetMode", "__pw_recorderSetOverlayState"):
        assert made.page.evaluate(f"typeof window.{name}") == "function"
    assert made.page.locator("x-alyvix-recorder .tool.disabled").count() == 0
    assert made.page.locator("x-alyvix-recorder .dot.on").count() == 1

    made.actions.stop()
    made.page.mouse.move(over[0], over[1])
    made.page.wait_for_timeout(300)
    assert not marked(made.page)


def test_a_tool_of_the_bar_makes_an_assertion_and_the_next_click_keeps_its_own_picture(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle(700)
    page = made.page
    tool = page.locator("x-alyvix-recorder [data-mode=assertingVisibility]")
    made.click(tool)
    assert made.settle(700)
    assert "toggled" in (tool.get_attribute("class") or "")
    # In this mode a click is the assertion: the page does not get it.
    made.click(page.get_by_role("heading", name="Sign in"))
    assert made.settle(700)
    # The library goes back to recording by itself, and the bar shows it.
    assert "toggled" not in (tool.get_attribute("class") or "")
    save = page.get_by_role("button", name="Save")
    place = save.bounding_box()
    made.click(save)
    assert made.settle()
    made.actions.stop()

    assert made.names() == ["goto", "reached", "assert_visible", "click"]
    asserted, click = made.nodes()[2:]
    assert asserted.locator == {"strategy": "role", "role": "heading", "name": "Sign in"}
    # The click that made the assertion is not taken for the click on the button.
    assert click.shot is not None and click.shot.rect is not None and place is not None
    assert click.shot.rect == pytest.approx(
        [place["x"], place["y"], place["width"], place["height"]], abs=1
    )


def test_a_picture_that_covers_secrets_shows_neither_the_bar_nor_the_marks(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle(700)
    page = made.page
    box = page.get_by_role("button", name="Save").bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert made.settle(300)
    assert marked(page)

    # The cover of a secret is drawn as the marks are, and it stays in the picture.
    cover = [page.get_by_role("heading", name="Sign in")]
    with_marks = made.session.screenshot(page, mask=cover, timeout_ms=5000)
    style = made.actions.picture_style(page)
    picture = made.session.screenshot(page, mask=cover, timeout_ms=5000, style=style)
    assert picture != with_marks
    # After the recording the page has no bar and no mark, and the mouse is where it was.
    made.actions.stop()
    page.wait_for_timeout(300)
    assert picture == made.session.screenshot(page, mask=cover, timeout_ms=5000)
    assert picture != page.screenshot()


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("www.example.com/a?b=1", "https://www.example.com/a?b=1"),
        (" example.com ", "https://example.com"),
        ("localhost:8080/app", "http://localhost:8080/app"),
        ("127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("http://example.com", "http://example.com"),
        ("about:blank", "about:blank"),
    ],
)
def test_an_address_without_a_scheme_is_completed_as_a_browser_does(
    typed: str, address: str
) -> None:
    assert user_actions._address(typed) == address


def test_the_recorder_of_the_library_is_where_alyvix_uses_it() -> None:
    # An internal part of the browser library: an upgrade that moves it must fail here.
    start = inspect.signature(BrowserContext._start_recording)
    assert list(start.parameters) == ["self", "params", "event_sink"]
    assert list(inspect.signature(BrowserContext._stop_recording).parameters) == ["self"]
    # The pick of a page is what makes the recorder in its full form.
    assert callable(Page.cancel_pick_locator)
    assert list(inspect.signature(ImplPage.pick_locator).parameters) == ["self"]


def test_the_actions_of_a_user_are_told_in_their_order(
    watch: Callable[..., Watch], site: str, caplog: pytest.LogCaptureFixture
) -> None:
    # A failure shows when each action and each navigation came.
    caplog.set_level(logging.DEBUG, logger="alyvix.web.user_actions")
    made = watch()
    made.actions.start(site + "/form")
    page = made.page
    made.click(page.get_by_label("User"))
    page.keyboard.type("guest")
    page.keyboard.press("Tab")
    page.keyboard.type(PASSWORD)
    made.click(page.get_by_label("I agree"))
    page.get_by_label("Color").select_option("green")
    made.click(page.frame_locator("iframe").get_by_role("button", name="Inner"))
    page.get_by_role("button", name="Save").dblclick()
    made.click(page.get_by_role("link", name="Next page"))
    page.wait_for_url("**/next")
    assert made.settle()
    made.actions.stop()

    nodes = made.nodes()
    assert made.names() == [
        "goto",
        "reached",
        "click",
        "fill",
        "press",
        "fill",
        "check",
        "select",
        "click",
        "click",
        "click",
        "reached",
    ]
    for action in nodes:
        if action.locator is not None:
            LOCATOR.validate(action.locator)
    assert nodes[0].values == {"url": site + "/form"}
    assert nodes[1].values == {"url": site + "/form"}
    user = {"strategy": "role", "role": "textbox", "name": "User"}
    assert (nodes[2].locator, nodes[2].values["click_count"]) == (user, 1)
    assert (nodes[3].locator, nodes[3].values, nodes[3].hidden) == (user, {"text": "guest"}, False)
    assert nodes[4].values == {"key": "Tab"}
    assert nodes[6].locator == {"strategy": "role", "role": "checkbox", "name": "I agree"}
    assert nodes[7].values == {"options": ["green"]}
    # An element of a frame: the frame, then the element inside it.
    assert nodes[8].locator == {
        "strategy": "frame",
        "value": 'iframe[title="inner"]',
        "locator": {"strategy": "role", "role": "button", "name": "Inner"},
    }
    assert nodes[9].values["click_count"] == 2
    # The click that leads to another page stays before the page that was reached.
    assert nodes[10].locator == {"strategy": "role", "role": "link", "name": "Next page"}
    assert nodes[11].values == {"url": site + "/next"}


def test_a_text_that_its_field_hides_is_never_told(watch: Callable[..., Watch], site: str) -> None:
    made = watch()
    made.actions.start(site + "/form")
    made.click(made.page.get_by_label("Password"))
    made.page.keyboard.type(PASSWORD)
    made.settle()
    made.actions.stop()

    typed = [action for action in made.told if action.name == "fill"]
    assert typed and all(action.hidden and action.values == {} for action in typed)
    assert PASSWORD not in repr(made.told)


def test_an_action_has_the_picture_of_the_page_and_the_place_of_its_element(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch(scale=2.0)
    made.actions.start(site + "/form")
    page = made.page
    save = page.get_by_role("button", name="Save")
    inner = page.frame_locator("iframe").get_by_role("button", name="Inner")
    places = [save.bounding_box(), inner.bounding_box()]
    made.click(save)
    made.click(inner)
    made.settle()
    made.actions.stop()

    clicks = [action for action in made.nodes() if action.name == "click"]
    assert len(clicks) == 2
    for action, place in zip(clicks, places, strict=True):
        assert action.shot is not None and action.shot.rect is not None and place is not None
        assert action.shot.png.startswith(b"\x89PNG")
        # Device pixels: twice the CSS pixels of the page.
        expected = [place["x"] * 2, place["y"] * 2, place["width"] * 2, place["height"] * 2]
        assert action.shot.rect == pytest.approx(expected, abs=1)
    # The pages that were opened and reached have their picture too, without a rectangle.
    reached = made.nodes()[1]
    assert reached.shot is not None and reached.shot.rect is None
    CONTEXT.validate(capture_context(made.session))
    assert capture_context(made.session)["device_scale_factor"] == 2.0


def test_no_picture_is_taken_when_the_recording_wants_none(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch(pictures=False)
    made.actions.start(site + "/form")
    made.click(made.page.get_by_role("button", name="Save"))
    made.settle()
    made.actions.stop()
    assert made.names() == ["goto", "reached", "click"]
    assert all(action.shot is None for action in made.told)


def test_an_address_that_the_user_opens_is_a_goto_and_redirects_are_one_arrival(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/moved")
    made.settle()
    # As the address bar does it: a navigation that no action of the page caused.
    made.page.goto(site + "/form")
    made.settle()
    made.actions.stop()
    assert [(action.name, action.values["url"]) for action in made.nodes()] == [
        ("goto", site + "/moved"),
        ("reached", site + "/next"),
        ("goto", site + "/form"),
        ("reached", site + "/form"),
    ]


def test_the_bar_ends_the_recording_and_is_not_an_action(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    made.settle(300)
    bar = made.page.locator("x-alyvix-recorder .main")
    assert bar.inner_text() == "Finish recording"
    made.click(bar)
    assert not made.settle()
    assert made.actions.left
    made.actions.stop()
    assert made.names() == ["goto", "reached"]
    # No picture shows the bar, and it goes away with the recording.
    assert made.page.locator("x-alyvix-recorder").count() == 0


def test_a_recording_that_waits_tells_nothing_until_the_user_starts_it(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form", wait_for_user=True)
    made.click(made.page.get_by_role("button", name="Save"))
    made.settle()
    assert made.told == []
    bar = made.page.locator("x-alyvix-recorder .main")
    assert bar.inner_text() == "Start recording"
    made.click(bar)
    made.settle(300)
    assert bar.inner_text() == "Finish recording"
    made.click(made.page.get_by_label("I agree"))
    made.settle()
    made.click(bar)
    assert not made.settle()
    made.actions.stop()
    # Neither the start address nor what was done before the start is told.
    assert made.names() == ["check"]

    # A recording that is stopped while it waits ends without a word.
    made.actions.start(wait_for_user=True)
    made.settle(300)
    made.actions.stop()
    assert made.names() == ["check"]
    assert made.page.locator("x-alyvix-recorder").count() == 0


def test_a_browser_that_the_user_closes_ends_the_recording(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    made.settle(300)
    made.page.close()
    assert not made.settle(300)
    assert made.actions.left
    made.actions.stop()
    assert made.names() == ["goto", "reached"]


def test_a_recording_starts_again_on_the_same_browser(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    made.click(made.page.get_by_role("button", name="Save"))
    made.settle()
    made.actions.stop()
    # Between two recordings nothing is told.
    made.click(made.page.get_by_role("button", name="Save"))
    made.page.wait_for_timeout(700)
    assert made.names() == ["goto", "reached", "click"]

    made.actions.start()
    made.click(made.page.get_by_label("I agree"))
    made.settle()
    made.actions.stop()
    assert made.names() == ["goto", "reached", "click", "check"]


def test_what_the_tools_of_the_library_make_is_told_with_its_values(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    made.settle()
    made.told.clear()
    # The dialogs and the menu are drawn by the library inside the page: their events are
    # given here as the library gives them, with the line of code that leaves the snapshot out.
    locator = {"kind": "role", "body": "button", "options": {"attrs": [], "name": "Save"}}
    for raw in (
        {"name": "assertVisible"},
        {"name": "assertText", "text": "Save", "substring": True},
        {"name": "assertValue", "value": "guest"},
        {"name": "assertChecked", "checked": False},
        {"name": "assertSnapshot", "ariaSnapshot": "- button"},
        {"name": "hover"},
        {"name": "setInputFiles", "files": ["a.txt", "b.txt"]},
        {"name": "setInputFiles", "files": []},
    ):
        action = {**raw, "selector": "internal:role=button"}
        line = {key: value for key, value in action.items() if key != "ariaSnapshot"}
        code = json.dumps({**line, "locator": locator, "signals": []})
        made.actions.action_added(made.page._impl_obj, action, code)
    made.settle(200)
    made.actions.stop()
    assert [(action.name, action.values) for action in made.told] == [
        ("assert_visible", {}),
        ("assert_text", {"text": "Save", "substring": True}),
        ("assert_value", {"text": "guest"}),
        ("assert_checked", {"checked": False}),
        ("assert_snapshot", {"text": "- button"}),
        ("hover", {}),
        ("upload_file", {"file": "a.txt"}),
    ]
    assert all(
        action.locator == {"strategy": "role", "role": "button", "name": "Save"}
        for action in made.told
    )


ROLE: dict[str, Any] = {"kind": "role", "body": "button", "options": {"attrs": [], "name": "Go"}}


@pytest.mark.parametrize(
    ("tree", "expected"),
    [
        (ROLE, {"strategy": "role", "role": "button", "name": "Go"}),
        (
            {
                "kind": "role",
                "body": "heading",
                "options": {
                    "attrs": [
                        {"name": "level", "value": 2},
                        {"name": "includeHidden", "value": True},
                    ],
                    "name": "Go",
                    "exact": True,
                },
            },
            {
                "strategy": "role",
                "role": "heading",
                "name": "Go",
                "exact": True,
                "level": 2,
                "include_hidden": True,
            },
        ),
        (
            {"kind": "label", "body": "User", "options": {"exact": True}},
            {"strategy": "label", "name": "User", "exact": True},
        ),
        (
            {"kind": "test-id", "body": "save", "options": {}},
            {"strategy": "test_id", "value": "save"},
        ),
        (
            {"kind": "default", "body": "#main", "options": {"hasText": "Hello"}, "next": ROLE},
            {
                "strategy": "css",
                "value": "#main",
                "has_text": "Hello",
                "locator": {"strategy": "role", "role": "button", "name": "Go"},
            },
        ),
        (
            {"kind": "default", "body": "//div[1]", "options": {}},
            {"strategy": "xpath", "value": "//div[1]"},
        ),
        (
            {
                "kind": "text",
                "body": "Row",
                "options": {},
                "next": {"kind": "nth", "body": "2", "options": {}},
            },
            {"strategy": "text", "name": "Row", "nth": 2},
        ),
        (
            {
                "kind": "text",
                "body": "Row",
                "options": {},
                "next": {
                    "kind": "has-text",
                    "body": "new",
                    "options": {},
                    "next": {"kind": "first", "body": "", "options": {}},
                },
            },
            {"strategy": "text", "name": "Row", "has_text": "new", "nth": 0},
        ),
        (
            {
                "kind": "default",
                "body": "li",
                "options": {},
                "next": {"kind": "has", "body": '{"kind":"alt","body":"Logo","options":{}}'},
            },
            {"strategy": "css", "value": "li", "has": {"strategy": "alt", "name": "Logo"}},
        ),
        (
            {"kind": "frame-locator", "body": "#pay", "options": {}, "next": ROLE},
            {
                "strategy": "frame",
                "value": "#pay",
                "locator": {"strategy": "role", "role": "button", "name": "Go"},
            },
        ),
        (
            {
                "kind": "title",
                "body": "Payment",
                "options": {},
                "next": {"kind": "frame", "body": "", "options": {}, "next": ROLE},
            },
            {
                "strategy": "title",
                "name": "Payment",
                "frame": True,
                "locator": {"strategy": "role", "role": "button", "name": "Go"},
            },
        ),
    ],
)
def test_a_locator_of_the_library_becomes_a_locator_of_a_test_case(
    tree: dict[str, Any], expected: dict[str, Any]
) -> None:
    locator = to_locator(tree, "the selector")
    assert locator == expected
    LOCATOR.validate(locator)


@pytest.mark.parametrize(
    "tree",
    [
        {"kind": "something-new", "body": "x", "options": {}},
        # A regular expression arrives as an empty object.
        {"kind": "text", "body": {}, "options": {}},
        # A filter with nothing before it, and two filters of one kind.
        {"kind": "nth", "body": "1", "options": {}},
        {
            "kind": "text",
            "body": "Row",
            "options": {},
            "next": {
                "kind": "nth",
                "body": "1",
                "options": {},
                "next": {"kind": "has-text", "body": "x", "options": {}},
            },
        },
        {"kind": "frame-locator", "body": "#pay", "options": {}},
    ],
)
def test_a_locator_that_the_rules_do_not_know_keeps_the_selector_of_the_library(
    tree: dict[str, Any],
) -> None:
    locator = to_locator(tree, "internal:role=button")
    assert locator == {"strategy": "css", "value": "internal:role=button"}
    LOCATOR.validate(locator)


def test_a_message_that_a_script_of_the_page_made_up_gives_no_error_back(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle(700)
    page = made.page
    # An error would go back to the page with the places of the files of the program.
    for message in (
        "{kind: 'event', target: 't', detail: 'x'}",
        "{kind: 'event', target: 't', detail: {}}",
        "{kind: 'target', id: 't', rect: 'here'}",
        "{kind: 'target', id: 't', rect: [1, 'a', {}, null]}",
        "'event'",
    ):
        assert page.evaluate(f"window.__alyvix_recorder({message})") is None
    assert made.settle(300)


def test_the_pictures_of_a_recording_cover_what_got_a_secret(
    watch: Callable[..., Watch], site: str
) -> None:
    made = watch()
    made.actions.start(site + "/form")
    assert made.settle(700)
    page = made.page
    # A run that paused before the recording filled a secret here.
    made.session.cover(page.get_by_role("heading", name="Sign in"), "heading")
    shot = made.actions._picture(page, None)
    assert shot is not None
    style = made.actions.picture_style(page)
    assert shot.png == made.session.screenshot(page, timeout_ms=5000, style=style)
    assert shot.png != page.screenshot(style=user_actions._NO_BAR)
