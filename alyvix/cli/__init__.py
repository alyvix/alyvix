# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix` command. Each command is a module with a `register` function, which adds its
parser and names the function that runs it."""

import argparse
import logging
import sys
from collections.abc import Sequence
from typing import Final

from alyvix import __version__
from alyvix.cli import browsers, convert, nagios, packages, report, run, session, validate

_LOG: Final = logging.getLogger(__name__)
# The exit code when the program itself fails: "unknown" for a monitoring check.
_PROGRAM_ERROR: Final = 3
# The exit code of a command that Ctrl+C ended, as a shell gives it.
_INTERRUPTED: Final = 130


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code of the process."""
    parser = argparse.ArgumentParser(
        prog="alyvix",
        description="Web monitoring and automation with performance measures.",
    )
    parser.add_argument("--version", action="version", version=f"alyvix {__version__}")
    commands = parser.add_subparsers(dest="command", title="commands")
    for command in (run, validate, convert, report, session, browsers, packages):
        command.register(commands)
    arguments = parser.parse_args(argv)
    if arguments.command is None:
        parser.print_help()
        return 0
    if arguments.verbose:
        logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    try:
        code: int = arguments.handler(arguments)
    except KeyboardInterrupt:
        return _INTERRUPTED
    except Exception:
        # The last safety net: the details are for the technical log, never for the user.
        _LOG.exception("the command %s ended with an error of the program", arguments.command)
        message = (
            "Something went wrong inside Alyvix. Run the command again with --verbose to see "
            "the details."
        )
        print(message, file=sys.stderr)
        if arguments.command == "run" and arguments.output == "nagios":
            # A Nagios check always prints its line.
            print(nagios.unknown(message))
        return _PROGRAM_ERROR
    return code
