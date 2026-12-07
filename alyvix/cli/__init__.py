# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix` command. Each command is a module with a `register` function, which adds its
parser and names the function that runs it."""

import argparse
from collections.abc import Sequence

from alyvix import __version__
from alyvix.cli import browsers, report, run, session, validate


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code of the process."""
    parser = argparse.ArgumentParser(
        prog="alyvix",
        description="Web monitoring and automation with performance measures.",
    )
    parser.add_argument("--version", action="version", version=f"alyvix {__version__}")
    commands = parser.add_subparsers(dest="command", title="commands")
    for command in (run, validate, report, session, browsers):
        command.register(commands)
    arguments = parser.parse_args(argv)
    if arguments.command is None:
        parser.print_help()
        return 0
    code: int = arguments.handler(arguments)
    return code
