# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix packages install FILE`: the Python packages that the code of a test case asks for
in its `requirements.txt`. With `--hashes HASHES` and no test case file, the packages that the
file of the hashes names. Exit code 0 when they are installed, 1 when they could not be
installed, 2 when the file or the file of the hashes cannot be used, 3 when a package file
has none of the hashes of its package, 4 when the installer did not end in time."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Final

from alyvix import packages, testcase
from alyvix.cli.options import add_verbose
from alyvix.cli.validate import load

_DIGEST: Final = re.compile(r"[0-9a-f]{64}")
# A package with compiled code has one file for each system and Python version.
_DIGESTS_MAX: Final = 256
_FAILED: Final = {
    packages.Installed.NO: "The packages could not be installed.",
    packages.Installed.HASH_MISMATCH: (
        "A package file has none of the SHA-256 values that were given: nothing was installed."
    ),
    packages.Installed.TIME_LIMIT: "The installer did not end in time: nothing was installed.",
}


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser(
        "packages", help="The Python packages that the code of a test case uses."
    )
    install = parser.add_subparsers(dest="action", required=True).add_parser(
        "install", help="Install the packages that a test case asks for."
    )
    install.add_argument(
        "file",
        type=Path,
        nargs="?",
        metavar="FILE",
        help="A .alyvix test case file. Without it, the packages that --hashes names.",
    )
    install.add_argument(
        "--hashes",
        type=Path,
        metavar="HASHES",
        help=(
            "A JSON object with a list of the SHA-256 values of the files of each package, "
            "by name==version. Every file is checked against the list of its package, and "
            "only the listed packages are installed: not what they depend on."
        ),
    )
    add_verbose(install)
    install.set_defaults(handler=_install)


def _is_digest_list(value: object) -> bool:
    return (
        isinstance(value, list)
        and 0 < len(value) <= _DIGESTS_MAX
        and all(isinstance(digest, str) and _DIGEST.fullmatch(digest) for digest in value)
    )


def _digests(path: Path) -> dict[str, list[str]] | None:
    """The SHA-256 values of the files of each package, by `name==version`; None, after a
    message for the user, when the file cannot be used."""
    try:
        read: object = json.loads(path.read_bytes())
    except (OSError, ValueError):
        print("The file of the hashes cannot be read as JSON.", file=sys.stderr)
        return None
    if not isinstance(read, dict) or not all(_is_digest_list(value) for value in read.values()):
        print(
            "The file of the hashes must be a JSON object with a list of 1 to 256 values of "
            "64 lowercase hexadecimal digits for each package.",
            file=sys.stderr,
        )
        return None
    return read


def _install(arguments: argparse.Namespace) -> int:
    digests = None
    if arguments.hashes is not None:
        digests = _digests(arguments.hashes)
        if digests is None:
            return 2
    if arguments.file is not None:
        case = load(arguments.file)
        if case is None:
            return 2
        requirements = case.requirements
    elif digests is not None:
        # The names are read as the lines of a test case, so the folder of the list is the one
        # that a run of a test case with these packages looks for.
        requirements = "\n".join(digests)
    else:
        print("Give a test case file, the file of the hashes, or both.", file=sys.stderr)
        return 2
    wanted, wrong = testcase.pinned(requirements)
    if wrong:
        print(
            "The list of packages cannot be used: see line "
            f"{', '.join(str(line) for line in wrong)}. Each line names one package with one "
            "exact version, like name==1.2.3.",
            file=sys.stderr,
        )
        return 2
    if not wanted:
        given = (
            "The test case asks for"
            if arguments.file is not None
            else "The file of the hashes names"
        )
        print(f"{given} no packages.")
        return 0
    if digests is not None:
        missing = [package for package in wanted if package not in digests]
        if missing:
            print(
                f"The file of the hashes has no SHA-256 for: {', '.join(missing)}.", file=sys.stderr
            )
            return 2
    # Before the installer writes its own lines.
    print(f"Packages: {', '.join(wanted)}", flush=True)
    installed = packages.install(wanted, digests)
    if installed is packages.Installed.YES:
        print("The packages are installed.")
    else:
        print(_FAILED[installed], file=sys.stderr)
    return int(installed)
