# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The rules that make nodes of the actions of a user: every event follows the protocol, and
every node follows the descriptor of its type."""

import struct
import zlib
from pathlib import Path
from typing import Any

from specs import node_descriptors, validator_for

from alyvix.session.record import RecordedNodes
from alyvix.web.user_actions import Shot, UserAction

EVENT = validator_for("session-protocol.schema.json#/$defs/event:record.action")
CONTEXT = {
    "viewport": {"width": 4, "height": 2},
    "device_scale_factor": 1.0,
    "browser_engine": "chromium",
    "color_scheme": "light",
    "locale": "en-US",
    "operating_system": "windows",
    "font_rendering": "directwrite",
}
USER = {"strategy": "label", "name": "User"}
SECRET_FIELD = {"strategy": "label", "name": "Password"}
SAVE = {"strategy": "role", "role": "button", "name": "Save"}
CLICK = {"button": "left", "click_count": 1, "modifiers": []}

type Event = dict[str, Any]


def png(width: int, height: int) -> bytes:
    """A black picture."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    rows = (b"\x00" + b"\x00\x00\x00" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def record(tmp_path: Path, *actions: UserAction) -> list[Event]:
    """The `record.action` events of some actions; each is checked against the protocol and
    against the descriptor of its node type."""
    events: list[Event] = []
    nodes = RecordedNodes(lambda method, params: events.append({method: params}))
    nodes.begin(tmp_path, CONTEXT)
    for action in actions:
        nodes.take(action)
    told = [event["record.action"] for event in events]
    descriptors = node_descriptors()
    for event in told:
        EVENT.validate(event)
        node = event["node"]
        pins = {pin["id"]: pin for pin in descriptors[node["type"]]["data_inputs"]}
        assert set(node["inputs"]) <= set(pins)
        # No input that the node type needs is missing.
        needed = {
            name for name, pin in pins.items() if "default" not in pin and not pin.get("optional")
        }
        assert needed <= set(node["inputs"]), node
    return told


def graph(events: list[Event]) -> list[tuple[str, dict[str, Any]]]:
    """The nodes as a host keeps them: the type and the literal inputs, in their order."""
    nodes: dict[str, dict[str, Any]] = {}
    for event in events:
        node = event["node"]
        if "replaces" in event:
            assert event["replaces"] in nodes
            del_at = list(nodes).index(event["replaces"])
            items = list(nodes.items())
            items[del_at] = (node["id"], node)
            nodes = dict(items)
        else:
            assert node["id"] not in nodes
            nodes[node["id"]] = node
    return [
        (
            node["type"],
            {name: source.get("value", source) for name, source in node["inputs"].items()},
        )
        for node in nodes.values()
    ]


def test_each_action_is_a_node_of_its_type(tmp_path: Path) -> None:
    events = record(
        tmp_path,
        UserAction("goto", values={"url": "https://example.test/"}),
        UserAction("reached", values={"url": "https://example.test/login"}),
        UserAction("click", SAVE, CLICK),
        UserAction("click", SAVE, {"button": "right", "click_count": 1, "modifiers": ["Shift"]}),
        UserAction("click", SAVE, {**CLICK, "click_count": 2, "position": {"x": 3, "y": 4}}),
        UserAction("press", USER, {"key": "Control+A"}),
        UserAction("check", SAVE),
        UserAction("uncheck", SAVE),
        UserAction("select", USER, {"options": ["green"]}),
        UserAction("hover", SAVE),
        UserAction("hover", SAVE, {"position": {"x": 3, "y": 4}}),
        UserAction("upload_file", USER, {"file": "invoice.pdf"}),
        UserAction("assert_visible", SAVE),
        UserAction("assert_text", SAVE, {"text": "Save", "substring": True}),
        UserAction("assert_text", SAVE, {"text": "Save", "substring": False}),
        UserAction("assert_value", USER, {"text": "guest"}),
        UserAction("assert_checked", SAVE, {"checked": False}),
        UserAction("assert_snapshot", SAVE, {"text": "- button"}),
        UserAction("new_page"),
        UserAction("new_page", values={"url": "https://example.test/help"}),
        UserAction("close_page"),
    )
    assert graph(events) == [
        ("web.goto", {"url": "https://example.test/"}),
        ("web.expect_url", {"url": "https://example.test/login"}),
        ("web.click", {"locator": SAVE}),
        ("web.click", {"locator": SAVE, "button": "right", "modifiers": ["Shift"]}),
        ("web.dblclick", {"locator": SAVE, "position": {"x": 3, "y": 4}}),
        ("web.press", {"locator": USER, "key": "Control+A"}),
        ("web.check", {"locator": SAVE}),
        ("web.uncheck", {"locator": SAVE}),
        ("web.select", {"locator": USER, "values": ["green"]}),
        ("web.hover", {"locator": SAVE}),
        ("web.hover", {"locator": SAVE, "position": {"x": 3, "y": 4}}),
        ("web.upload_file", {"locator": USER, "file": "invoice.pdf"}),
        ("web.assert_visible", {"locator": SAVE}),
        ("web.assert_text", {"locator": SAVE, "expected": "Save"}),
        ("web.assert_text", {"locator": SAVE, "expected": "Save", "match": "equals"}),
        ("web.assert_value", {"locator": USER, "expected": "guest"}),
        ("web.assert_checked", {"locator": SAVE, "checked": False}),
        ("web.assert_snapshot", {"locator": SAVE, "expected": "- button"}),
        ("web.new_page", {}),
        ("web.new_page", {"url": "https://example.test/help"}),
        ("web.close_page", {}),
    ]
    # The ids are unique, and they are identifiers of a test case.
    ids = [event["node"]["id"] for event in events]
    assert len(set(ids)) == len(ids)


def test_more_text_in_a_field_is_one_node_also_across_a_change_of_address(
    tmp_path: Path,
) -> None:
    events = record(
        tmp_path,
        UserAction("fill", USER, {"text": "g"}),
        UserAction("fill", USER, {"text": "gu"}, updates=True),
        # A search field that changes the address while the user types.
        UserAction("reached", values={"url": "https://example.test/?q=gu"}),
        UserAction("fill", USER, {"text": "gue"}, updates=True),
        UserAction("click", SAVE, CLICK),
        # Not more text of the node before the click: a new node.
        UserAction("fill", USER, {"text": "x"}),
    )
    assert [event.get("replaces") for event in events] == [None, "rec_1", None, "rec_1", None, None]
    assert graph(events) == [
        ("web.fill", {"locator": USER, "value": "gue"}),
        ("web.expect_url", {"url": "https://example.test/?q=gu"}),
        ("web.click", {"locator": SAVE}),
        ("web.fill", {"locator": USER, "value": "x"}),
    ]


def test_arrivals_without_an_action_between_them_are_one_node(tmp_path: Path) -> None:
    events = record(
        tmp_path,
        UserAction("goto", values={"url": "https://example.test/"}),
        UserAction("reached", values={"url": "https://example.test/"}),
        # The same address again, with a hash and a final slash: nothing new.
        UserAction("reached", values={"url": "https://example.test/#top"}),
        # A redirect: the node gets the last address.
        UserAction("reached", values={"url": "https://example.test/login"}),
        UserAction("click", SAVE, CLICK),
        UserAction("reached", values={"url": "https://example.test/home"}),
    )
    assert graph(events) == [
        ("web.goto", {"url": "https://example.test/"}),
        ("web.expect_url", {"url": "https://example.test/login"}),
        ("web.click", {"locator": SAVE}),
        ("web.expect_url", {"url": "https://example.test/home"}),
    ]


def test_a_hidden_text_becomes_a_secret_parameter(tmp_path: Path) -> None:
    other = {"strategy": "label", "name": "PIN"}
    events = record(
        tmp_path,
        UserAction("fill", SECRET_FIELD, hidden=True),
        UserAction("fill", SECRET_FIELD, hidden=True, updates=True),
        UserAction("fill", other, hidden=True),
        UserAction("click", SAVE, CLICK),
        UserAction("fill", SECRET_FIELD, hidden=True),
    )
    assert [event.get("parameter") for event in events] == [
        {"name": "password", "type": "secret"},
        {"name": "password", "type": "secret"},
        {"name": "password_2", "type": "secret"},
        None,
        # The same field again reads the same parameter.
        {"name": "password", "type": "secret"},
    ]
    assert graph(events) == [
        ("web.fill", {"locator": SECRET_FIELD, "value": {"param": "password"}}),
        ("web.fill", {"locator": other, "value": {"param": "password_2"}}),
        ("web.click", {"locator": SAVE}),
        ("web.fill", {"locator": SECRET_FIELD, "value": {"param": "password"}}),
    ]


def test_the_picture_of_an_action_is_a_file_of_the_recording(tmp_path: Path) -> None:
    picture = png(4, 2)
    events = record(
        tmp_path,
        UserAction("click", SAVE, CLICK, shot=Shot(picture, (1, 0, 2, 1))),
        UserAction("fill", USER, {"text": "a"}, shot=Shot(picture, (0, 1, 3, 1))),
        UserAction("fill", USER, {"text": "ab"}, updates=True, shot=Shot(png(1, 1), None)),
        UserAction("reached", values={"url": "https://example.test/"}, shot=Shot(picture)),
        UserAction("click", SAVE, CLICK),
        UserAction("click", SAVE, CLICK, shot=Shot(b"not a picture")),
    )
    pictures: list[Any] = [event.get("screenshot") for event in events]
    click, fill, more, reached, bare, broken = pictures
    assert click == {
        "path": str(tmp_path / "rec_1.png"),
        "width": 4,
        "height": 2,
        "context": CONTEXT,
        "control_rect": {"x": 1, "y": 0, "width": 2, "height": 1},
    }
    assert Path(click["path"]).read_bytes() == picture
    # More text keeps the picture of the field before the first key.
    assert fill == more and fill["control_rect"] == {"x": 0, "y": 1, "width": 3, "height": 1}
    assert Path(fill["path"]).read_bytes() == picture
    assert "control_rect" not in reached
    assert bare is None and broken is None
