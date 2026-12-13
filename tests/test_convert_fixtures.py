# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scripts of the browser library as people and the code generator of the library write
them, each with the whole result that the converter must give.

Each file of `tests/conversions/` is a script, read and never run; next to it,
`<script>.json` is its expected result: the test case, the code files as lists of lines,
and the notes. After a wanted change of the converter, write the expected results again
and read the difference before it is committed:

    ALYVIX_WRITE_EXPECTED=1 python -m pytest tests/test_convert_fixtures.py
"""

import dataclasses
import difflib
import json
import os
from pathlib import Path

import pytest

from alyvix import flow
from alyvix.convert.script import convert_file

FOLDER = Path(__file__).parent / "conversions"
SCRIPTS = sorted(path for path in FOLDER.iterdir() if path.suffix != ".json")


def result_of(script: Path) -> str:
    found = convert_file(script)
    # A converted script is a test case that can run.
    assert flow.check(found.testcase, dict(found.code)) == []
    document = {
        "testcase": found.testcase,
        "code": {path: found.code[path].split("\n") for path in sorted(found.code)},
        "notes": [dataclasses.asdict(note) for note in found.notes],
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


@pytest.mark.parametrize("script", SCRIPTS, ids=[path.name for path in SCRIPTS])
def test_a_script_gives_its_expected_result(script: Path) -> None:
    made = result_of(script)
    expected = script.with_name(script.name + ".json")
    if os.environ.get("ALYVIX_WRITE_EXPECTED") == "1":
        expected.write_text(made, encoding="utf-8", newline="\n")
        return
    wanted = expected.read_text(encoding="utf-8")
    if made != wanted:
        difference = difflib.unified_diff(
            wanted.splitlines(keepends=True),
            made.splitlines(keepends=True),
            f"{expected.name} (expected)",
            f"{script.name} (converted now)",
        )
        pytest.fail("".join(difference), pytrace=False)


def test_every_language_has_scripts() -> None:
    assert {".py", ".js", ".mjs", ".ts"} <= {path.suffix for path in SCRIPTS}
