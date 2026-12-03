# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every source file of the repository starts with the SPDX lines."""

from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
SOURCE_SUFFIXES = {".py", ".pyi", ".rs", ".toml", ".yml", ".yaml", ".c", ".cpp", ".h", ".hpp"}
SKIPPED_FOLDERS = {".git", ".venv", "target", "dist", "build", "__pycache__"}
LICENSE_LINE = "SPDX-License-Identifier: GPL-3.0-or-later"
COPYRIGHT_LINE = "SPDX-FileCopyrightText: "


def source_files() -> list[Path]:
    return [
        path
        for path in REPOSITORY.rglob("*")
        if path.is_file()
        and path.suffix in SOURCE_SUFFIXES
        and not SKIPPED_FOLDERS.intersection(path.relative_to(REPOSITORY).parts)
        and not any(part.startswith(".") and part.endswith("_cache") for part in path.parts)
    ]


def test_source_files_have_spdx_header() -> None:
    files = source_files()
    assert files, "no source file found: the search is broken"
    missing = []
    for path in files:
        with path.open(encoding="utf-8") as handle:
            head = "".join(handle.readline() for _ in range(5))
        if LICENSE_LINE not in head or COPYRIGHT_LINE not in head:
            missing.append(str(path.relative_to(REPOSITORY)))
    assert not missing, f"files without SPDX header: {missing}"
