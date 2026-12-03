# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The installed package: version, native module and command line."""

import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import alyvix
from alyvix import _native


def test_version_is_the_same_everywhere() -> None:
    assert alyvix.__version__ == _native.version() == version("alyvix-alpha")


def test_module_runs_as_command_line(tmp_path: Path) -> None:
    # Started from another folder, so the installed package is used and not the source tree.
    result = subprocess.run(
        [sys.executable, "-m", "alyvix", "--version"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
        check=True,
    )
    assert result.stdout.strip() == f"alyvix {alyvix.__version__}"
