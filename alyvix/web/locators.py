# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""From the locator of a test case (`common.schema.json#/$defs/locator`) to a locator of the
browser library. The rules are the ones of Alyvix 4, with one field name per meaning: `name`
for the role and text strategies, `value` for `css`, `xpath`, `frame` and `test_id`.

`candidates` are for the editor: a run uses the locator itself.
"""

import json
import re
from collections.abc import Mapping
from typing import Any, Final, cast

from playwright.sync_api import FrameLocator, Locator, Page

from alyvix.web.errors import WebFailure

type Scope = Page | FrameLocator | Locator
type Text = str | re.Pattern[str]

_ROLE_OPTIONS: Final = (
    "checked",
    "disabled",
    "selected",
    "expanded",
    "pressed",
    "include_hidden",
    "level",
)
_FLAGS: Final = {"i": re.IGNORECASE, "m": re.MULTILINE, "s": re.DOTALL}


def resolve(
    scope: Scope, locator: Mapping[str, Any], root: Page | FrameLocator | None = None
) -> Locator:
    """The elements that a locator finds in a page, a frame or another element.

    `locator` follows the schema. `root` is the page or the frame that `scope` is in: the
    locators of `has`, `has_not`, `and` and `or` are searched there. Nothing is searched yet:
    the browser looks for the elements when an action uses the result.
    """
    if root is None:
        root = cast(Page | FrameLocator, scope)
    strategy = locator["strategy"]
    target = _base(scope, strategy, locator)
    filters: dict[str, Any] = {}
    for key in ("has_text", "has_not_text"):
        if key in locator:
            filters[key] = _text(locator[key])
    if "visible" in locator:
        filters["visible"] = locator["visible"]
    for key in ("has", "has_not"):
        if key in locator:
            filters[key] = resolve(root, locator[key])
    if filters:
        target = target.filter(**filters)
    if "and" in locator:
        target = target.and_(resolve(root, locator["and"]))
    if "or" in locator:
        target = target.or_(resolve(root, locator["or"]))
    if "nth" in locator:
        target = target.nth(locator["nth"])
    child = locator.get("locator")
    if child is None:
        return target
    if strategy == "frame" or locator.get("frame") is True:
        frame = target.content_frame
        return resolve(frame, child, frame)
    return resolve(target, child, root)


def describe(locator: Mapping[str, Any]) -> str:
    """The locator as a short text for the report: its JSON without the candidates."""
    shown = {key: value for key, value in locator.items() if key != "candidates"}
    return json.dumps(shown, separators=(",", ":"), ensure_ascii=False)


def _base(scope: Scope, strategy: str, locator: Mapping[str, Any]) -> Locator:
    exact: dict[str, bool] = {}
    if "exact" in locator:
        exact["exact"] = locator["exact"]
    match strategy:
        case "role":
            options: dict[str, Any] = {key: locator[key] for key in _ROLE_OPTIONS if key in locator}
            for key in ("name", "description"):
                if key in locator:
                    options[key] = _text(locator[key])
            # The library refuses `exact` next to a regular expression, as Alyvix 4 knew.
            if exact and not any(
                isinstance(options.get(key), re.Pattern) for key in ("name", "description")
            ):
                options.update(exact)
            # The schema allows every role name; the library checks it.
            return scope.get_by_role(cast(Any, locator["role"]), **options)
        case "text" | "label" | "placeholder" | "alt" | "title":
            text = _text(locator["name"])
            if isinstance(text, re.Pattern):
                exact = {}
            finder = {
                "text": scope.get_by_text,
                "label": scope.get_by_label,
                "placeholder": scope.get_by_placeholder,
                "alt": scope.get_by_alt_text,
                "title": scope.get_by_title,
            }[strategy]
            return finder(text, **exact)
        case "test_id":
            return scope.get_by_test_id(locator["value"])
        case "xpath":
            selector = str(locator["value"])
            return scope.locator(selector if selector.startswith("xpath=") else "xpath=" + selector)
        case _:
            # css, and the element of a frame.
            return scope.locator(locator["value"])


def _text(value: str | Mapping[str, str]) -> Text:
    """A text of the schema (`textMatch`): a plain text, or a regular expression."""
    if isinstance(value, str):
        return value
    flags = 0
    for letter in value.get("flags", ""):
        flags |= _FLAGS[letter]
    try:
        return re.compile(value["pattern"], flags)
    except re.error:
        raise WebFailure(
            "locator_invalid", "A pattern of the locator is not a valid regular expression."
        ) from None
