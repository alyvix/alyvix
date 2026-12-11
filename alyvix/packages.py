# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The extra Python packages of the code nodes: those that `requirements.txt` of a test case
names.

A run installs nothing. `install` is a step of its own, which a person or a runner asks for
(`alyvix packages install`); a run only looks for the folder. Each set of packages has one
folder in the per-user data folder of Alyvix, or in the folder that `ALYVIX_PACKAGES_DIR`
names. Its name is a hash of the set and of the interpreter, so test cases with the same set
share it, and a set that changed never finds the packages of the old one.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Mapping, Sequence
from enum import IntEnum
from pathlib import Path
from typing import Final

from alyvix.web.browsers import data_dir

# Enough for large packages on a slow line; an installer that hangs still ends.
_INSTALL_TIMEOUT_S: Final = 1800.0
# The folder of the packages of every set, in place of the one in the data folder. A runner
# sets it for the installation and for its runs, which have per-user folders of their own.
_FOLDER_VARIABLE: Final = "ALYVIX_PACKAGES_DIR"
# pip says that a file does not have its hash only in words: the exit code is the one of any
# error.
_HASH_MISMATCH: Final = b"DO NOT MATCH THE HASHES"


class Installed(IntEnum):
    """How an installation ended. The value is the exit code of `alyvix packages install`."""

    YES = 0
    NO = 1
    HASH_MISMATCH = 3
    TIME_LIMIT = 4


def _root() -> Path:
    chosen = os.environ.get(_FOLDER_VARIABLE)
    # A relative folder would depend on where the process starts: it is not used.
    if chosen and Path(chosen).is_absolute():
        return Path(chosen)
    return data_dir() / "packages"


def folder(packages: Sequence[str]) -> Path:
    """Where the packages of a set are once they are installed. `packages` is the set as
    `testcase.pinned` gives it."""
    # Compiled packages fit one version of the interpreter and one platform only.
    made_for = f"{sys.implementation.cache_tag} {sysconfig.get_platform()}"
    key = hashlib.sha256("\n".join([made_for, *packages]).encode()).hexdigest()[:32]
    return _root() / key


def install(
    packages: Sequence[str], digests: Mapping[str, Sequence[str]] | None = None
) -> Installed:
    """Install a set of packages into its folder. Without `digests` the packages come with
    what they depend on. `digests` is the SHA-256 of each file that may be installed for each
    package of the set, by `name==version`, so that a package with compiled code fits more
    than one system: the installer then takes a file that has one of the hashes of its
    package, refuses a file with another hash and installs no package that is not in the set,
    not even what the packages depend on. The installer writes what it does to the standard
    output."""
    target = folder(packages)
    if target.is_dir():
        return Installed.YES
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{target.name}.{os.getpid()}.partial")
    listed = target.with_name(f"{target.name}.{os.getpid()}.requirements.txt")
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
    ]
    if digests is None:
        command.extend(packages)
    else:
        command.extend(["--require-hashes", "--no-deps", "--requirement", str(listed)])
    try:
        if digests is not None:
            listed.write_text(
                "".join(
                    " --hash=sha256:".join([package, *digests[package]]) + "\n"
                    for package in packages
                )
            )
        done = subprocess.run(  # noqa: S603
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            stderr=None if digests is None else subprocess.PIPE,
            timeout=_INSTALL_TIMEOUT_S,
        )
        if done.stderr:
            sys.stderr.buffer.write(done.stderr)
            sys.stderr.flush()
        if done.returncode != 0:
            mismatch = done.stderr is not None and _HASH_MISMATCH in done.stderr
            return Installed.HASH_MISMATCH if mismatch else Installed.NO
        # The folder gets its name only when it is whole: a run never finds half a set.
        partial.rename(target)
    except subprocess.TimeoutExpired:
        return Installed.TIME_LIMIT
    except OSError:
        # Another installer was faster, or the folder cannot be written.
        return Installed.YES if target.is_dir() else Installed.NO
    finally:
        shutil.rmtree(partial, ignore_errors=True)
        listed.unlink(missing_ok=True)
    return Installed.YES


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
