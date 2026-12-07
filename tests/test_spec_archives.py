# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The archive files of `alyvix/spec/fixtures/archives` are ZIP files that any ZIP program reads.

The Rust crate writes them with its own ZIP code. Here the ZIP reader of Python opens them, so
that a mistake in that code is seen by a second, independent program.
"""

import zipfile
from pathlib import Path

import pytest
from specs import FIXTURES

ARCHIVES = {
    "minimal.alyvix": "testcases/minimal",
    "portal_login.alyvix": "testcases/portal_login",
    "portal_login_timeout.report.alyvix": "reports/portal_login_timeout",
}
STORED_SUFFIXES = {".axs", ".png", ".webm", ".zip"}


def folder_files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_every_archive_file_is_listed() -> None:
    assert sorted(path.name for path in (FIXTURES / "archives").iterdir()) == sorted(ARCHIVES)


@pytest.mark.parametrize(("name", "folder"), ARCHIVES.items(), ids=list(ARCHIVES))
def test_archive_is_read_by_another_zip_reader(name: str, folder: str) -> None:
    expected = folder_files(FIXTURES / folder)
    with zipfile.ZipFile(FIXTURES / "archives" / name) as archive:
        assert archive.testzip() is None
        entries = archive.infolist()
        names = [entry.filename for entry in entries]
        assert names[:2] == ["mimetype", "manifest.json"]
        assert names[2:] == sorted(names[2:])
        assert {entry.filename: archive.read(entry) for entry in entries} == expected
        for entry in entries:
            stored = entry.filename == "mimetype" or Path(entry.filename).suffix in STORED_SUFFIXES
            wanted = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
            assert entry.compress_type == wanted, entry.filename
            assert entry.date_time == (1980, 1, 1, 0, 0, 0), entry.filename
