# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Types of the extension module built from `native/crates/alyvix-py`."""

from typing import ClassVar, Literal, final

FORMAT_VERSION: int

def version() -> str: ...
def new_id() -> str: ...

type ArchiveErrorKind = Literal[
    "alyvix4_file",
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
