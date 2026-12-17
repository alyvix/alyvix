# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Where the browser binaries are, and how they get there.

They are in the per-user data folder of Alyvix, so every environment on the machine shares
them and they are apart from the browsers of other programs. An installation that brings its
browsers with it (the offline installer of Alyvix Studio) has them in the folder `browsers`
of its own Python: they are used as long as the user has installed none.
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
# What the installer of the browser library writes before each folder it would fill, and the
# file it leaves in a folder that it has filled.
_LOCATION: Final = "Install location:"
_COMPLETE: Final = "INSTALLATION_COMPLETE"
_LIST_TIMEOUT_S: Final = 60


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


def _own_dir() -> Path:
    return data_dir() / "browsers"


def _brought_dir() -> Path:
    return Path(sys.prefix) / "browsers"


def browsers_dir() -> Path:
    """The folder of the user; before the user has one, the folder that this Python brings
    with it, when it brings one."""
    own = _own_dir()
    brought = _brought_dir()
    return brought if brought.is_dir() and not own.is_dir() else own


def use_browsers_dir() -> None:
    """Tell the browser library where the binaries are, unless the environment already
    says it. Called before the library starts."""
    os.environ.setdefault(_BROWSERS_VARIABLE, str(browsers_dir()))


def _refuse_unknown(engines: Sequence[str]) -> None:
    unknown = [engine for engine in engines if engine not in ENGINES]
    if unknown:
        raise ValueError(f"unknown browsers: {', '.join(unknown)}")


def installed(engines: Sequence[str] = ("chromium",)) -> bool:
    """True when the binaries of the browsers are in the folder in use. Nothing is
    downloaded and no browser starts: the installer of the browser library names the folders
    that these browsers need, and each must be there and complete."""
    _refuse_unknown(engines)
    use_browsers_dir()
    command = [sys.executable, "-P", "-m", "playwright", "install", "--dry-run", *engines]
    try:
        listed = subprocess.run(  # noqa: S603
            command,
            check=False,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_LIST_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return False
    if listed.returncode != 0:
        return False
    folders = [
        Path(line.partition(_LOCATION)[2].strip())
        for line in listed.stdout.splitlines()
        if _LOCATION in line
    ]
    return bool(folders) and all((folder / _COMPLETE).is_file() for folder in folders)


def install(engines: Sequence[str] = ("chromium",), *, with_deps: bool = False) -> bool:
    """Download the browser binaries. `with_deps` also installs the system packages they
    need (Linux). True when the installer ended well."""
    _refuse_unknown(engines)
    own = _own_dir()
    if browsers_dir() != own:
        # The folder that this Python brings is not written to, and from now on the folder
        # of the user is the one in use: it gets the browsers that were used until now too.
        found = [entry.name for entry in _brought_dir().iterdir()]
        brought = [e for e in ENGINES if any(name.startswith(f"{e}-") for name in found)]
        engines = [*engines, *(engine for engine in brought if engine not in engines)]
    os.environ.setdefault(_BROWSERS_VARIABLE, str(own))
    # The installer of the browser library is a program of its own: it is started from this
    # interpreter, so it stays in this environment.
    # -P: a `playwright` folder where the command is called from is never the installer.
    command = [sys.executable, "-P", "-m", "playwright", "install", *engines]
    if with_deps:
        command.append("--with-deps")
    return subprocess.run(command, check=False).returncode == 0  # noqa: S603
