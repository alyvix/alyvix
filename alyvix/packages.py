# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The extra Python packages of the code nodes: those that `requirements.txt` of a test case
names.

A run installs nothing. `install` is a step of its own, which a person asks for
(`alyvix packages install`); a run only looks for the folder. Each set of packages has one
folder in the per-user data folder of Alyvix. Its name is a hash of the set and of the
interpreter, so test cases with the same set share it, and a set that changed never finds the
packages of the old one.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from alyvix.web.browsers import data_dir

# Enough for large packages on a slow line; an installer that hangs still ends.
_INSTALL_TIMEOUT_S: Final = 1800.0


def _root() -> Path:
    return data_dir() / "packages"


def folder(packages: Sequence[str]) -> Path:
    """Where the packages of a set are once they are installed. `packages` is the set as
    `testcase.pinned` gives it."""
    # Compiled packages fit one version of the interpreter and one platform only.
    made_for = f"{sys.implementation.cache_tag} {sysconfig.get_platform()}"
    key = hashlib.sha256("\n".join([made_for, *packages]).encode()).hexdigest()[:32]
    return _root() / key


def install(packages: Sequence[str]) -> bool:
    """Install a set of packages into its folder, with what they depend on. True when the
    folder is there at the end. The installer writes what it does to the standard output."""
    target = folder(packages)
    if target.is_dir():
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.getpid()}.partial")
    # The installer is a program of its own: it is started from this interpreter, so it
    # works for this environment. Each package is `name==version`: no word of the command
    # can be an option. Only built packages: nothing of a package runs while it is installed.
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-input",
        "--disable-pip-version-check",
        "--only-binary",
        ":all:",
        "--target",
        str(partial),
        *packages,
    ]
    try:
        done = subprocess.run(  # noqa: S603
            command, check=False, stdin=subprocess.DEVNULL, timeout=_INSTALL_TIMEOUT_S
        )
        if done.returncode != 0:
            return False
        # The folder gets its name only when it is whole: a run never finds half a set.
        partial.rename(target)
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        # Another installer was faster, or the folder cannot be written.
        return target.is_dir()
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    return True


def loaded_from_another(wanted: Path) -> bool:
    """True when this process has loaded a module from the folder of another set. Such a
    module stays loaded, so code that asks for `wanted` would get the old one."""
    root = _root()
    for module in list(sys.modules.values()):
        file: object = getattr(module, "__file__", None)
        if not isinstance(file, str):
            continue
        path = Path(file)
        if path.is_relative_to(root) and not path.is_relative_to(wanted):
            return True
    return False
