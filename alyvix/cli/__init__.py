# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix` command."""

import argparse
import sys
from collections.abc import Sequence

from alyvix import __version__
from alyvix.web import browsers


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code of the process."""
    parser = argparse.ArgumentParser(
        prog="alyvix",
        description="Web monitoring and automation with performance measures.",
    )
    parser.add_argument("--version", action="version", version=f"alyvix {__version__}")
    commands = parser.add_subparsers(dest="command", title="commands")
    browsers_parser = commands.add_parser("browsers", help="The browsers that the test cases use.")
    install = browsers_parser.add_subparsers(dest="action", required=True).add_parser(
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
    arguments = parser.parse_args(argv)
    if arguments.command == "browsers":
        engines = arguments.engines or ["chromium"]
        unknown = [engine for engine in engines if engine not in browsers.ENGINES]
        if unknown:
            install.error(f"unknown browser: {', '.join(unknown)}")
        if browsers.install(engines, with_deps=arguments.with_deps):
            return 0
        print("The browsers could not be installed.", file=sys.stderr)
        return 1
    parser.print_help()
    return 0
