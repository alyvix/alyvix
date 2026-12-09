# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The inspector on a real page: the tests pick with the mouse of the browser library."""

import inspect
import json
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from playwright._impl.locator import Locator as LibraryLocator
from playwright._impl.page import Page as LibraryPage
from playwright.sync_api import Locator
from specs import validator_for

from alyvix.web import BrowserSettings, WebFailure, WebSession
from alyvix.web.inspector import Inspected, Inspector, proposals, rows_of
from alyvix.web.locators import resolve

PAGE = """
<h1>Welcome</h1>
<form>
<label for="user">User name</label><input id="user" name="user" placeholder="Your name">
<label>Password <input type="password" id="pw-9f8e7d6c5b4a" value="kept-out-123"></label>
<button type="button" data-testid="save-button" id="save">Save</button>
<button type="button">Save</button>
<label><input type="checkbox" name="agree"> I agree</label>
<div class="card"><span>Plain text here</span></div>
<img src="data:," alt="Company logo" title="Logo" width="40" height="20">
</form>
<iframe srcdoc="<button>Inside</button>" title="inner"></iframe>
"""
PAGES = {"/page": PAGE}
LOCATOR = validator_for("common.schema.json#/$defs/locator")
# What `inspector.js` says of an element that has nothing to be found by.
BARE: dict[str, Any] = {
    "tag": "div",
    "id": "",
    "classes": [],
    "labels": [],
    "placeholder": "",
    "title": "",
    "alt": "",
    "test_id": "",
    "text": "",
    "attributes": {},
    "css": "body > div",
    "xpath": "/html/body/div",
    "rect": [0, 0, 10, 10],
}


class Desk:
    """An inspector on a page of the test site."""

    def __init__(self, session: WebSession) -> None:
        self.session = session
        self.inspector = Inspector(session)

    def center(self, element: Locator) -> tuple[float, float]:
        box = element.bounding_box()
        assert box is not None
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def at(self, element: Locator) -> Inspected:
        """The element as the inspector finds it at its place in a picture of the page."""
        scale = self.session.settings.device_scale_factor
        x, y = self.center(element)
        found = self.inspector.at(round(x * scale), round(y * scale))
        assert found is not None
        return found

    def pick(self, element: Locator) -> Inspected:
        """The user points at an element and clicks it."""
        page = self.session.page
        page.wait_for_timeout(300)
        x, y = self.center(element)
        page.mouse.move(x, y)
        page.mouse.click(x, y)
        began = time.monotonic()
        while time.monotonic() - began < 10:
            found = self.inspector.picked()
            if found is not None:
                return found
            page.wait_for_timeout(50)
        raise AssertionError("the pick did not come in")

    def finds(self, found: Inspected, element: Locator) -> None:
        """Every candidate follows the schema and finds the element; a unique one finds
        nothing else."""
        assert found.candidates
        scores = [candidate.score for candidate in found.candidates]
        assert scores == sorted(scores, reverse=True)
        handle = element.element_handle()
        for candidate in found.candidates:
            LOCATOR.validate(candidate.locator)
            matches = resolve(self.session.page, candidate.locator)
            assert matches.count() == candidate.count
            assert matches.evaluate_all("(found, target) => found.includes(target)", handle)
            assert 0 < candidate.score <= 1


@pytest.fixture
def desk(site: str) -> Iterator[Callable[..., Desk]]:
    sessions: list[WebSession] = []

    def make(*, scale: float = 1.0) -> Desk:
        session = WebSession(BrowserSettings(device_scale_factor=scale))
        sessions.append(session)
        session.page.goto(site + "/page")
        return Desk(session)

    yield make
    for session in sessions:
        session.close()


def strategies(found: Inspected) -> list[str]:
    return [candidate.locator["strategy"] for candidate in found.candidates]


def test_the_pick_of_the_library_is_where_alyvix_uses_it() -> None:
    # Internal parts of the browser library: an upgrade that moves them must fail here.
    assert inspect.iscoroutinefunction(LibraryPage.pick_locator)
    assert list(inspect.signature(LibraryPage.pick_locator).parameters) == ["self"]
    # The picked element comes back as a locator of the library with its selector.
    assert "selector" in inspect.signature(LibraryLocator.__init__).parameters


def test_a_candidate_says_how_well_it_holds_and_why() -> None:
    named = proposals({**BARE, "tag": "button"}, "button", "Save")
    assert named[0] == (
        {"strategy": "role", "role": "button", "name": "Save", "exact": True},
        0.95,
        "Role and accessible name: what the user sees and what assistive tools read.",
    )
    # A role that says nothing gives no candidate; a role without a name is a weak one.
    assert [locator["strategy"] for locator, _, _ in proposals(BARE, "generic", None)] == [
        "css",
        "xpath",
    ]
    alone = proposals(BARE, "list", None)[0]
    assert (alone[0], alone[1]) == ({"strategy": "role", "role": "list"}, 0.45)

    def css(said: dict[str, Any]) -> list[tuple[str, float, str]]:
        found = proposals({**BARE, **said}, None, None)
        return [(loc["value"], score, why) for loc, score, why in found if loc["strategy"] == "css"]

    # An id that a program made is worth less than one that a person wrote.
    assert css({"id": "save"})[0][:2] == ('div[id="save"]', 0.65)
    generated = css({"id": "pw-9f8e7d6c5b4a"})[0]
    assert generated[:2] == ('div[id="pw-9f8e7d6c5b4a"]', 0.3)
    assert "generated" in generated[2]
    # A long path and a place among siblings both cost.
    short = css({"css": "body > div"})[-1][1]
    deep = css({"css": "body > main > section > div > ul > li:nth-of-type(3)"})[-1][1]
    assert short == 0.35
    assert deep == pytest.approx(0.35 - 0.03 * 3 - 0.05)
    # A text that is too long is not a way to find an element.
    assert "text" not in [
        loc["strategy"] for loc, _, _ in proposals({**BARE, "text": "x" * 81}, None, None)
    ]


def test_an_element_at_a_point_gets_every_locator_that_finds_it(
    desk: Callable[..., Desk],
) -> None:
    made = desk(scale=2.0)
    page = made.session.page
    button = page.locator("#save")
    found = made.at(button)
    made.finds(found, button)
    best = found.candidates[0]
    assert (best.locator, best.count, best.unique, best.score) == (
        {"strategy": "test_id", "value": "save-button"},
        1,
        True,
        0.9,
    )
    # Two buttons are called Save: the role with the name is worth half of what it would be.
    by_role = next(c for c in found.candidates if c.locator["strategy"] == "role")
    assert (by_role.count, by_role.unique, by_role.score) == (2, False, 0.47)
    assert by_role.reason.endswith("It matches 2 elements now.")
    assert strategies(found)[-1] == "xpath"
    # The rectangle is in the pixels of a picture of the page.
    box = button.bounding_box()
    assert box is not None
    assert found.rect == tuple(round(box[side] * 2) for side in ("x", "y", "width", "height"))
    assert found.properties == {
        "tag": "button",
        "classes": [],
        "role": "button",
        "name": "Save",
        "id": "save",
        "test_id": "save-button",
        "text": "Save",
        "attributes": {"type": "button"},
    }
    # The mark that finds the element at the point does not stay in the page.
    assert page.locator("[data-alyvix-inspected]").count() == 0
    assert made.inspector.at(5000, 5000) is None


def test_a_field_is_found_by_its_label_and_its_text_is_never_read(
    desk: Callable[..., Desk],
) -> None:
    made = desk()
    page = made.session.page
    user = page.locator("#user")
    found = made.at(user)
    made.finds(found, user)
    assert [(c.locator, c.score) for c in found.candidates[:3]] == [
        ({"strategy": "role", "role": "textbox", "name": "User name", "exact": True}, 0.95),
        ({"strategy": "label", "name": "User name", "exact": True}, 0.9),
        ({"strategy": "placeholder", "name": "Your name", "exact": True}, 0.8),
    ]
    assert found.properties["label"] == "User name"
    assert found.properties["attributes"] == {"name": "user"}

    password = page.locator("input[type=password]")
    hidden = made.at(password)
    made.finds(hidden, password)
    assert "kept-out-123" not in json.dumps(
        [hidden.properties, [c.locator for c in hidden.candidates]]
    )
    by_id = next(c for c in hidden.candidates if "[id=" in c.locator.get("value", ""))
    assert by_id.score == 0.3


def test_an_element_inside_a_frame_is_found_through_the_frame(desk: Callable[..., Desk]) -> None:
    made = desk()
    inner = made.session.page.frame_locator("iframe").get_by_role("button")
    found = made.at(inner)
    made.finds(found, inner)
    assert found.candidates[0].locator == {
        "strategy": "frame",
        "value": 'iframe[title="inner"]',
        "locator": {"strategy": "role", "role": "button", "name": "Inside", "exact": True},
    }
    assert found.properties["frames"] == ['iframe[title="inner"]']
    assert found.rect is not None


def test_the_user_picks_elements_in_the_page_until_the_inspector_stops(
    desk: Callable[..., Desk],
) -> None:
    made = desk()
    page = made.session.page
    inspector = made.inspector
    assert inspector.picked() is None
    inspector.start()
    assert inspector.picking
    box = page.get_by_label("I agree")
    first = made.pick(box)
    assert first.candidates[0].locator == {
        "strategy": "role",
        "role": "checkbox",
        "name": "I agree",
        "exact": True,
    }
    # The click picked the element: the page did not get it. And the next pick is on.
    assert not box.is_checked()
    second = made.pick(page.get_by_role("heading"))
    assert second.properties["attributes"]["level"] == "1"
    inspector.stop()
    assert not inspector.picking
    page.wait_for_timeout(300)
    x, y = made.center(box)
    page.mouse.click(x, y)
    assert box.is_checked()
    assert inspector.picked() is None


def test_a_locator_is_tried_on_the_page_and_its_matches_are_shown(
    desk: Callable[..., Desk],
) -> None:
    made = desk(scale=2.0)
    page = made.session.page
    count, rects = made.inspector.test({"strategy": "role", "role": "button", "name": "Save"})
    assert count == 2
    first = page.get_by_role("button", name="Save").first.bounding_box()
    assert first is not None
    assert rects[0] == tuple(round(first[side] * 2) for side in ("x", "y", "width", "height"))
    assert len(rects) == 2
    page.wait_for_timeout(200)
    assert page.locator("x-pw-glass").count() == 1
    assert made.inspector.test({"strategy": "text", "name": "Nothing like this"}) == (0, [])
    with pytest.raises(WebFailure) as refused:
        made.inspector.test({"strategy": "css", "value": "button[["})
    assert refused.value.code == "locator_invalid"


def test_the_outline_lists_the_page_and_a_row_leads_to_its_element(
    desk: Callable[..., Desk],
) -> None:
    made = desk()
    page = made.session.page
    rows, truncated = made.inspector.outline()
    assert not truncated
    heading = next(row for row in rows if row["role"] == "heading")
    assert (heading["name"], heading["attributes"]) == ("Welcome", {"level": "1"})
    box = page.get_by_role("heading").bounding_box()
    assert box is not None
    assert heading["rect"] == {side: round(box[side]) for side in ("x", "y", "width", "height")}
    field = next(row for row in rows if row.get("name") == "User name" and row["role"] == "textbox")
    assert field["attributes"] == {"placeholder": "Your name"}
    # What is inside a frame has a row, but no place in the picture of the page.
    inside = next(row for row in rows if row.get("name") == "Inside")
    assert "rect" not in inside

    picture = next(row for row in rows if row["role"] == "img")
    found = made.inspector.by_ref(picture["ref"])
    assert found is not None
    made.finds(found, page.get_by_role("img"))
    assert {"strategy": "alt", "name": "Company logo", "exact": True} in [
        candidate.locator for candidate in found.candidates
    ]
    assert made.inspector.by_ref("e99999") is None
    assert made.inspector.by_ref("not a ref") is None


def test_the_rows_of_a_snapshot_keep_names_with_quotes_and_stop_at_the_limit() -> None:
    snapshot = "\n".join(
        [
            "- generic [active] [ref=e1] [box=0,0,100,50]:",
            '  - link "Say \\"hi\\"" [ref=e2] [cursor=pointer] [box=1.5,2,30,10]:',
            '    - /url: "#x"',
            "  - text: Plain",
            "  - paragraph [ref=e3] [box=0,20,100,10]: Some words",
            "  - iframe [ref=e4] [box=0,30,100,20]:",
            '    - button "Inside" [ref=f1e2] [box=8,8,52,21]',
            '  - checkbox "Agree" [checked] [ref=e5] [box=0,40,10,10]',
        ]
    )
    rows, truncated = rows_of(snapshot, 2.0)
    assert not truncated
    assert rows == [
        {
            "depth": 0,
            "role": "generic",
            "ref": "e1",
            "rect": {"x": 0, "y": 0, "width": 200, "height": 100},
            "attributes": {"active": True},
        },
        {
            "depth": 1,
            "role": "link",
            "name": 'Say "hi"',
            "ref": "e2",
            "rect": {"x": 3, "y": 4, "width": 60, "height": 20},
            "attributes": {"url": "#x"},
        },
        {"depth": 1, "role": "text", "text": "Plain"},
        {
            "depth": 1,
            "role": "paragraph",
            "text": "Some words",
            "ref": "e3",
            "rect": {"x": 0, "y": 40, "width": 200, "height": 20},
        },
        {
            "depth": 1,
            "role": "iframe",
            "ref": "e4",
            "rect": {"x": 0, "y": 60, "width": 200, "height": 40},
        },
        {"depth": 2, "role": "button", "name": "Inside", "ref": "f1e2"},
        {
            "depth": 1,
            "role": "checkbox",
            "name": "Agree",
            "ref": "e5",
            "rect": {"x": 0, "y": 80, "width": 20, "height": 20},
            "attributes": {"checked": True},
        },
    ]
    many = "\n".join(f"- button [ref=e{number}]" for number in range(5001))
    kept, cut = rows_of(many, 1.0)
    assert (len(kept), cut) == (5000, True)
