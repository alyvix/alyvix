# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Types of the extension module built from `native/crates/alyvix-py`."""

from collections.abc import Callable
from typing import ClassVar, Literal, final

FORMAT_VERSION: int

def version() -> str: ...
def new_id() -> str: ...

# A node of the syntax tree of a script: its kind in the grammar (or the text of a token;
# ERROR and MISSING where the script has a mistake), the name its parent gives it, whether
# the grammar names it, where it starts and ends in the bytes of the source as UTF-8, its
# line from 1, and its children.
type SyntaxNode = tuple[str, str | None, bool, int, int, int, list[SyntaxNode]]

def parse_script(source: str, tsx: bool) -> SyntaxNode: ...

type ArchiveErrorKind = Literal[
    "alyvix3_file",
    "not_an_archive",
    "unsupported",
    "limit_exceeded",
    "path_not_allowed",
    "duplicate_entry",
    "special_file",
    "damaged",
    "missing_entry",
    "invalid_entry",
    "newer_format",
    "hash_mismatch",
    "manifest_mismatch",
    "not_a_report",
    # Raised by alyvix.testcase, never by the native module.
    "not_a_testcase",
    # A reason that a newer native module knows and this list does not name yet.
    "other",
]

type StoreErrorKind = Literal[
    "invalid_store",
    "no_such_frame",
    "damaged_frame",
    "invalid_picture",
    "encoding",
    "self_check_failed",
    "other",
]

class ArchiveError(Exception):
    kind: ArchiveErrorKind

class StoreError(Exception):
    kind: StoreErrorKind

@final
class Archive:
    MAX_BYTES: ClassVar[int]
    @staticmethod
    def read(data: bytes) -> Archive: ...
    @staticmethod
    def new_testcase() -> Archive: ...
    @staticmethod
    def new_report(testcase: Archive, run_id: str) -> Archive: ...
    @property
    def kind(self) -> Literal["testcase", "report"]: ...
    def paths(self) -> list[str]: ...
    def get(self, path: str) -> bytes | None: ...
    def insert(self, path: str, data: bytes) -> None: ...
    def remove(self, path: str) -> None: ...
    def verify(self) -> None: ...
    def seal(self) -> None: ...
    def to_bytes(self) -> bytes: ...

@final
class Picture:
    def __init__(self, width: int, height: int, pixels: bytes) -> None: ...
    @staticmethod
    def from_png(data: bytes) -> Picture: ...
    @property
    def width(self) -> int: ...
    @property
    def height(self) -> int: ...
    @property
    def pixels(self) -> bytes: ...

@final
class StoreWriter:
    def __init__(self) -> None: ...
    def push(self, picture: Picture) -> int: ...
    def finish(self) -> bytes: ...

@final
class Store:
    def __init__(self, data: bytes) -> None: ...
    def __len__(self) -> int: ...
    def rebuild(self, index: int) -> Picture: ...

# x, y, width, height, in the pixels of a screenshot.
type Rect = tuple[int, int, int, int]

type VisionErrorKind = Literal["invalid_input", "kernel_failed", "invalid_output"]

class VisionError(Exception):
    kind: VisionErrorKind

@final
class Screenshot:
    def __init__(self, picture: Picture) -> None: ...
    @staticmethod
    def from_jpeg(data: bytes) -> Screenshot: ...
    @property
    def width(self) -> int: ...
    @property
    def height(self) -> int: ...
    def crop(self, area: Rect) -> Template: ...

@final
class Template: ...

@final
class ImageSearch:
    def __init__(self, template: Template, likelihood: float, match_colors: bool) -> None: ...
    # The places with their scores, and the best score of the area, also under the likelihood.
    def find(
        self, screen: Screenshot, area: Rect | None, scaling_factor: float
    ) -> tuple[list[tuple[Rect, float]], float | None]: ...

@final
class RectangleSearch:
    def __init__(
        self, min_width: int, max_width: int, min_height: int, max_height: int
    ) -> None: ...
    def find(self, screen: Screenshot, area: Rect | None, scaling_factor: float) -> list[Rect]: ...

@final
class Language:
    def __init__(self, name: str, data: bytes) -> None: ...

@final
class Region:
    # area: dx, dy, width, height from the place of the main; unlimited: left, up, right, down.
    def __init__(self, area: Rect, unlimited: tuple[bool, bool, bool, bool]) -> None: ...

@final
class Word:
    @property
    def text(self) -> str: ...
    @property
    def left(self) -> int: ...
    @property
    def top(self) -> int: ...
    @property
    def right(self) -> int: ...
    @property
    def bottom(self) -> int: ...
    @property
    def confidence(self) -> float: ...

# group, sub, region before the cut, area that was read (None: nothing), words -> place or None.
type ReadText = Callable[[int, int, Rect, Rect | None, list[Word]], Rect | None]
type MainSearch = ImageSearch | RectangleSearch
type SubSearch = ImageSearch | RectangleSearch | Language

def read_words(screen: Screenshot, language: Language, area: Rect) -> list[Word]: ...
def auto_contour(
    screen: Screenshot, scaling_factor: float
) -> tuple[list[Rect], list[Rect], list[Rect]]: ...

# The places of each group, the main of each group it appeared with, and the best score of
# each component of each group (the main first; None: not an image, or never searched).
def find_object(
    screen: Screenshot,
    groups: list[tuple[MainSearch, list[tuple[Region, SubSearch]]]],
    scaling_factor: float,
    read_text: ReadText,
) -> tuple[
    list[list[tuple[Rect, list[Rect | None]]]], list[int] | None, list[list[float | None]]
]: ...
