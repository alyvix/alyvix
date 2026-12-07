# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix browsers install`: the browser binaries."""

import argparse
import sys
from typing import Any

from alyvix.cli.options import add_verbose
from alyvix.web import browsers


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("browsers", help="The browsers that the test cases use.")
    install = parser.add_subparsers(dest="action", required=True).add_parser(
        "install", help="Download the browser binaries."
    )
    install.add_argument(
        "engines",
        nargs="*",
        metavar="BROWSER",
        help="chromium (the default), firefox or webkit.",
    )
    install.add_argument(
        "--with-deps",
        action="store_true",
        help="Also install the system packages that the browsers need (Linux).",
    )
    add_verbose(install)
    install.set_defaults(handler=lambda arguments: _install(install, arguments))


def _install(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> int:
    engines = arguments.engines or ["chromium"]
    unknown = [engine for engine in engines if engine not in browsers.ENGINES]
    if unknown:
        parser.error(f"unknown browser: {', '.join(unknown)}")
    if browsers.install(engines, with_deps=arguments.with_deps):
        return 0
    print("The browsers could not be installed.", file=sys.stderr)
    return 1
