# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix run FILE`: runs a test case and prints its measures. The exit code is the state of
the run, as a monitoring check gives it: 0 ok, 1 warning, 2 critical, 3 failed. A test case
that cannot run at all also ends with 3.

With `--output nagios` the standard output holds one line only, the one of a Nagios check
(`alyvix.cli.nagios`); the messages that tell a problem stay on the standard error. A run that
failed is then critical, with the exit code 2: 3 is left to a check that could not be made.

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

from alyvix import flow, perf, spec
from alyvix.cli import nagios, upload
from alyvix.cli.options import add_verbose
from alyvix.cli.terminal import printable
from alyvix.cli.validate import problem, read, show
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
    parser.add_argument(
        "--output",
        choices=["nagios"],
        help="nagios: print only one line, as a Nagios check does: the state, a text and the "
        "measures that the test case always reports.",
    )
    upload.add_options(parser, required=False)
    add_verbose(parser)
    parser.set_defaults(handler=lambda arguments: _run(parser, arguments))


def _run(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> int:
    file: Path = arguments.file
    as_nagios = arguments.output == "nagios"
    wrong = None
    if (arguments.server is None) != (arguments.tenant is None):
        wrong = "--server and --tenant go together: give both, or neither"
    elif arguments.ca_file is not None and arguments.server is None:
        wrong = "--ca-file goes with --server and --tenant"
    if wrong is not None:
        if as_nagios:
            return _cannot_run(wrong, as_nagios)
        parser.error(wrong)
    target: upload.Server | None = None
    if arguments.server is not None:
        # Checked before the run, so that a wrong address or a missing token costs no run.
        try:
            target = upload.server(arguments.server, arguments.tenant, arguments.ca_file)
        except upload.UploadFailed as failed:
            return _cannot_run(str(failed), as_nagios)
    case = read(file)
    if isinstance(case, str):
        return _cannot_run(case, as_nagios)
    issues = flow.check(case.logic, case.code, case.templates, case.requirements)
    if issues:
        show(issues, sys.stderr if as_nagios else None)
        if as_nagios:
            more = f" (and {len(issues) - 1} more)" if len(issues) > 1 else ""
            print(nagios.unknown(f"The test case cannot run: {problem(issues[0])}{more}"))
        return _CANNOT_RUN
    # The document follows its schema: it was checked just above.
    parameters: Any = case.logic["parameters"]
    # The finished spans of the run, for the Nagios line.
    spans: list[perf.Record] = []

    def keep(event: str, record: perf.Record) -> None:
        if event == "span.finished":
            spans.append(record)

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
        run = Run(case, options, new_run_id(), keep if as_nagios else _print_event, issues)
    except (_Refused, RunRefused) as refused:
        return _cannot_run(str(refused), as_nagios)
    outcome = _execute(run)
    if outcome is None:
        return _cannot_run("The run did not end.", as_nagios)
    if not as_nagios:
        failure = ""
        if outcome.error_code is not None:
            failure = f" - {outcome.error_message} [{outcome.error_code}]"
        print(f"{options.testcase_name}: {outcome.exit}{failure}")
        if outcome.report_path is not None:
            print(f"Report: {outcome.report_path}")
    sent = target is None or _send(outcome, target, arguments.ca_file, as_nagios)
    if as_nagios:
        # Taken from the test case, not from the run: every run prints the same labels.
        stable = perf.stable_measures(flow.compile_testcase(case.logic), spec.descriptors())
        problem_after = None if sent else "The run was not sent to the server."
        print(nagios.line(options.testcase_name, outcome, spans, stable, problem_after))
        return nagios.state(outcome) if sent else _CANNOT_RUN
    return outcome.state if sent else _CANNOT_RUN


def _cannot_run(message: str, as_nagios: bool) -> int:
    """Tell why the run cannot start, also on the Nagios line when it is asked for."""
    print(message, file=sys.stderr)
    if as_nagios:
        print(nagios.unknown(message))
    return _CANNOT_RUN


def _send(outcome: Outcome, target: upload.Server, ca_file: Path | None, as_nagios: bool) -> bool:
    """Send the report of the run to the server; False, after a message, when it cannot."""
    if outcome.report_path is None:
        print(
            "The report file was not written, so the run was not sent to the server.",
            file=sys.stderr,
        )
        return False
    try:
        # The standard output of a Nagios check holds its line and nothing else.
        print(upload.push(outcome.report_path, target), file=sys.stderr if as_nagios else None)
    except upload.UploadFailed as failed:
        ca_option = f' --ca-file "{ca_file}"' if ca_file is not None else ""
        print(
            f"{failed}\nThe report file is kept. To send it later: alyvix report push "
            f'"{outcome.report_path}" --server {target.address} --tenant "{target.tenant}"'
            f"{ca_option}",
            file=sys.stderr,
        )
        return False
    return True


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
        print(f"{record['status']:<12} {took:>10}  {printable(record['name'])}")
    elif event == "log" and (record["source"] == "user" or record["level"] != "info"):
        # A line of the log can be a message of a page.
        message = printable(record["message"], keep="\n\t")
        print(f"{record['level']:<12} {'':>10}  {message}")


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
