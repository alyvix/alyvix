# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix/spec/fixtures/golden.json`: what every reader of the format finds in the fixtures.

The file is written from what the Python readers find: the archive of the native module,
`alyvix.testcase` and the pins of `alyvix.flow.pins`. The tests of the crate `alyvix-format`
check the archive facts against the same file, and the tests of the model of the editor check
the test case facts, so the readers of the three languages are compared with each other.

After a wanted change of a fixture or of a reader, write the file again and read the difference
before it is committed:

    ALYVIX_UPDATE_FIXTURES=1 python -m pytest tests/test_spec_golden.py
"""

import dataclasses
import difflib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from specs import FIXTURES, node_descriptors

from alyvix import testcase
from alyvix._native import Archive
from alyvix.flow.pins import pins_of

GOLDEN = FIXTURES / "golden.json"
DESCRIPTION = (
    "What every reader of the format must find in the fixtures of this folder: for each archive "
    "its kind, its entries without mimetype and its manifests, whose hashes are those of the "
    "content; for each test case the nodes of each graph with their pins, written as in "
    "pins/expected.json, and the number of its edges. Written by "
    "`ALYVIX_UPDATE_FIXTURES=1 python -m pytest tests/test_spec_golden.py`, never by hand."
)


def manifest_of(archive: Archive, path: str) -> Any:
    data = archive.get(path)
    assert data is not None, path
    return json.loads(data)


def archive_facts(path: Path) -> dict[str, Any]:
    archive = Archive.read(path.read_bytes())
    archive.verify()
    facts: dict[str, Any] = {"kind": archive.kind, "entries": archive.paths()}
    if archive.kind == "testcase":
        manifest = testcase.load(path).manifest
        facts["testcase_manifest"] = dataclasses.asdict(manifest) | {
            "testcase_id": str(manifest.testcase_id),
            "required_capabilities": sorted(manifest.required_capabilities),
        }
    else:
        facts["testcase_manifest"] = manifest_of(archive, "testcase/manifest.json")
        facts["report_manifest"] = manifest_of(archive, "manifest.json")
    return facts


def model_facts(logic: dict[str, Any]) -> dict[str, Any]:
    descriptors = node_descriptors()
    facts: dict[str, Any] = {}
    for kind in ("graphs", "functions"):
        facts[kind] = {}
        for name, body in logic[kind].items():
            function = body if kind == "functions" else None
            nodes = [
                {
                    "id": node["id"],
                    "pins": [
                        [pin.side, pin.id] if pin.type is None else [pin.side, pin.id, pin.type]
                        for pin in pins_of(
                            node, descriptors[node["type"]], testcase=logic, function=function
                        )
                    ],
                }
                for node in body["nodes"]
            ]
            facts[kind][name] = {"nodes": nodes, "edges": len(body["edges"])}
    return facts


def golden_text() -> str:
    folder = FIXTURES / "archives"
    archives = {path.name: archive_facts(path) for path in sorted(folder.iterdir())}
    document = {
        "description": DESCRIPTION,
        "archives": archives,
        "testcases": {
            name.removesuffix(".alyvix"): model_facts(testcase.load(folder / name).logic)
            for name, facts in archives.items()
            if facts["kind"] == "testcase"
        },
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def test_the_golden_file_holds_what_the_readers_find() -> None:
    made = golden_text()
    if os.environ.get("ALYVIX_UPDATE_FIXTURES") == "1":
        GOLDEN.write_text(made, encoding="utf-8", newline="\n")
        return
    wanted = GOLDEN.read_text(encoding="utf-8")
    if made != wanted:
        difference = difflib.unified_diff(
            wanted.splitlines(keepends=True),
            made.splitlines(keepends=True),
            f"{GOLDEN.name} (in the repository)",
            f"{GOLDEN.name} (read now)",
        )
        pytest.fail(
            f"{GOLDEN.name} is out of date. After a wanted change, write it again with "
            "`ALYVIX_UPDATE_FIXTURES=1 python -m pytest tests/test_spec_golden.py`.\n"
            + "".join(difference),
            pytrace=False,
        )
