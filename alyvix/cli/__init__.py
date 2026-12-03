# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix` command."""

import argparse
from collections.abc import Sequence

from alyvix import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code of the process."""
    parser = argparse.ArgumentParser(
        prog="alyvix",
        description="Web monitoring and automation with performance measures.",
    )
    parser.add_argument("--version", action="version", version=f"alyvix {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0
