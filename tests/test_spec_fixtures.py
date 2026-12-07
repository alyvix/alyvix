# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The schemas of `alyvix/spec/schemas` accept the valid fixtures and refuse the invalid ones."""

import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from specs import FIXTURES, SCHEMA_BASE, load_json, schema_documents, validator_for

# Which schema checks which file of a fixture folder. A `.jsonl` file is checked line by line.
TESTCASE_FILES = {
    "manifest.json": "manifest.schema.json#/$defs/testcase",
    "testcase.json": "testcase.schema.json",
    "layout.json": "layout.schema.json",
    "assets/screenshots/index.json": "screenshots-index.schema.json",
}
REPORT_FILES = {
    "manifest.json": "manifest.schema.json#/$defs/report",
    "run.json": "report.schema.json#/$defs/run",
    "spans.jsonl": "report.schema.json#/$defs/span",
    "values.jsonl": "report.schema.json#/$defs/value",
    "log.jsonl": "report.schema.json#/$defs/log",
}
MIMETYPES = {
    "testcases": "application/vnd.alyvix.testcase+zip",
    "reports": "application/vnd.alyvix.report+zip",
}


def fixture_documents() -> list[tuple[str, str, Any]]:
    """Every document of the valid fixtures as (label, schema reference, document)."""
    found: list[tuple[str, str, Any]] = []
    for kind, files in (("testcases", TESTCASE_FILES), ("reports", REPORT_FILES)):
        for folder in sorted((FIXTURES / kind).iterdir()):
            for name, reference in files.items():
                path = folder / name
                if not path.exists():
                    continue
                label = f"{kind}/{folder.name}/{name}"
                if path.suffix == ".jsonl":
                    lines = path.read_text(encoding="utf-8").splitlines()
                    found.extend(
                        (f"{label}:{number}", reference, json.loads(line))
                        for number, line in enumerate(lines, 1)
                    )
                else:
                    found.append((label, reference, load_json(path)))
    return found


VALID = fixture_documents()
INVALID: list[dict[str, Any]] = load_json(FIXTURES / "invalid" / "cases.json")


@pytest.mark.parametrize("name", sorted(schema_documents()))
def test_schema_is_a_valid_schema(name: str) -> None:
    document = schema_documents()[name]
    Draft202012Validator.check_schema(document)
    assert document["$id"] == SCHEMA_BASE + name


@pytest.mark.parametrize(
    ("reference", "document"), [v[1:] for v in VALID], ids=[v[0] for v in VALID]
)
def test_valid_fixture_is_accepted(reference: str, document: Any) -> None:
    errors = [error.message for error in validator_for(reference).iter_errors(document)]
    assert errors == []


@pytest.mark.parametrize("case", INVALID, ids=[case["reason"] for case in INVALID])
def test_invalid_document_is_refused(case: dict[str, Any]) -> None:
    assert not validator_for(case["schema"]).is_valid(case["document"])


def test_every_fixture_folder_is_complete() -> None:
    assert VALID, "no fixture found: the search is broken"
    for kind, mimetype in MIMETYPES.items():
        for folder in sorted((FIXTURES / kind).iterdir()):
            # No line end: the entry must hold the media type and nothing else.
            assert (folder / "mimetype").read_bytes() == mimetype.encode("ascii"), folder.name
            assert (folder / "manifest.json").exists(), folder.name


def test_fixture_of_the_documented_example_exists() -> None:
    testcase = load_json(FIXTURES / "testcases" / "portal_login" / "testcase.json")
    assert [node["type"] for node in testcase["graphs"]["main"]["nodes"]] == [
        "flow.start",
        "web.goto",
        "web.fill",
    ]
