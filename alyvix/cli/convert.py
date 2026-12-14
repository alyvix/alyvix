# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix convert SCRIPT`: a Python, TypeScript or JavaScript script of the browser library
as a test case file. The ending of the file name says the language. Exit
code 0 when the test case was written, 2 when the script cannot be used or the file cannot be
written. The script is read, never run."""

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Final

from alyvix import testcase
from alyvix.cli.options import add_verbose
from alyvix.cli.terminal import printable
from alyvix.convert.python import Conversion, ConversionError
from alyvix.convert.script import convert_file

_KINDS: Final = {
    "code": "kept as code",
    "attention": "look at this",
    "info": "for your information",
}


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser(
        "convert",
        help="Make a test case from a script of the browser library.",
        description="Reads a script that uses the browser library and writes a test case that "
        "does the same: a Python script or a pytest file, a TypeScript or JavaScript script, "
        "a file of the test runner of the library, or a journey of Elastic Synthetics. The "
        "script is not run. What has no node is kept as code inside the test case, and "
        "listed.",
    )
    parser.add_argument(
        "script",
        type=Path,
        metavar="SCRIPT",
        help="A Python file (.py), or a TypeScript or JavaScript file (.ts, .js, .mjs, .cjs, "
        ".mts, .cts, .tsx, .jsx).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        metavar="FILE",
        help="The test case file to write. Without it: the name of the script with .alyvix, "
        "next to the script.",
    )
    parser.add_argument(
        "--as-script",
        action="store_true",
        help="Keep a Python script, or a test file for pytest, as it is: one node runs it, "
        "and each action in the browser is still measured.",
    )
    parser.add_argument(
        "--report",
        type=Path,
        metavar="FILE",
        help="Also write the notes of the conversion into this JSON file.",
    )
    parser.add_argument(
        "--force", action="store_true", help="Write over a file that is already there."
    )
    add_verbose(parser)
    parser.set_defaults(handler=_convert)


def write(found: Conversion, path: Path) -> None:
    """Write a converted script as a test case file."""
    case = testcase.new(found.testcase)
    for name, text in found.code.items():
        case.archive.insert(name, text.encode())
    testcase.save(case, path)


def _report(found: Conversion, script: str) -> dict[str, Any]:
    """The notes of a conversion as one JSON object, for a program that reads them."""
    return {
        "script": script,
        "counts": {kind: sum(1 for note in found.notes if note.kind == kind) for kind in _KINDS},
        "notes": [dataclasses.asdict(note) for note in found.notes],
    }


def _convert(arguments: argparse.Namespace) -> int:
    script: Path = arguments.script
    output: Path = arguments.output or script.with_suffix(".alyvix")
    notes: Path | None = arguments.report
    for path, option in ((output, "--output"), (notes, "--report")):
        if path is not None and path.exists() and not arguments.force:
            print(
                f"The file {path.name} is already there. Give another name with {option}, or "
                "write over it with --force.",
                file=sys.stderr,
            )
            return 2
    try:
        found = convert_file(script, as_script=arguments.as_script)
    except FileNotFoundError:
        print("The script does not exist.", file=sys.stderr)
        return 2
    except OSError:
        print("The script could not be read.", file=sys.stderr)
        return 2
    except ConversionError as error:
        print(str(error), file=sys.stderr)
        return 2
    try:
        write(found, output)
    except OSError:
        print(f"The file {output.name} could not be written.", file=sys.stderr)
        return 2
    if notes is not None:
        try:
            notes.write_text(
                json.dumps(_report(found, script.name), indent=2) + "\n", encoding="utf-8"
            )
        except OSError:
            print(f"The file {notes.name} could not be written.", file=sys.stderr)
            return 2
    nodes = found.testcase["graphs"]["main"]["nodes"]
    kept = sum(1 for node in nodes if node["type"] == "code.python")
    if arguments.as_script:
        print(f"Wrote {output.name}: one node that runs the script as it is.")
        return 0
    print(f"Wrote {output.name}: {len(nodes) - 1} nodes, {kept} of them hold code of the script.")
    for note in found.notes:
        where = f"line {note.line}" if note.line else "the script"
        # A note can quote the script.
        print(f"  {where} ({_KINDS[note.kind]}): {printable(note.message)}")
    return 0
