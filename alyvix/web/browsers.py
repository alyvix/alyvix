# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where the browser binaries are, and how they get there.

They are in the per-user data folder of Alyvix, so every environment on the machine shares
them and they are apart from the browsers of other programs.
"""

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

ENGINES: Final = ("chromium", "firefox", "webkit")
# The variable that tells the browser library where the binaries are.
_BROWSERS_VARIABLE: Final = "PLAYWRIGHT_BROWSERS_PATH"
_DATA_VARIABLE: Final = "ALYVIX_DATA_DIR"
_FOLDER: Final = "alyvix-alpha"


def data_dir() -> Path:
    """The per-user data folder of Alyvix. `ALYVIX_DATA_DIR` names another one."""
    chosen = os.environ.get(_DATA_VARIABLE)
    if chosen:
        return Path(chosen)
    home = Path.home()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / _FOLDER
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / _FOLDER
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else home / ".local" / "share") / _FOLDER


def browsers_dir() -> Path:
    return data_dir() / "browsers"


def use_browsers_dir() -> None:
    """Tell the browser library where the binaries are, unless the environment already
    says it. Called before the library starts."""
    os.environ.setdefault(_BROWSERS_VARIABLE, str(browsers_dir()))


def install(engines: Sequence[str] = ("chromium",), *, with_deps: bool = False) -> bool:
    """Download the browser binaries. `with_deps` also installs the system packages they
    need (Linux). True when the installer ended well."""
    unknown = [engine for engine in engines if engine not in ENGINES]
    if unknown:
        raise ValueError(f"unknown browsers: {', '.join(unknown)}")
    use_browsers_dir()
    # The installer of the browser library is a program of its own: it is started from this
    # interpreter, so it stays in this environment.
    # -P: a `playwright` folder where the command is called from is never the installer.
    command = [sys.executable, "-P", "-m", "playwright", "install", *engines]
    if with_deps:
        command.append("--with-deps")
    return subprocess.run(command, check=False).returncode == 0  # noqa: S603
