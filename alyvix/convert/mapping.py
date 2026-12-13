# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The mapping table: which node does what a call of the browser library does.

The names are the ones of the Python interface of the library; `camel` gives the name of the
same call in its JavaScript interface. A call that is not in a table has no node: a converter
keeps it as code.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final


@dataclass(frozen=True)
class Call:
    """How one call of the library becomes one node."""

    node: str
    # The parameters of the call that can be given by position, in their order.
    positional: tuple[str, ...] = ()
    # Parameter of the call -> input of the node. `timeout` is not here: it is the time
    # budget of the node, whatever the call.
    inputs: Mapping[str, str] = field(default_factory=dict)
    # Inputs that the node always gets.
    fixed: Mapping[str, object] = field(default_factory=dict)
    # Inputs that are lists where the library also takes one text.
    lists: frozenset[str] = frozenset()
    # The output of the node that holds what the call returns, and its type.
    output: str | None = None
    result: str | None = None


def camel(name: str) -> str:
    """The name of a call in the JavaScript interface of the library (`get_by_role` is
    `getByRole`, `and_` is `and`)."""
    head, *rest = name.rstrip("_").split("_")
    return head + "".join(part.capitalize() for part in rest)


def _click(node: str) -> Call:
    return Call(node, inputs={"button": "button", "modifiers": "modifiers", "position": "position"})


def _state(state: str) -> Call:
    return Call("web.get_state", fixed={"state": state}, output="value", result="boolean")


# Calls on an element (`Locator`). The element is the input `locator` of the node.
LOCATOR_CALLS: Final[Mapping[str, Call]] = {
    "click": _click("web.click"),
    "dblclick": _click("web.dblclick"),
    "hover": Call("web.hover", inputs={"modifiers": "modifiers", "position": "position"}),
    "tap": Call("web.tap", inputs={"modifiers": "modifiers", "position": "position"}),
    "fill": Call("web.fill", ("value",), {"value": "value"}),
    "type": Call("web.type", ("text",), {"text": "value", "delay": "delay_ms"}),
    "press_sequentially": Call("web.type", ("text",), {"text": "value", "delay": "delay_ms"}),
    "press": Call("web.press", ("key",), {"key": "key"}),
    "check": Call("web.check"),
    "uncheck": Call("web.uncheck"),
    "set_checked": Call("web.set_checked", ("checked",), {"checked": "checked"}),
    "select_option": Call(
        "web.select", ("value",), {"value": "values"}, lists=frozenset({"values"})
    ),
    "set_input_files": Call("web.upload_file", ("files",), {"files": "file"}),
    "clear": Call("web.clear"),
    "focus": Call("web.focus"),
    "blur": Call("web.blur"),
    "select_text": Call("web.select_text"),
    "dispatch_event": Call(
        "web.dispatch_event", ("type", "event_init"), {"type": "event", "event_init": "event_init"}
    ),
    "drag_to": Call("web.drag_and_drop", ("target",), {"target": "target"}),
    "scroll_into_view_if_needed": Call("web.scroll"),
    "wait_for": Call("web.wait_for", inputs={"state": "state"}),
    "inner_text": Call("web.get_text", output="text", result="string"),
    "text_content": Call("web.get_text", output="text", result="string"),
    "all_inner_texts": Call("web.get_texts", output="texts", result="list<string>"),
    "all_text_contents": Call("web.get_texts", output="texts", result="list<string>"),
    "input_value": Call("web.get_value", output="value", result="string"),
    "inner_html": Call("web.get_html", output="html", result="string"),
    "get_attribute": Call(
        "web.get_attribute", ("name",), {"name": "name"}, output="value", result="string"
    ),
    "count": Call("web.count", output="count", result="integer"),
    "is_visible": _state("visible"),
    "is_hidden": _state("hidden"),
    "is_enabled": _state("enabled"),
    "is_disabled": _state("disabled"),
    "is_editable": _state("editable"),
    "is_checked": _state("checked"),
}

_WAIT_UNTIL: Final = {"wait_until": "wait_until"}

# Calls on a page (`Page`) that need no element.
PAGE_CALLS: Final[Mapping[str, Call]] = {
    "goto": Call("web.goto", ("url",), {"url": "url"} | _WAIT_UNTIL),
    "reload": Call("web.reload", inputs=_WAIT_UNTIL),
    "go_back": Call("web.back", inputs=_WAIT_UNTIL),
    "go_forward": Call("web.forward", inputs=_WAIT_UNTIL),
    "wait_for_url": Call("web.expect_url", ("url",), {"url": "url"}),
    "wait_for_load_state": Call("web.wait_for_load", ("state",), {"state": "state"}),
    "wait_for_timeout": Call("flow.delay", ("timeout",), {"timeout": "duration"}),
    "wait_for_function": Call(
        "web.wait_for_function",
        ("expression",),
        {"expression": "expression", "arg": "argument", "polling": "polling_ms"},
    ),
    "evaluate": Call(
        "web.evaluate",
        ("expression", "arg"),
        {"expression": "expression", "arg": "argument"},
        output="result",
        result="any",
    ),
    "title": Call("web.get_page", output="title", result="string"),
    "content": Call("web.get_html", output="html", result="string"),
    "set_content": Call("web.set_content", ("html",), {"html": "html"} | _WAIT_UNTIL),
    "add_style_tag": Call("web.add_style", inputs={"content": "css"}),
    "add_script_tag": Call("web.add_script", inputs={"content": "script"}),
    "add_init_script": Call(
        "web.add_script", ("script",), {"script": "script"}, {"every_document": True}
    ),
    "close": Call("web.close_page"),
}

# Calls on the keyboard of a page (`page.keyboard`).
KEYBOARD_CALLS: Final[Mapping[str, Call]] = {
    "press": Call("web.press", ("key",), {"key": "key"}),
    "type": Call("web.insert_text", ("text",), {"text": "value"}),
    "insert_text": Call("web.insert_text", ("text",), {"text": "value"}),
    "down": Call("web.key", ("key",), {"key": "key"}, {"action": "down"}),
    "up": Call("web.key", ("key",), {"key": "key"}, {"action": "up"}),
}


def _assert_state(state: str) -> Call:
    return Call("web.assert_state", fixed={"state": state})


def _assert_property(name: str, *, named: bool = False) -> Call:
    positional = ("name", "value") if named else ("value",)
    inputs = {"value": "expected"} | ({"name": "name"} if named else {})
    return Call("web.assert_property", positional, inputs, {"property": name})


# Assertions on an element (`expect(locator)`), without their `to_` and `not_to_`. An
# assertion that is denied sets the input `negate` of its node, or the input in `DENIED`.
ELEMENT_ASSERTIONS: Final[Mapping[str, Call]] = {
    "be_visible": Call("web.assert_visible", inputs={"visible": "visible"}),
    "be_hidden": Call("web.assert_visible", fixed={"visible": False}),
    "be_checked": Call("web.assert_checked", inputs={"checked": "checked"}),
    "have_text": Call(
        "web.assert_text",
        ("expected",),
        {"expected": "expected", "ignore_case": "ignore_case"},
        {"match": "equals"},
    ),
    "contain_text": Call(
        "web.assert_text", ("expected",), {"expected": "expected", "ignore_case": "ignore_case"}
    ),
    "have_value": Call("web.assert_value", ("value",), {"value": "expected"}),
    "have_values": Call("web.assert_values", ("values",), {"values": "expected"}),
    "have_count": Call("web.assert_count", ("count",), {"count": "expected"}),
    "be_enabled": _assert_state("enabled"),
    "be_disabled": _assert_state("disabled"),
    "be_editable": _assert_state("editable"),
    "be_focused": _assert_state("focused"),
    "be_empty": _assert_state("empty"),
    "be_attached": _assert_state("attached"),
    "be_in_viewport": _assert_state("in_viewport"),
    "have_attribute": _assert_property("attribute", named=True),
    "have_css": _assert_property("css", named=True),
    "have_class": _assert_property("class"),
    "contain_class": _assert_property("contains_class"),
    "have_id": _assert_property("id"),
    "have_role": _assert_property("role"),
    "have_accessible_name": _assert_property("accessible_name"),
    "have_accessible_description": _assert_property("accessible_description"),
    "have_accessible_error_message": _assert_property("accessible_error_message"),
    "have_js_property": Call(
        "web.assert_js_property", ("name", "value"), {"name": "name", "value": "expected"}
    ),
    "match_aria_snapshot": Call("web.assert_snapshot", ("expected",), {"expected": "expected"}),
}

# Assertions on a page (`expect(page)`).
PAGE_ASSERTIONS: Final[Mapping[str, Call]] = {
    "have_title": Call("web.assert_page", ("title_or_reg_exp",), {"title_or_reg_exp": "expected"}),
    "have_url": Call(
        "web.assert_page",
        ("url_or_reg_exp",),
        {"url_or_reg_exp": "expected"},
        {"property": "url"},
    ),
}

# The assertion nodes that have a yes-or-no input in place of `negate`.
DENIED: Final[Mapping[str, str]] = {
    "web.assert_visible": "visible",
    "web.assert_checked": "checked",
}

# The node that compares a text can take a regular expression: the value of its input `match`.
PATTERN_MATCH: Final = "pattern"
