# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A script file of the browser library as a test case: the command line and the session
read it with the same limits, and choose the language from the ending of its name. The
script becomes the nodes that do the same, or stays as it is in one node that runs it."""

import ast
from pathlib import Path
from typing import Final

from alyvix.convert import python, typescript
from alyvix.convert.draft import Draft
from alyvix.convert.python import TOO_DEEP, Conversion, ConversionError, Note
from alyvix.flow.code import SCRIPT, path_of

# A script a person wrote is far smaller; a larger file is something else.
_MAX_BYTES: Final = 2 * 1024 * 1024
# The endings of a TypeScript or JavaScript file, and whether it may have the tags of JSX.
# Any other ending is read as Python.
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


def unchanged(source: str) -> Conversion:
    """A Python script, or a test file for pytest, as the one node of a test case that runs
    it as it is. Raises `ConversionError`."""
    try:
        ast.parse(source)
    except SyntaxError as error:
        raise ConversionError(
            f"Line {error.lineno} of the script is not valid Python: {error.msg}. "
            "Correct the script and try again."
        ) from None
    except RecursionError:
        raise ConversionError(TOO_DEEP) from None
    draft = Draft()
    node = draft.step(SCRIPT)
    note = Note(
        "info",
        0,
        "The script runs as it is, in one node. Each action in the browser is a measure of the "
        "run; the steps cannot be changed in the graph, only in the code.",
        node["id"],
    )
    return Conversion(draft.document(), {path_of(node["id"]): source}, (note,))


def convert_file(path: Path, *, as_script: bool = False) -> Conversion:
    """Read the script at `path` and convert it; with `as_script`, keep it as it is in one
    node. The script is read, never run.

    Raises `FileNotFoundError` when there is no such file, another `OSError` when it cannot be
    read, and `ConversionError`, with a message for the user, when it cannot be used."""
    with path.open("rb") as file:
        data = file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ConversionError("The script is larger than 2 MiB: it is not converted.")
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConversionError(
            "The script is not a text in UTF-8: save it as UTF-8 and try again."
        ) from None
    tags = _SCRIPT_ENDINGS.get(path.suffix.lower())
    if as_script:
        if tags is not None:
            raise ConversionError(
                "Only a Python script can run as it is. A TypeScript or JavaScript script is "
                "converted into the nodes that do the same: choose that."
            )
        return unchanged(source)
    if tags is None:
        return python.convert(source)
    return typescript.convert(source, tsx=tags)
