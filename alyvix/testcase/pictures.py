# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The definition screenshots of a test case: the pictures that nodes name with
`screenshot_id`. Each one is a frame of a store in `assets/screenshots/`, and `index.json` of
that folder says where it is and how it was captured.
"""

import logging
import struct
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

from alyvix._native import ArchiveError, Picture, Store, StoreError, StoreWriter
from alyvix.testcase import (
    SCREENSHOTS_ENTRY,
    TEMPLATE_FOLDER,
    Testcase,
    put_document,
    templates_of,
)
from alyvix.testcase.migrations import JsonObject, JsonValue

FOLDER: Final = "assets/screenshots/"

_VISION_OBJECT: Final = "vision.object"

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


def cut_templates(case: Testcase) -> None:
    """Make the templates of the archive of `case` the ones that the image components of its
    vision objects name.

    A component of a node that has a definition screenshot gets the box of the component, cut
    from that picture without loss: the template follows the box and the picture. A component
    of a node without a picture, or with a box that is not on its picture, keeps the template
    that the archive has. A template that no component names is removed.
    """
    archive = case.archive
    named: set[str] = set()
    # The test case follows its schema: `save` lets no other in.
    logic: Any = case.logic
    for body in (*logic["graphs"].values(), *logic["functions"].values()):
        for node in body["nodes"]:
            boxes = dict(_image_boxes(node)) if node["type"] == _VISION_OBJECT else {}
            named.update(boxes)
            picture = _definition_of(case, node) if boxes else None
            if picture is None:
                continue
            for name, rect in boxes.items():
                part = cut(picture, rect) if "/" not in name else None
                if part is None:
                    continue
                try:
                    archive.insert(TEMPLATE_FOLDER + name, png_of(part))
                except ArchiveError:
                    # Not a file name of an archive: the validation says that it is missing.
                    _LOG.warning("the template of a component of %s has no usable name", node["id"])
    for name in templates_of(archive) - named:
        archive.remove(TEMPLATE_FOLDER + name)


def _image_boxes(node: Mapping[str, Any]) -> Iterator[tuple[str, object]]:
    """The template name and the box of every image component of a vision object."""
    # The config may not follow its schema: the validation says so, the save goes on.
    config = node.get("config")
    components = config.get("components") if isinstance(config, dict) else None
    for component in components if isinstance(components, list) else []:
        image = component.get("image") if isinstance(component, dict) else None
        name = image.get("template") if isinstance(image, dict) else None
        if isinstance(name, str):
            yield name, component.get("rect")


def _definition_of(case: Testcase, node: Mapping[str, Any]) -> Picture | None:
    """The definition screenshot of a node; None when the archive does not have it whole."""
    name = node.get("screenshot_id")
    if not isinstance(name, str):
        return None
    try:
        return read(case, name)
    except StoreError:
        _LOG.warning("the screenshot %s cannot be read: no template is cut from it", name)
        return None


def cut(picture: Picture, rect: object) -> Picture | None:
    """The part of a picture in a box; None for a box that is not whole on the picture."""
    if not isinstance(rect, dict):
        return None
    x, y, width, height = (rect.get(side) for side in ("x", "y", "width", "height"))
    if not (
        isinstance(x, int)
        and isinstance(y, int)
        and isinstance(width, int)
        and isinstance(height, int)
        and x >= 0
        and y >= 0
        and width > 0
        and height > 0
        and x + width <= picture.width
        and y + height <= picture.height
    ):
        return None
    pixels = picture.pixels
    stride = picture.width * 3
    rows = (
        pixels[(y + row) * stride + x * 3 : (y + row) * stride + (x + width) * 3]
        for row in range(height)
    )
    return Picture(width, height, b"".join(rows))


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
