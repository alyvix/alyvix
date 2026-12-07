# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix validate FILE`: the problems of a test case file, and what a machine needs to run
it. Exit code 0 when the test case can run, 1 when it has problems, 2 when the file cannot be
used."""

import argparse
import sys
from pathlib import Path
from typing import Any

from alyvix import flow, spec, testcase


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("validate", help="Check a test case file.")
    parser.add_argument("file", type=Path, metavar="FILE", help="A .alyvix test case file.")
    parser.set_defaults(handler=_validate)


def _validate(arguments: argparse.Namespace) -> int:
    try:
        case = testcase.load(arguments.file)
    except FileNotFoundError:
        print("The file does not exist.", file=sys.stderr)
        return 2
    except OSError:
        print("The file could not be read.", file=sys.stderr)
        return 2
    except testcase.ArchiveError as error:
        print(f"The file cannot be used: {error}.", file=sys.stderr)
        return 2
    issues = flow.check(case.logic)
    for issue in issues:
        place = " / ".join(part for part in (issue.graph, issue.node, issue.pin) if part)
        print(f"{place or 'test case'}: {issue.message} [{issue.code}]")
    if issues:
        print(f"Problems found: {len(issues)}.")
        return 1
    needs = flow.capabilities(case.logic, spec.descriptors())
    print("The test case is valid." + (f" It needs: {', '.join(needs)}." if needs else ""))
    return 0
