# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix validate FILE`: the problems of a test case file, and what a machine needs to run
it. Exit code 0 when the test case can run, 1 when it has problems, 2 when the file cannot be
used."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from alyvix import flow, spec, testcase
from alyvix.cli.options import add_verbose
from alyvix.cli.terminal import printable


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("validate", help="Check a test case file.")
    parser.add_argument("file", type=Path, metavar="FILE", help="A .alyvix test case file.")
    add_verbose(parser)
    parser.set_defaults(handler=_validate)


def load(path: Path) -> testcase.Testcase | None:
    """The test case of a file; None, after a message for the user, when it cannot be used."""
    case = read(path)
    if isinstance(case, str):
        print(case, file=sys.stderr)
        return None
    return case


def read(path: Path) -> testcase.Testcase | str:
    """The test case of a file, or the message for the user that says why it cannot be used."""
    try:
        return testcase.load(path)
    except FileNotFoundError:
        return "The file does not exist."
    except OSError:
        return "The file could not be read."
    except testcase.ArchiveError as error:
        return f"The file cannot be used: {error}."


def show(issues: Sequence[flow.Issue], file: TextIO | None = None) -> None:
    """One line for each problem, then their number; on the standard output without `file`."""
    for issue in issues:
        # A problem names things of the file.
        print(printable(problem(issue)), file=file)
    print(f"Problems found: {len(issues)}.", file=file)


def problem(issue: flow.Issue) -> str:
    """A problem in one line: where it is, what it is, and its code."""
    place = " / ".join(part for part in (issue.graph, issue.node, issue.pin) if part)
    return f"{place or 'test case'}: {issue.message} [{issue.code}]"


def _validate(arguments: argparse.Namespace) -> int:
    case = load(arguments.file)
    if case is None:
        return 2
    issues = flow.check(case.logic, case.code, case.templates, case.requirements)
    if issues:
        show(issues)
        return 1
    needs = flow.capabilities(case.logic, spec.descriptors())
    print("The test case is valid." + (f" It needs: {', '.join(needs)}." if needs else ""))
    return 0
