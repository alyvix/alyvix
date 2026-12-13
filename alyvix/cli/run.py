# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix run FILE`: runs a test case and prints its measures. The exit code is the state of
the run, as a monitoring check gives it: 0 ok, 1 warning, 2 critical, 3 failed. A test case
that cannot run at all also ends with 3.

A secret parameter never gets its value on the command line, where other users of the machine
could read it: it comes from the parameters file, or it is asked at the terminal.

With `--server` and `--tenant` the report file is sent to an Alyvix Server after the run. The
exit code is then the state of the run when the server has it, and 3 when it does not.
"""

import argparse
import getpass
import json
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from alyvix import flow
from alyvix.cli import upload
from alyvix.cli.options import add_verbose
from alyvix.cli.validate import load, show
from alyvix.session import Outcome, Run, RunOptions, RunRefused, new_run_id

_CANNOT_RUN: Final = 3
# How long the command waits for the end of a run that it asked to stop.
_STOP_WAIT_S: Final = 60.0
_MEASURES: Final = ("node", "group", "function_call", "detail")
# The parameter types whose value on the command line is taken as it is written.
_AS_WRITTEN: Final = ("string", "file")


class _Refused(Exception):
    """The arguments of the command cannot be used. The text is the message for the user."""


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("run", help="Run a test case and print its measures.")
    parser.add_argument("file", type=Path, metavar="FILE", help="A .alyvix test case file.")
    parser.add_argument(
        "-p",
        "--param",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="The value of a parameter that is not a secret; for a file parameter, the path "
        "of the file. Can be given more than once.",
    )
    parser.add_argument(
        "--params-file",
        type=Path,
        metavar="FILE",
        help="A JSON file with the values of the parameters by name, also of the secret ones.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        metavar="FOLDER",
        help="Where the report file is written. Without it: next to the test case.",
    )
    parser.add_argument("--headed", action="store_true", help="Show the browser window.")
    upload.add_options(parser, required=False)
    add_verbose(parser)
    parser.set_defaults(handler=lambda arguments: _run(parser, arguments))


def _run(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> int:
    file: Path = arguments.file
    if (arguments.server is None) != (arguments.tenant is None):
        parser.error("--server and --tenant go together: give both, or neither")
    if arguments.ca_file is not None and arguments.server is None:
        parser.error("--ca-file goes with --server and --tenant")
    target: upload.Server | None = None
    if arguments.server is not None:
        # Checked before the run, so that a wrong address or a missing token costs no run.
        try:
            target = upload.server(arguments.server, arguments.tenant, arguments.ca_file)
        except upload.UploadFailed as failed:
            print(str(failed), file=sys.stderr)
            return _CANNOT_RUN
    case = load(file)
    if case is None:
        return _CANNOT_RUN
    issues = flow.check(case.logic, case.code, case.templates, case.requirements)
    if issues:
        show(issues)
        return _CANNOT_RUN
    # The document follows its schema: it was checked just above.
    parameters: Any = case.logic["parameters"]
    try:
        values, secrets, files = _values(parameters, arguments.param, arguments.params_file)
        options = RunOptions(
            testcase_name=file.stem[:100] or "testcase",
            arguments=values,
            secrets=secrets,
            files=files,
            headed=arguments.headed,
            report_dir=arguments.output_dir or file.resolve().parent,
        )
        run = Run(case, options, new_run_id(), _print_event)
    except (_Refused, RunRefused) as refused:
        print(str(refused), file=sys.stderr)
        return _CANNOT_RUN
    outcome = _execute(run)
    if outcome is None:
        print("The run did not end.", file=sys.stderr)
        return _CANNOT_RUN
    failure = ""
    if outcome.error_code is not None:
        failure = f" - {outcome.error_message} [{outcome.error_code}]"
    print(f"{options.testcase_name}: {outcome.exit}{failure}")
    if outcome.report_path is not None:
        print(f"Report: {outcome.report_path}")
    if target is None:
        return outcome.state
    if outcome.report_path is None:
        print(
            "The report file was not written, so the run was not sent to the server.",
            file=sys.stderr,
        )
        return _CANNOT_RUN
    try:
        print(upload.push(outcome.report_path, target))
    except upload.UploadFailed as failed:
        ca_file = f' --ca-file "{arguments.ca_file}"' if arguments.ca_file is not None else ""
        print(
            f"{failed}\nThe report file is kept. To send it later: alyvix report push "
            f'"{outcome.report_path}" --server {target.address} --tenant "{target.tenant}"'
            f"{ca_file}",
            file=sys.stderr,
        )
        return _CANNOT_RUN
    return outcome.state


def _execute(run: Run) -> Outcome | None:
    """Run on a thread of its own, so that Ctrl+C can ask the run to stop: the `exit` graph
    still runs and the report is still written. None when the run did not end in time."""
    outcomes: list[Outcome] = []
    thread = threading.Thread(
        target=lambda: outcomes.append(run.execute()), name="alyvix-run", daemon=True
    )
    try:
        thread.start()
        while thread.is_alive():
            thread.join(0.2)
    except KeyboardInterrupt:
        print("Stopping the run.", file=sys.stderr)
        run.request_stop()
        thread.join(_STOP_WAIT_S)
    return outcomes[0] if outcomes else None


def _print_event(event: str, record: Mapping[str, Any]) -> None:
    """One line for each measure when it is complete, and for each line of the log that the
    test case wrote or that tells a problem."""
    if event == "span.finished" and record["kind"] in _MEASURES:
        took = f"{record['duration_us'] / 1000:.0f} ms" if "duration_us" in record else ""
        print(f"{record['status']:<12} {took:>10}  {record['name']}")
    elif event == "log" and (record["source"] == "user" or record["level"] != "info"):
        print(f"{record['level']:<12} {'':>10}  {record['message']}")


def _values(
    parameters: Sequence[Mapping[str, Any]], given: Sequence[str], file: Path | None
) -> tuple[dict[str, object], dict[str, str], dict[str, Path]]:
    """The values of the parameters; the secret ones and the files apart."""
    types = {item["name"]: item["type"] for item in parameters}
    values: dict[str, object] = _file_values(file) if file is not None else {}
    for text in given:
        name, separator, value = text.partition("=")
        if not separator or not name:
            raise _Refused(f"A parameter is written as NAME=VALUE, not as: {text}")
        if types.get(name) == "secret":
            raise _Refused(
                f"The parameter '{name}' is a secret: its value is not written on the command "
                "line. Put it in the parameters file, or leave it out to be asked for it."
            )
        values[name] = value if types.get(name, "string") in _AS_WRITTEN else _typed(value)
    secrets: dict[str, str] = {}
    files: dict[str, Path] = {}
    for name, kind in types.items():
        if kind == "file" and name in values:
            path = values.pop(name)
            if not isinstance(path, str) or not path:
                raise _Refused(f"The parameter '{name}' is a file: its value must be a path.")
            files[name] = Path(path)
        if kind != "secret":
            continue
        if name in values:
            secret = values.pop(name)
            if not isinstance(secret, str):
                raise _Refused(f"The parameter '{name}' is a secret: its value must be a text.")
            secrets[name] = secret
        elif sys.stdin.isatty():
            secrets[name] = getpass.getpass(f"Value of the secret parameter '{name}': ")
    return values, secrets, files


def _file_values(file: Path) -> dict[str, object]:
    try:
        document = json.loads(file.read_text(encoding="utf-8"))
    except OSError:
        raise _Refused("The parameters file could not be read.") from None
    except ValueError:
        raise _Refused("The parameters file is not valid JSON.") from None
    if not isinstance(document, dict):
        raise _Refused("The parameters file must hold one JSON object: the values by name.")
    return document


def _typed(text: str) -> object:
    """A value that is not a text, as JSON writes it (`5`, `true`, `[1, 2]`); a text that is
    not JSON stays a text, so a date needs no quotes."""
    try:
        return json.loads(text)
    except ValueError:
        return text
