# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Options that every command has."""

import argparse


def add_verbose(parser: argparse.ArgumentParser) -> None:
    """`--verbose`: the technical log of the program is not printed without it."""
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print the technical log of the program on the standard error, to find a problem.",
    )
