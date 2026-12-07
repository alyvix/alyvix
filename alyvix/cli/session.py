# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix session --stdio`: the protocol of a host (the editor, the server) on the standard
input and output of the process."""

import argparse
import contextlib
import logging
import sys
from typing import Any

from alyvix.cli.options import add_verbose
from alyvix.session import Server


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser(
        "session", help="Talk to a host program. Started by the editor and by the server."
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        required=True,
        help="Use the standard input and output for the messages.",
    )
    add_verbose(parser)
    parser.set_defaults(handler=_session)


def _session(_arguments: argparse.Namespace) -> int:
    # The standard error carries the diagnostics; a host never parses them.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    reader, writer = sys.stdin.buffer, sys.stdout.buffer
    # Only the messages of the protocol may reach the standard output: what any other code
    # of the process prints goes to the standard error.
    with contextlib.redirect_stdout(sys.stderr):
        return Server(reader, writer).serve()
