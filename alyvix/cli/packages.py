# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix packages install FILE`: the Python packages that the code of a test case asks for
in its `requirements.txt`. Exit code 0 when they are installed, 1 when they could not be
installed, 2 when the file cannot be used."""

import argparse
import sys
from pathlib import Path
from typing import Any

from alyvix import packages, testcase
from alyvix.cli.options import add_verbose
from alyvix.cli.validate import load


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser(
        "packages", help="The Python packages that the code of a test case uses."
    )
    install = parser.add_subparsers(dest="action", required=True).add_parser(
        "install", help="Install the packages that a test case asks for."
    )
    install.add_argument("file", type=Path, metavar="FILE", help="A .alyvix test case file.")
    add_verbose(install)
    install.set_defaults(handler=_install)


def _install(arguments: argparse.Namespace) -> int:
    case = load(arguments.file)
    if case is None:
        return 2
    wanted, wrong = testcase.pinned(case.requirements)
    if wrong:
        print(
            "The list of packages of the test case cannot be used: see line "
            f"{', '.join(str(line) for line in wrong)}. Each line names one package with one "
            "exact version, like name==1.2.3.",
            file=sys.stderr,
        )
        return 2
    if not wanted:
        print("The test case asks for no packages.")
        return 0
    # Before the installer writes its own lines.
    print(f"Packages: {', '.join(wanted)}", flush=True)
    if packages.install(wanted):
        print("The packages are installed.")
        return 0
    print("The packages could not be installed.", file=sys.stderr)
    return 1
