# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""From the locator of a test case to the elements of a page: every strategy and filter of
`common.schema.json#/$defs/locator`, on one page of the server of `conftest.py`."""

from collections.abc import Iterator
from typing import Any

import pytest
from specs import validator_for

from alyvix.flow import TypeMismatch, convert
from alyvix.web import BrowserSettings, WebFailure, WebSession, locators

_LOCATOR = validator_for("common.schema.json#/$defs/locator")

PAGES = {
    "/": """<title>Locators</title>
        <button>Rifiuta</button>
        <button>Nome*</button><button>Nome* esteso</button>
        <button aria-describedby="help">Send</button><span id="help">Sends the form</span>
        <button disabled>Off</button>
        <h2>Fruits</h2>
        <label>Email <input id="email" value="ada@example.com"></label>
        <input placeholder="Search here" value="query">
        <img alt="Company logo" src="data:,">
        <span title="Help text">?</span>
        <div data-testid="card">Card</div>
        <ul>
            <li class="item">Apple <b>red</b></li>
            <li class="item">Banana <b>yellow</b></li>
            <li class="item" hidden>Hidden fruit</li>
            <li class="item">Cherry</li>
        </ul>
        <iframe id="inner" srcdoc="<button>Inside</button><ul><li>One</li><li>Two</li></ul>">
        </iframe>""",
}


@pytest.fixture(scope="module")
def page_session(site: str) -> Iterator[WebSession]:
    """One page for every case: the cases only read it."""
    session = WebSession(BrowserSettings())
    session.page.goto(site + "/")
    session.page.frame_locator("#inner").get_by_text("Inside").wait_for()
    yield session
    session.close()


def texts(session: WebSession, locator: dict[str, Any]) -> list[str]:
    """The texts of the elements the locator finds, or their values for a field."""
    _LOCATOR.validate(locator)
    found = locators.resolve(session.page, locator)
    return [
        element.input_value() if element.evaluate("e => e.tagName") == "INPUT" else text.strip()
        for element, text in zip(found.all(), found.all_inner_texts(), strict=True)
    ]


@pytest.mark.parametrize(
    ("locator", "expected"),
    [
        ({"strategy": "role", "role": "button", "name": "Rifiuta"}, ["Rifiuta"]),
        # Without exact, the name is a part of the accessible name, in any case.
        ({"strategy": "role", "role": "button", "name": "nome*"}, ["Nome*", "Nome* esteso"]),
        # From Alyvix 4: exact is given to the library as it is written.
        ({"strategy": "role", "role": "button", "name": "Nome*", "exact": True}, ["Nome*"]),
        (
            {"strategy": "role", "role": "button", "name": {"pattern": "^nome\\*$", "flags": "i"}},
            ["Nome*"],
        ),
        (
            {
                "strategy": "role",
                "role": "button",
                "description": "Sends the form",
                "exact": True,
            },
            ["Send"],
        ),
        ({"strategy": "role", "role": "button", "disabled": True}, ["Off"]),
        ({"strategy": "role", "role": "heading", "level": 2}, ["Fruits"]),
        ({"strategy": "text", "name": "Card"}, ["Card"]),
        ({"strategy": "label", "name": "Email"}, ["ada@example.com"]),
        # From Alyvix 4: a placeholder is not exact unless the locator says so.
        ({"strategy": "placeholder", "name": "Search"}, ["query"]),
        ({"strategy": "placeholder", "name": "Search", "exact": True}, []),
        ({"strategy": "alt", "name": "Company logo"}, [""]),
        ({"strategy": "title", "name": "Help text"}, ["?"]),
        ({"strategy": "test_id", "value": "card"}, ["Card"]),
        (
            {"strategy": "css", "value": "li.item", "visible": True},
            ["Apple red", "Banana yellow", "Cherry"],
        ),
        ({"strategy": "xpath", "value": "//li[b='red']"}, ["Apple red"]),
        ({"strategy": "xpath", "value": "xpath=//li[b='red']"}, ["Apple red"]),
        # Filters.
        ({"strategy": "css", "value": "li.item", "has_text": "an"}, ["Banana yellow"]),
        (
            {
                "strategy": "css",
                "value": "li.item",
                "visible": True,
                "has_not_text": {"pattern": "R", "flags": "i"},
            },
            ["Banana yellow"],
        ),
        (
            {"strategy": "css", "value": "li", "has": {"strategy": "text", "name": "yellow"}},
            ["Banana yellow"],
        ),
        (
            {
                "strategy": "css",
                "value": "li.item",
                "visible": True,
                "has_not": {"strategy": "css", "value": "b"},
            },
            ["Cherry"],
        ),
        (
            {
                "strategy": "role",
                "role": "button",
                "and": {"strategy": "text", "name": "Rifiuta"},
            },
            ["Rifiuta"],
        ),
        (
            {
                "strategy": "test_id",
                "value": "card",
                "or": {"strategy": "title", "name": "Help text"},
            },
            ["?", "Card"],
        ),
        ({"strategy": "css", "value": "li.item", "nth": 1}, ["Banana yellow"]),
        ({"strategy": "css", "value": "li.item", "visible": True, "nth": -1}, ["Cherry"]),
        # A child locator inside an element, and inside a frame.
        (
            {"strategy": "css", "value": "ul", "locator": {"strategy": "css", "value": "b"}},
            ["red", "yellow"],
        ),
        (
            {
                "strategy": "frame",
                "value": "#inner",
                "locator": {"strategy": "role", "role": "button", "name": "Inside"},
            },
            ["Inside"],
        ),
        (
            {
                "strategy": "css",
                "value": "iframe",
                "frame": True,
                "locator": {
                    "strategy": "css",
                    "value": "li",
                    "has": {"strategy": "text", "name": "Two"},
                },
            },
            ["Two"],
        ),
        # The candidates are for the editor: the run uses the locator itself.
        (
            {
                "strategy": "test_id",
                "value": "card",
                "candidates": [{"locator": {"strategy": "text", "name": "Rifiuta"}, "score": 0.5}],
            },
            ["Card"],
        ),
    ],
)
def test_a_locator_finds_what_its_strategy_and_filters_say(
    page_session: WebSession, locator: dict[str, Any], expected: list[str]
) -> None:
    assert texts(page_session, locator) == expected


def test_a_pattern_that_is_not_a_regular_expression_is_a_failure(page_session: WebSession) -> None:
    with pytest.raises(WebFailure) as raised:
        locators.resolve(page_session.page, {"strategy": "text", "name": {"pattern": "("}})
    assert (raised.value.code, raised.value.message) == (
        "locator_invalid",
        "A pattern of the locator is not a valid regular expression.",
    )


def test_a_locator_is_named_in_the_report_without_its_candidates() -> None:
    assert (
        locators.describe(
            {
                "strategy": "role",
                "role": "button",
                "name": "Café",
                "candidates": [{"locator": {"strategy": "text", "name": "x"}, "score": 1}],
            }
        )
        == '{"strategy":"role","role":"button","name":"Café"}'
    )


@pytest.mark.parametrize(
    "value",
    [
        {"strategy": "role"},
        {"strategy": "css", "selector": "#old-alias"},
        {"strategy": "frame", "value": "#inner"},
        {"strategy": "text", "name": {"pattern": "a", "flags": "g"}},
        "#a-text",
    ],
)
def test_a_value_that_is_not_a_locator_of_the_schema_is_refused(value: object) -> None:
    with pytest.raises(TypeMismatch):
        convert(value, "locator", literal=True)
    with pytest.raises(TypeMismatch):
        convert([value], "list<locator>")


def test_a_locator_of_the_schema_is_a_locator() -> None:
    value = {"strategy": "label", "name": "Password"}
    assert convert(value, "locator", literal=True) == value
