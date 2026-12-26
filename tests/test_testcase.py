# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix.testcase` and the archive of the native module, on the fixtures of `alyvix/spec/`."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from flows import node
from specs import FIXTURES, load_json, node_descriptors

from alyvix import testcase
from alyvix._native import FORMAT_VERSION, Archive, ArchiveError, Picture
from alyvix.testcase import pictures
from alyvix.testcase.migrations import (
    FORMAT_MIGRATIONS,
    NODE_MIGRATIONS,
    FormatMigration,
    Gave,
    JsonObject,
    NodeMigration,
    migrate,
)

ARCHIVES = FIXTURES / "archives"
TESTCASES = ["minimal", "portal_login"]
ID = "019ae5c2-7b3a-7c1e-9f4d-3a5b6c7d8e01"


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    """A ZIP file with these entries in this order, `mimetype` stored and the rest deflated."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            method = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            archive.writestr(name, data, compress_type=method)
    return buffer.getvalue()


def archive_with(manifest_format: int, extra: dict[str, bytes]) -> bytes:
    folder = FIXTURES / "testcases" / "minimal"
    manifest = load_json(folder / "manifest.json") | {"format": manifest_format}
    return zip_bytes(
        {
            "mimetype": (folder / "mimetype").read_bytes(),
            "manifest.json": json.dumps(manifest).encode(),
            "testcase.json": (folder / "testcase.json").read_bytes(),
        }
        | extra
    )


@pytest.mark.parametrize("name", TESTCASES)
def test_a_fixture_is_loaded_and_saved_to_the_same_bytes(name: str, tmp_path: Path) -> None:
    source = ARCHIVES / f"{name}.alyvix"
    loaded = testcase.load(source)
    folder = FIXTURES / "testcases" / name
    assert loaded.logic == load_json(folder / "testcase.json")
    assert loaded.layout == load_json(folder / "layout.json")
    assert str(loaded.manifest.testcase_id) == load_json(folder / "manifest.json")["testcase_id"]
    loaded.archive.verify()

    target = tmp_path / f"{name}.alyvix"
    testcase.save(loaded, target)
    assert target.read_bytes() == source.read_bytes()
    # The file was replaced in one step: no temporary file is left next to it.
    assert list(tmp_path.iterdir()) == [target]


def test_a_saved_file_has_the_permissions_of_any_new_file(tmp_path: Path) -> None:
    target = tmp_path / "saved.alyvix"
    testcase.save(testcase.load(ARCHIVES / "minimal.alyvix"), target)
    other = tmp_path / "other"
    other.touch()
    assert target.stat().st_mode == other.stat().st_mode


def test_a_changed_document_is_written_with_new_hashes(tmp_path: Path) -> None:
    loaded = testcase.load(ARCHIVES / "portal_login.alyvix")
    before = loaded.manifest
    loaded.logic["variables"] = []
    loaded.layout = None
    target = tmp_path / "changed.alyvix"
    testcase.save(loaded, target)

    again = testcase.load(target)
    again.archive.verify()
    assert again.logic["variables"] == []
    assert again.layout is None
    assert again.manifest.testcase_id == before.testcase_id
    assert again.manifest.logic_sha256 != before.logic_sha256


def test_a_changed_entry_gives_a_hash_mismatch() -> None:
    archive = Archive.read((ARCHIVES / "portal_login.alyvix").read_bytes())
    archive.insert("layout.json", b'{"format": 1, "graphs": {}, "functions": {}}')
    with pytest.raises(ArchiveError) as raised:
        archive.verify()
    assert raised.value.kind == "hash_mismatch"
    assert "content_sha256" in str(raised.value)


def test_a_report_is_read_but_not_loaded_as_a_test_case() -> None:
    source = ARCHIVES / "portal_login_timeout.report.alyvix"
    report = Archive.read(source.read_bytes())
    assert report.kind == "report"
    assert "testcase/testcase.json" in report.paths()
    report.verify()
    assert report.to_bytes() == source.read_bytes()
    with pytest.raises(ArchiveError) as raised:
        testcase.load(source)
    assert raised.value.kind == "not_a_testcase"


def test_a_new_test_case_gets_its_own_identifier(tmp_path: Path) -> None:
    logic = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    first, second = testcase.new(logic), testcase.new(logic)
    assert first.manifest.testcase_id.version == 7
    assert first.manifest.testcase_id != second.manifest.testcase_id
    assert first.manifest.format == FORMAT_VERSION

    target = tmp_path / "new.alyvix"
    testcase.save(first, target)
    loaded = testcase.load(target)
    loaded.archive.verify()
    assert loaded.manifest.testcase_id == first.manifest.testcase_id
    assert loaded.logic == logic
    assert loaded.layout is None


def test_a_saved_test_case_says_what_a_machine_needs_to_run_it(tmp_path: Path) -> None:
    web = load_json(FIXTURES / "testcases" / "portal_login" / "testcase.json")
    made = testcase.new(web)
    # A new test case says nothing yet: the list is written when it is saved.
    assert made.manifest.required_capabilities == frozenset()
    target = tmp_path / "web.alyvix"
    testcase.save(made, target)
    assert testcase.load(target).manifest.required_capabilities == {"browser"}

    # The list follows the logic: without its nodes of the browser it is empty again.
    loaded = testcase.load(target)
    loaded.logic.update(load_json(FIXTURES / "testcases" / "minimal" / "testcase.json"))
    testcase.save(loaded, target)
    again = testcase.load(target)
    again.archive.verify()
    assert again.manifest.required_capabilities == frozenset()


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b'{"name": "an Alyvix 3 test case"}', "alyvix3_file"),
        (b"not an archive at all", "not_an_archive"),
        (archive_with(1, {"../outside.txt": b"x"}), "path_not_allowed"),
        # The format is read before the unknown entry, so the message names the version.
        (archive_with(2, {"added_in_format_2.json": b"{}"}), "newer_format"),
    ],
    ids=["alyvix3", "unknown", "path_traversal", "newer_format"],
)
def test_a_refused_file_gives_its_kind(data: bytes, kind: str, tmp_path: Path) -> None:
    path = tmp_path / "refused.alyvix"
    path.write_bytes(data)
    with pytest.raises(ArchiveError) as raised:
        testcase.load(path)
    assert raised.value.kind == kind


@pytest.mark.parametrize(
    "document",
    [
        b"not json",
        b"[]",
        b'{"format": 2}',
        b'{"format": true}',
        b'{"format": 1, "x": NaN}',
        # Read as infinity, which no answer of a session could hold.
        b'{"format": 1, "x": 1e999}',
        b'{"format": 1, "x": ' + b"[" * 100_000 + b"]" * 100_000 + b"}",
        # Not too deep for Python to read on any system: the limit of the format refuses it.
        b'{"format": 1, "x": ' + b"[" * 256 + b"]" * 256 + b"}",
    ],
)
def test_a_document_that_the_loader_cannot_use_is_refused(document: bytes, tmp_path: Path) -> None:
    archive = Archive.read((ARCHIVES / "minimal.alyvix").read_bytes())
    archive.insert("testcase.json", document)
    path = tmp_path / "broken.alyvix"
    path.write_bytes(archive.to_bytes())
    with pytest.raises(ArchiveError) as raised:
        testcase.load(path)
    assert raised.value.kind == "invalid_entry"


def test_the_format_chain_ends_at_the_format_of_the_native_module() -> None:
    assert len(FORMAT_MIGRATIONS) + 1 == FORMAT_VERSION


def test_older_formats_are_brought_to_the_newest_one_step_by_step() -> None:
    steps: list[str] = []

    def one_to_two(logic: JsonObject, layout: JsonObject | None) -> None:
        steps.append(f"1 to 2 at format {logic['format']}")
        logic["renamed"] = logic.pop("old_name")

    def two_to_three(logic: JsonObject, layout: JsonObject | None) -> None:
        steps.append(f"2 to 3 at format {logic['format']}")
        if layout is not None:
            layout["added"] = True

    chain: list[FormatMigration] = [one_to_two, two_to_three]
    logic: JsonObject = {"format": 1, "old_name": "value"}
    layout: JsonObject = {"format": 1}
    migrate(logic, layout, 1, format_migrations=chain)
    assert steps == ["1 to 2 at format 1", "2 to 3 at format 2"]
    assert logic == {"format": 3, "renamed": "value"}
    assert layout == {"format": 3, "added": True}

    steps.clear()
    migrate({"format": 2}, None, 2, format_migrations=chain)
    assert steps == ["2 to 3 at format 2"]

    with pytest.raises(ArchiveError) as raised:
        migrate({"format": 4}, None, 4, format_migrations=chain)
    assert raised.value.kind == "newer_format"
    assert "format 4" in str(raised.value)


def test_nodes_are_brought_to_the_newest_version_of_their_type() -> None:
    def rename_pin(node: JsonObject) -> None:
        inputs = node["inputs"]
        assert isinstance(inputs, dict)
        inputs["locator"] = inputs.pop("target")

    chains: dict[str, list[NodeMigration]] = {"web.click": [rename_pin]}
    old_click: JsonObject = {"id": "n1", "type": "web.click", "inputs": {"target": {"value": 1}}}
    other: JsonObject = {"id": "n2", "type": "web.goto"}
    in_function: JsonObject = {"id": "n3", "type": "web.click", "version": 2, "inputs": {}}
    logic: JsonObject = {
        "format": 1,
        "graphs": {"main": {"nodes": [old_click, other], "edges": []}},
        "functions": {"login": {"nodes": [in_function], "edges": []}},
    }
    migrate(logic, None, 1, node_migrations=chains)
    assert old_click == {
        "id": "n1",
        "type": "web.click",
        "version": 2,
        "inputs": {"locator": {"value": 1}},
    }
    assert other == {"id": "n2", "type": "web.goto"}
    assert in_function == {"id": "n3", "type": "web.click", "version": 2, "inputs": {}}

    in_function["version"] = 3
    with pytest.raises(ArchiveError) as raised:
        migrate(logic, None, 1, node_migrations=chains)
    assert raised.value.kind == "newer_format"


def test_the_edges_follow_the_output_pins_that_a_migration_renames() -> None:
    def rename(node: JsonObject) -> dict[str, str | Gave]:
        return {"old": "new", "gone": Gave("")}

    def edge(start: list[str], end: list[str]) -> JsonObject:
        return {"kind": "data", "from": [*start], "to": [*end]}

    logic: JsonObject = {
        "format": 1,
        "graphs": {
            "main": {
                "nodes": [{"id": "n1", "type": "web.click"}, {"id": "n2", "type": "util.log"}],
                "edges": [
                    edge(["n1", "old"], ["n2", "old"]),
                    edge(["n1", "gone"], ["n2", "message"]),
                    edge(["n1", "kept"], ["n2", "gone"]),
                    # Another node with a pin of the same name.
                    edge(["n2", "old"], ["n1", "old"]),
                ],
            }
        },
        # The same node id in another graph: its edges are not those of the node.
        "functions": {"other": {"nodes": [], "edges": [edge(["n1", "old"], ["x", "in"])]}},
    }
    migrate(logic, None, 1, node_migrations={"web.click": [rename]})
    assert logic["graphs"] == {
        "main": {
            "nodes": [
                {"id": "n1", "type": "web.click", "version": 2},
                # The pin that is gone always gave this value: the input keeps it.
                {"id": "n2", "type": "util.log", "inputs": {"message": {"value": ""}}},
            ],
            "edges": [
                edge(["n1", "new"], ["n2", "old"]),
                edge(["n1", "kept"], ["n2", "gone"]),
                edge(["n2", "old"], ["n1", "old"]),
            ],
        }
    }
    assert logic["functions"] == {
        "other": {"nodes": [], "edges": [edge(["n1", "old"], ["x", "in"])]}
    }


def test_a_vision_object_of_version_1_gets_the_outputs_of_version_2() -> None:
    def text(component: str, mode: str) -> dict[str, Any]:
        return {"id": component, "type": "text", "text": {"mode": mode, "language": "eng"}}

    components = [
        _image("logo", "logo.png", 0, 0),
        _image("icon", "icon.png", 10, 0),
        text("label", "read"),
        text("total", "extract"),
    ]
    old = [
        "main_rect",
        "main_point",
        "sub_rects",
        "sub_points",
        "sub_texts",
        "icon_rect",
        "icon_point",
        # An image has no text: version 1 gave an empty one, version 2 has no such output.
        "icon_text",
        "label_rect",
        "label_text",
        # The mode extract gave the extracted value as the text.
        "total_text",
        "found",
    ]
    main: dict[str, Any] = {
        "nodes": [
            {"id": "look", "type": "vision.object", "config": {"components": components}},
            # A node of version 2 is left as it is.
            {"id": "new", "type": "vision.object", "version": 2},
            {"id": "x", "type": "util.log"},
        ],
        "edges": [
            {"kind": "data", "from": [start, pin], "to": ["x", pin]}
            for start in ("look", "new")
            for pin in old
        ],
    }
    migrate({"format": 1, "graphs": {"main": main}}, None, 1)
    assert [node.get("version") for node in main["nodes"]] == [2, 2, None]
    # The text of an image was always empty: what it fed has that value now.
    assert main["nodes"][2]["inputs"] == {"icon_text": {"value": ""}}
    assert [edge["from"][1] for edge in main["edges"] if edge["from"][0] == "look"] == [
        "main_area",
        "main_point",
        "sub_areas",
        "sub_points",
        "sub_scraped",
        "icon_area",
        "icon_point",
        "label_area",
        "label_scraped",
        "total_extracted",
        "found",
    ]
    assert [edge["from"][1] for edge in main["edges"] if edge["from"][0] == "new"] == old


def test_every_descriptor_version_has_its_migration_chain() -> None:
    for node_type, descriptor in node_descriptors().items():
        assert descriptor["version"] == len(NODE_MIGRATIONS.get(node_type, ())) + 1, node_type


def _image(component: str, template: str, x: int, y: int) -> dict[str, Any]:
    return {
        "id": component,
        "type": "image",
        "rect": {"x": x, "y": y, "width": 8, "height": 6},
        "image": {"template": template, "threshold": 0.9, "colors": True},
    }


def test_the_templates_are_cut_from_the_definition_screenshot_of_their_node() -> None:
    case = testcase.load(ARCHIVES / "portal_login.alyvix")
    whole = pictures.read(case, "s0")
    assert whole is not None
    drawn = node(
        "find",
        "vision.object",
        screenshot_id="s0",
        config={
            "components": [
                _image("c1", "find_c1.png", 10, 20),
                # Not whole on the picture: nothing is cut for it.
                _image("c2", "find_c2.png", whole.width - 4, 0),
                # A name that is not a file name of the templates is never written, and the
                # test case is saved all the same.
                _image("c3", "../find_c3.png", 0, 0),
                _image("c4", "find:c4.png", 0, 0),
            ]
        },
    )
    by_hand = node(
        "other", "vision.object", config={"components": [_image("c1", "hand.png", 0, 0)]}
    )
    lost = node(
        "lost",
        "vision.object",
        screenshot_id="gone",
        config={"components": [_image("c1", "lost.png", 0, 0)]},
    )
    logic: Any = case.logic
    logic["graphs"]["main"]["nodes"] += [drawn, by_hand]
    logic["functions"]["look"] = {"nodes": [lost], "edges": []}
    before = set(case.archive.paths())
    kept = ("find_c2.png", "hand.png", "lost.png")
    for name in (*kept, "nobody.png"):
        case.archive.insert(testcase.TEMPLATE_FOLDER + name, b"kept")

    pictures.cut_templates(case)

    # A template that no component names goes away; nothing else of the archive does.
    assert case.templates == {"find_c1.png", *kept}
    assert set(case.archive.paths()) - before == {
        testcase.TEMPLATE_FOLDER + name for name in case.templates
    }
    # Without a picture to cut from, a template stays as it is.
    assert all(case.archive.get(testcase.TEMPLATE_FOLDER + name) == b"kept" for name in kept)
    cut = Picture.from_png(case.archive.get(testcase.TEMPLATE_FOLDER + "find_c1.png") or b"")
    row = whole.width * 3
    assert (cut.width, cut.height) == (8, 6)
    assert cut.pixels == b"".join(
        whole.pixels[(20 + line) * row + 30 : (20 + line) * row + 54] for line in range(6)
    )

    # The same box of the same picture gives the same file: a save changes nothing.
    first = case.archive.to_bytes()
    pictures.cut_templates(case)
    assert case.archive.to_bytes() == first


def test_a_json_text_over_the_limit_is_not_parsed() -> None:
    assert testcase.read_json(b"[1.5]", limit=5) == [1.5]
    with pytest.raises(ValueError, match="larger than"):
        testcase.read_json(b"[1.50]", limit=5)
