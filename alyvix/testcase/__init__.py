# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Test case files (`.alyvix`): load, save, migrate.

The archive is read and written by the native module: it refuses hostile files and computes the
hashes. This package gives the JSON documents as Python objects and brings a file of an older
format to the current one, in memory.
"""

import json
import logging
import math
import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NoReturn
from uuid import UUID

from alyvix import spec
from alyvix._native import Archive, ArchiveError
from alyvix.testcase.migrations import JsonObject, archive_error, migrate

__all__ = [
    "ArchiveError",
    "Manifest",
    "Testcase",
    "capabilities",
    "load",
    "new",
    "pinned",
    "put_document",
    "put_documents",
    "replace_file",
    "save",
    "templates_of",
]

MANIFEST_ENTRY = "manifest.json"
TESTCASE_ENTRY = "testcase.json"
LAYOUT_ENTRY = "layout.json"
CODE_FOLDER = "code/"
# The settings of pytest for the test files of the code nodes.
PYTEST_SETTINGS_ENTRY = "code/pytest.ini"
# The code files of a test case: one for a node, the modules of `code/lib/`, and the settings
# of pytest.
CODE_FILE = re.compile(r"code/(?:(?:lib/)?[A-Za-z0-9_]+\.py|pytest\.ini)")
# The extra Python packages of the code nodes.
REQUIREMENTS_ENTRY = "requirements.txt"
# One line of it: a package of the index with one exact version. Nothing else can be
# asked for: no option, no address, no folder, no range of versions.
_PINNED = re.compile(
    r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*==\s*([A-Za-z0-9]+(?:[.!+_-][A-Za-z0-9]+)*)"
)
# The pictures that the vision nodes look for, by file name.
TEMPLATE_FOLDER = "assets/templates/"
# Which definition screenshot belongs to which node, and how each was captured.
SCREENSHOTS_ENTRY = "assets/screenshots/index.json"

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Manifest:
    """`manifest.json` of a test case. The native module writes it when the test case is saved."""

    format: int
    testcase_id: UUID
    logic_sha256: str
    content_sha256: str
    required_capabilities: frozenset[str]


@dataclass(eq=False)
class Testcase:
    """A test case in memory.

    `logic` is `testcase.json` and `layout` is `layout.json`, brought to the current format.
    `archive` holds every entry as bytes, also the code, the screenshots, the templates and the
    files; its `testcase.json` and `layout.json` are replaced by `logic` and `layout` on save.
    """

    archive: Archive
    logic: JsonObject
    layout: JsonObject | None

    @property
    def manifest(self) -> Manifest:
        return _manifest(self.archive)

    @property
    def code(self) -> dict[str, str]:
        """The code files (`code/n7.py`, `code/lib/helpers.py`, `code/pytest.ini`) as texts,
        by their path. A byte that is not UTF-8 becomes the replacement character."""
        files: dict[str, str] = {}
        for path in self.archive.paths():
            data = self.archive.get(path)
            if path.startswith(CODE_FOLDER) and data is not None:
                files[path] = data.decode(errors="replace")
        return files

    @property
    def requirements(self) -> str:
        """The text of `requirements.txt`; empty without that file."""
        data = self.archive.get(REQUIREMENTS_ENTRY)
        return "" if data is None else data.decode(errors="replace")

    @property
    def templates(self) -> frozenset[str]:
        """The file names of the templates of the vision nodes (`assets/templates/logo.png`
        is `logo.png`)."""
        return templates_of(self.archive)

    @property
    def definitions(self) -> dict[str, JsonObject]:
        """The definition screenshots by their id, as `assets/screenshots/index.json` has
        them: the size of each and how it was captured. Empty without that file, and for a
        file that does not follow its schema: a vision object is then not compared with the
        picture it was drawn on."""
        data = self.archive.get(SCREENSHOTS_ENTRY)
        if data is None:
            return {}
        try:
            index = read_json(data)
        except ValueError:
            index = None
        if not spec.validator_for("screenshots-index.schema.json").is_valid(index):
            _LOG.warning("%s does not follow its schema and is not used", SCREENSHOTS_ENTRY)
            return {}
        return {entry["id"]: entry for entry in index["screenshots"]}


def pinned(requirements: str) -> tuple[list[str], list[int]]:
    """The packages that a `requirements.txt` asks for, each as `name==version` with the
    name as the package index writes it, in the order of the names; and the numbers of
    the lines that cannot be used. An empty line and a comment (`#`) ask for nothing. A
    package that is named again is a line that cannot be used."""
    packages: dict[str, str] = {}
    wrong: list[int] = []
    for number, line in enumerate(requirements.splitlines(), start=1):
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        match = _PINNED.fullmatch(text)
        name = "" if match is None else re.sub(r"[-_.]+", "-", match[1]).lower()
        if match is None or name in packages:
            wrong.append(number)
        else:
            packages[name] = match[2]
    return [f"{name}=={packages[name]}" for name in sorted(packages)], wrong


def templates_of(archive: Archive, prefix: str = "") -> frozenset[str]:
    """The file names of the templates in an archive whose test case is under `prefix`. A
    file in a folder below is not a template."""
    folder = prefix + TEMPLATE_FOLDER
    names = (path[len(folder) :] for path in archive.paths() if path.startswith(folder))
    return frozenset(name for name in names if name and "/" not in name)


def new(logic: JsonObject, layout: JsonObject | None = None) -> Testcase:
    """A test case without a file yet, with a new identifier. `save` writes it."""
    return Testcase(Archive.new_testcase(), logic, layout)


def load(path: Path) -> Testcase:
    """Read a test case file and bring it to the current format. The file is not changed."""
    with path.open("rb") as file:
        # One byte over the limit is enough for the native reader to refuse the file.
        data = file.read(Archive.MAX_BYTES + 1)
    archive = Archive.read(data)
    if archive.kind != "testcase":
        raise archive_error("not_a_testcase", "this file is a report, not a test case")
    found = _manifest(archive).format
    logic = _document(TESTCASE_ENTRY, _entry(archive, TESTCASE_ENTRY), found)
    layout_data = archive.get(LAYOUT_ENTRY)
    layout = None if layout_data is None else _document(LAYOUT_ENTRY, layout_data, found)
    migrate(logic, layout, found)
    return Testcase(archive, logic, layout)


def save(testcase: Testcase, path: Path) -> None:
    """Write the test case file, with the hashes of its content in the manifest. The file at
    `path` is replaced only by a complete new file.
    """
    archive = testcase.archive
    put_documents(testcase, archive)
    archive.seal()
    replace_file(path, archive.to_bytes())


def put_documents(testcase: Testcase, archive: Archive, prefix: str = "") -> None:
    """Put `logic` and `layout` of the test case into an archive, as `testcase.json` and
    `layout.json` under `prefix`: its own archive, or the copy a report keeps (`testcase/`).
    The manifest beside them says what a machine needs to run this logic."""
    put_document(archive, prefix + TESTCASE_ENTRY, testcase.logic)
    if testcase.layout is None:
        archive.remove(prefix + LAYOUT_ENTRY)
    else:
        put_document(archive, prefix + LAYOUT_ENTRY, testcase.layout)
    try:
        needs = capabilities(testcase.logic, spec.descriptors())
    except (AttributeError, KeyError, TypeError):
        # A logic that does not follow its schema: its list stays as it is, and `load`
        # refuses the file.
        return
    manifest = json.loads(_entry(archive, prefix + MANIFEST_ENTRY))
    manifest["required_capabilities"] = needs
    put_document(archive, prefix + MANIFEST_ENTRY, manifest)


def capabilities(
    testcase: Mapping[str, Any], descriptors: Mapping[str, Mapping[str, Any]]
) -> list[str]:
    """What a machine needs to run the test case (`browser`, ...), sorted."""
    found: set[str] = set()
    for body in (*testcase["graphs"].values(), *testcase["functions"].values()):
        for node in body["nodes"]:
            found.update(descriptors.get(node["type"], {}).get("capabilities", []))
    return sorted(found)


def _manifest(archive: Archive) -> Manifest:
    # The native module checked the manifest against its schema when it read or wrote it.
    raw = json.loads(_entry(archive, MANIFEST_ENTRY))
    return Manifest(
        format=raw["format"],
        testcase_id=UUID(raw["testcase_id"]),
        logic_sha256=raw["logic_sha256"],
        content_sha256=raw["content_sha256"],
        required_capabilities=frozenset(raw["required_capabilities"]),
    )


def _entry(archive: Archive, path: str) -> bytes:
    data = archive.get(path)
    if data is None:
        raise archive_error("missing_entry", f'the entry "{path}" is missing')
    return data


# Parsing takes many times the size of a text in memory, and an entry of an archive unpacks
# to much more than the file: no document of a test case or of a report comes near this size.
MAX_JSON_BYTES: Final = 16 * 1024 * 1024
# Lists and objects inside each other. The documents of the format stay far below, and what
# reads them later (also code that calls itself for every level) is safe up to here.
MAX_JSON_DEPTH: Final = 256


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not a JSON number")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        # 1e999 reads as infinity, which no JSON text can hold again.
        raise ValueError(f"{text} is too large for a number")
    return value


def _too_deep(value: Any) -> bool:
    """Whether lists and objects are inside each other more than `MAX_JSON_DEPTH` times. Level
    by level, not by a function that calls itself: the answer has to come for any depth."""
    level = [value]
    for _ in range(MAX_JSON_DEPTH):
        level = [
            child
            for item in level
            if isinstance(item, list | dict)
            for child in (item.values() if isinstance(item, dict) else item)
        ]
        if not level:
            return False
    # What is left lies inside `MAX_JSON_DEPTH` lists and objects: one more is too many.
    return any(isinstance(item, list | dict) for item in level)


def read_json(data: bytes, limit: int = MAX_JSON_BYTES) -> Any:
    """Parse JSON that comes from a file. Raises `ValueError` for a text over `limit` bytes,
    for a number that JSON does not have (`NaN`, `Infinity`, `1e999`) and for lists and objects
    inside each other more than `MAX_JSON_DEPTH` times."""
    if len(data) > limit:
        raise ValueError(f"it is larger than {limit // (1024 * 1024)} MiB")
    try:
        value = json.loads(data.decode(), parse_constant=_refuse_constant, parse_float=_finite)
    except RecursionError:
        # Some versions of Python give up on a deep text by themselves, others read it.
        value = None
        deep = True
    else:
        deep = _too_deep(value)
    if deep:
        raise ValueError(f"it is nested more than {MAX_JSON_DEPTH} levels deep")
    return value


def _document(path: str, data: bytes, format_version: int) -> JsonObject:
    """Parse a JSON entry of the format. It must be an object of the format of the manifest."""
    try:
        document = read_json(data)
    except ValueError as err:
        raise archive_error(
            "invalid_entry", f'the entry "{path}" is not valid JSON: {err}'
        ) from err
    if not isinstance(document, dict):
        raise archive_error("invalid_entry", f'the entry "{path}" is not a JSON object')
    found = document.get("format")
    if type(found) is not int or found != format_version:
        raise archive_error(
            "invalid_entry",
            f'the format of the entry "{path}" is not {format_version}, the one of the manifest',
        )
    return document


def put_document(archive: Archive, path: str, document: JsonObject) -> None:
    """Put a JSON document into an archive as the entry `path`."""
    stored = archive.get(path)
    # An unchanged document keeps its bytes, so a file that is loaded and saved stays the same.
    # Comparing the written text tells 1, 1.0 and true apart, which == does not.
    if stored is not None and json.dumps(json.loads(stored), sort_keys=True) == json.dumps(
        document, sort_keys=True
    ):
        return
    data = (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if len(data) > MAX_JSON_BYTES:
        # Never a file that `load` would refuse.
        raise archive_error(
            "invalid_entry",
            f'the entry "{path}" would be larger than {MAX_JSON_BYTES // (1024 * 1024)} MiB',
        )
    archive.insert(path, data)


def replace_file(path: Path, data: bytes) -> None:
    """Write a file so that it is always either the old file or the new one, never a part."""
    # Not tempfile.mkstemp: it makes a file that only its owner can read, and the replace would
    # give those permissions to the target file. "x" refuses a name that exists already.
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with temporary.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
