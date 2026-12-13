# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix report show FILE`: the summary of a report file. Exit code 0 when the summary was
printed, 2 when the file cannot be used.

`alyvix report push FILE --server URL --tenant NAME`: sends a report file to an Alyvix Server.
Exit code 0 when the server has the run, 3 when it does not."""

import argparse
import sys
from pathlib import Path
from typing import Any, Final

from alyvix.cli import upload
from alyvix.cli.options import add_verbose
from alyvix.perf import Record
from alyvix.report import ArchiveError, read

# The exit code of a report that the server does not have: "unknown" for a monitoring check.
_NOT_SENT: Final = 3


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("report", help="Work with report files.")
    actions = parser.add_subparsers(dest="action", title="actions", required=True)
    show = actions.add_parser("show", help="Print the summary of a report file.")
    show.add_argument("file", type=Path, metavar="FILE", help="A .report.alyvix file.")
    add_verbose(show)
    show.set_defaults(handler=_show)
    push = actions.add_parser("push", help="Send a report file to an Alyvix Server.")
    push.add_argument("file", type=Path, metavar="FILE", help="A .report.alyvix file.")
    upload.add_options(push, required=True)
    add_verbose(push)
    push.set_defaults(handler=_push)


def _push(arguments: argparse.Namespace) -> int:
    try:
        target = upload.server(arguments.server, arguments.tenant, arguments.ca_file)
        print(upload.push(arguments.file, target))
    except upload.UploadFailed as failed:
        print(str(failed), file=sys.stderr)
        return _NOT_SENT
    return 0


def _show(arguments: argparse.Namespace) -> int:
    try:
        found = read(arguments.file)
    except FileNotFoundError:
        print("The file does not exist.", file=sys.stderr)
        return 2
    except OSError:
        print("The file could not be read.", file=sys.stderr)
        return 2
    except ArchiveError as error:
        print(f"The file cannot be used: {error}.", file=sys.stderr)
        return 2
    run = found.run
    offset = run["utc_offset_minutes"]
    hours, minutes = divmod(abs(offset), 60)
    print(f"Test case: {_printable(run['testcase_name'])}")
    print(
        f"Started:   {run['started_at']} "
        f"(time zone of the host: UTC{'-' if offset < 0 else '+'}{hours:02}:{minutes:02})"
    )
    print(f"Duration:  {run['duration_us'] / 1_000_000:.3f} s")
    print(f"Exit:      {run['exit']} (state {run['state']})")
    if "error_code" in run or "error_message" in run:
        message = _printable(run.get("error_message", ""))
        code = f" [{run['error_code']}]" if "error_code" in run else ""
        print(f"Failure:   {message}{code}".rstrip())
    rows = _measures(found.spans)
    if rows:
        print("Measures:")
        width = max(len(name) for name, _ in rows)
        for name, status in rows:
            print(f"  {name:<{width}}  {status}".rstrip())
    return 0


def _measures(spans: list[Record]) -> list[tuple[str, str]]:
    """Every span but the run, in the order of the tree, as (indented name, status and
    measure)."""
    inside: dict[int | None, list[Record]] = {}
    for span in spans:
        inside.setdefault(span["parent_span_id"], []).append(span)
    rows: list[tuple[str, str]] = []
    seen: set[int] = set()
    waiting = [(span, 0) for span in reversed(inside.get(None, []))]
    # A loop and not a recursion: the depth of a tree read from a file has no limit. The set
    # of the spans already shown ends a cycle of parents in a damaged file.
    while waiting:
        span, depth = waiting.pop()
        if span["span_id"] in seen:
            continue
        seen.add(span["span_id"])
        if span["kind"] != "run":
            status = span["status"]
            if "duration_us" in span:
                status = f"{status:<12}  {span['duration_us'] / 1000:>10.1f} ms"
            if "error_code" in span:
                status += f"  [{span['error_code']}]"
            rows.append(("  " * depth + _printable(span["name"]), status))
            depth += 1
        waiting.extend((child, depth) for child in reversed(inside.get(span["span_id"], [])))
    return rows


def _printable(text: str) -> str:
    """A text of the file without the characters that could control the terminal."""
    return "".join(character if character.isprintable() else "?" for character in text)
