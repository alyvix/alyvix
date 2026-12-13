# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A script file of the browser library as a test case: the command line and the session
read it with the same limits, and choose the language from the ending of its name."""

from pathlib import Path
from typing import Final

from alyvix.convert import python, typescript
from alyvix.convert.python import Conversion, ConversionError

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


def convert_file(path: Path) -> Conversion:
    """Read the script at `path` and convert it. The script is read, never run.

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
    if tags is None:
        return python.convert(source)
    return typescript.convert(source, tsx=tags)
