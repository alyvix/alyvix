# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix convert SCRIPT`: a Python, TypeScript or JavaScript script of the browser library
as a test case file. The ending of the file name says the language. Exit
code 0 when the test case was written, 2 when the script cannot be used or the file cannot be
written. The script is read, never run."""

import argparse
import sys
from pathlib import Path
from typing import Any, Final

from alyvix import testcase
from alyvix.cli.options import add_verbose
from alyvix.convert import python, typescript
from alyvix.convert.python import Conversion, ConversionError

# A script a person wrote is far smaller; a larger file is something else.
_MAX_BYTES: Final = 2 * 1024 * 1024
# The endings of a TypeScript or JavaScript file, and whether it may have the tags of JSX.
_SCRIPT_ENDINGS: Final = {
    ".ts": False,
    ".mts": False,
    ".cts": False,
    ".js": False,
    ".mjs": False,
    ".cjs": False,
    ".tsx": True,
    ".jsx": True,
}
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
        "--force", action="store_true", help="Write over a file that is already there."
    )
    add_verbose(parser)
    parser.set_defaults(handler=_convert)


def _source(path: Path) -> str | None:
    """The text of the script; None, after a message for the user, when it cannot be used."""
    try:
        with path.open("rb") as file:
            data = file.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        print("The script does not exist.", file=sys.stderr)
        return None
    except OSError:
        print("The script could not be read.", file=sys.stderr)
        return None
    if len(data) > _MAX_BYTES:
        print("The script is larger than 2 MiB: it is not converted.", file=sys.stderr)
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        print("The script is not a text in UTF-8: save it as UTF-8 and try again.", file=sys.stderr)
        return None


def write(found: Conversion, path: Path) -> None:
    """Write a converted script as a test case file."""
    case = testcase.new(found.testcase)
    for name, text in found.code.items():
        case.archive.insert(name, text.encode())
    testcase.save(case, path)


def _convert(arguments: argparse.Namespace) -> int:
    script: Path = arguments.script
    output: Path = arguments.output or script.with_suffix(".alyvix")
    if output.exists() and not arguments.force:
        print(
            f"The file {output.name} is already there. Give another name with --output, or "
            "write over it with --force.",
            file=sys.stderr,
        )
        return 2
    source = _source(script)
    if source is None:
        return 2
    try:
        tags = _SCRIPT_ENDINGS.get(script.suffix.lower())
        if tags is None:
            found = python.convert(source)
        else:
            found = typescript.convert(source, tsx=tags)
    except ConversionError as error:
        print(str(error), file=sys.stderr)
        return 2
    try:
        write(found, output)
    except OSError:
        print(f"The file {output.name} could not be written.", file=sys.stderr)
        return 2
    nodes = found.testcase["graphs"]["main"]["nodes"]
    kept = sum(1 for node in nodes if node["type"] == "code.python")
    print(f"Wrote {output.name}: {len(nodes) - 1} nodes, {kept} of them hold code of the script.")
    for note in found.notes:
        where = f"line {note.line}" if note.line else "the script"
        print(f"  {where} ({_KINDS[note.kind]}): {note.message}")
    return 0
