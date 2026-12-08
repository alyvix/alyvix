# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Computer vision on pictures of the page: templates, rectangles, the text of a region and
objects of one main with its subs, found as Alyvix 4 finds them; the mouse and the keyboard on
the pixels of a page picture.

The functions of the code of a code node (`find_image`, `read_text`, `click_at`, ...) are the
code that the vision nodes call. The searches on one picture (`alyvix.cv.search`) need no run.
"""

from alyvix.cv.errors import VisionFailure, VisionNotFound
from alyvix.cv.facade import (
    click_at,
    drag,
    find_image,
    find_object,
    find_rectangles,
    move_to,
    read_text,
    type_keys,
)
from alyvix.cv.search import MainFound, ObjectFound
from alyvix.ocr import Reading, Rect

__all__ = [
    "MainFound",
    "ObjectFound",
    "Reading",
    "Rect",
    "VisionFailure",
    "VisionNotFound",
    "click_at",
    "drag",
    "find_image",
    "find_object",
    "find_rectangles",
    "move_to",
    "read_text",
    "type_keys",
]
