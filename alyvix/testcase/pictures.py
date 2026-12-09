# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The definition screenshots of a test case: the pictures that nodes name with
`screenshot_id`. Each one is a frame of a store in `assets/screenshots/`, and `index.json` of
that folder says where it is and how it was captured.
"""

import logging
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from alyvix._native import Picture, Store, StoreError, StoreWriter
from alyvix.testcase import SCREENSHOTS_ENTRY, Testcase, put_document
from alyvix.testcase.migrations import JsonObject, JsonValue

FOLDER: Final = "assets/screenshots/"

_LOG: Final = logging.getLogger(__name__)
_STORE_SUFFIX: Final = ".axs"
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True)
class Captured:
    """A new picture for a test case. `details` is what the index says about it besides the
    place and the size: `context`, and `control_rect` and `captured_at` when they are known."""

    png: bytes
    details: JsonObject


def rewrite(case: Testcase, wanted: Mapping[str, Captured | None]) -> None:
    """Make the screenshots of the archive of `case` the ones of `wanted`, by their id and in
    its order: a new picture, or None for a screenshot that the archive has already.

    A screenshot that is not there, and a new picture that cannot be read, are left out: a
    test case is saved also when a picture of it was lost.
    """
    archive = case.archive
    stored = case.definitions
    entries: list[JsonValue] = []
    used: set[str] = set()
    writer = StoreWriter()
    store = _free_store(archive.paths())
    for name, captured in wanted.items():
        if captured is None:
            if name in stored:
                entries.append(stored[name])
                used.add(str(stored[name]["store"]))
            continue
        try:
            picture = Picture.from_png(captured.png)
            frame = writer.push(picture)
        except StoreError:
            _LOG.warning("the screenshot %s cannot be read and is not saved", name, exc_info=True)
            continue
        used.add(store)
        entries.append(
            {
                "id": name,
                "store": store,
                "frame": frame,
                "width": picture.width,
                "height": picture.height,
                **captured.details,
            }
        )
    if store in used:
        archive.insert(FOLDER + store, writer.finish())
    # shortcut: a store goes away only when no screenshot is left in it, the frames of removed
    # screenshots stay in a store that is still used; write the stores again when files grow.
    for path in archive.paths():
        if (
            path.startswith(FOLDER)
            and path.endswith(_STORE_SUFFIX)
            and path[len(FOLDER) :] not in used
        ):
            archive.remove(path)
    if entries:
        put_document(
            archive, SCREENSHOTS_ENTRY, {"format": case.logic["format"], "screenshots": entries}
        )
    else:
        archive.remove(SCREENSHOTS_ENTRY)


def read(case: Testcase, screenshot_id: str) -> Picture | None:
    """The picture of a screenshot of the test case. None when the test case has no screenshot
    with this id. Raises `StoreError` for a store that cannot be read."""
    # The index follows its schema: the store is a file name and the frame a number.
    entry: Any = case.definitions.get(screenshot_id)
    if entry is None:
        return None
    data = case.archive.get(FOLDER + entry["store"])
    return None if data is None else Store(data).rebuild(entry["frame"])


def png_of(picture: Picture) -> bytes:
    """The picture as a PNG file."""
    pixels = picture.pixels
    stride = picture.width * 3
    # Every row starts with the byte of its filter: 0, the bytes as they are.
    rows = b"".join(b"\x00" + pixels[at : at + stride] for at in range(0, len(pixels), stride))
    header = struct.pack(">IIBBBBB", picture.width, picture.height, 8, 2, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows))
        + _chunk(b"IEND", b"")
    )


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _free_store(paths: list[str]) -> str:
    """The name of a store that the archive does not have yet."""
    number = 1
    while f"{FOLDER}rec-{number}{_STORE_SUFFIX}" in paths:
        number += 1
    return f"rec-{number}{_STORE_SUFFIX}"
