# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix run` command: parameters, what it prints, and its exit code."""

import _thread
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from flows import START, document, function, graph, node

from alyvix import report, testcase
from alyvix.cli import main, nagios, upload
from alyvix.cli import run as run_command
from alyvix.perf import Stable
from alyvix.session import Outcome


def saved(tmp_path: Path, logic: dict[str, Any]) -> str:
    path = tmp_path / "example.alyvix"
    testcase.save(testcase.new(logic), path)
    return str(path)


def says(message: object, **more: Any) -> dict[str, Any]:
    """A test case that writes one line in its log."""
    return document(
        graph([START, node("say", "util.log", inputs={"message": message})], ["start.then -> say"]),
        **more,
    )


def measured(**limits: int) -> dict[str, Any]:
    """A test case with one measure, "Login", that takes about 30 milliseconds."""
    return document(
        graph(
            [START, node("wait", "flow.delay", inputs={"duration": 30})],
            ["start.then -> wait"],
            groups=[
                {
                    "id": "g1",
                    "name": "Login",
                    "nodes": ["wait"],
                    "measure": {"enabled": True, **limits},
                }
            ],
        )
    )


def lines(capsys: pytest.CaptureFixture[str]) -> list[list[str]]:
    """The printed lines, each as its words, without the line that names the report file."""
    return [
        line.split()
        for line in capsys.readouterr().out.splitlines()
        if not line.startswith("Report: ")
    ]


def test_a_run_prints_the_log_of_the_test_case_and_its_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", saved(tmp_path, says("hello there"))]) == 0
    assert lines(capsys) == [["info", "hello", "there"], ["example:", "ok"]]


@pytest.mark.parametrize(
    ("limits", "status", "code"),
    [({}, "ok", 0), ({"warning_ms": 1}, "warning", 1), ({"critical_ms": 1}, "critical", 2)],
)
def test_the_exit_code_is_the_state_of_the_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    limits: dict[str, int],
    status: str,
    code: int,
) -> None:
    assert main(["run", saved(tmp_path, measured(**limits))]) == code
    measure, last = lines(capsys)
    assert (measure[0], measure[2], measure[3]) == (status, "ms", "Login")
    # The clock of a wait is coarse on some systems.
    assert float(measure[1]) >= 10
    assert last == ["example:", status]


def test_a_group_in_a_group_is_a_measure_of_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logic = measured()
    groups = logic["graphs"]["main"]["groups"]
    groups[0]["parent"] = "g2"
    groups.append({"id": "g2", "name": "Page", "nodes": [], "measure": {"enabled": True}})
    assert main(["run", saved(tmp_path, logic)]) == 0
    # A measure is printed when it ends: the inner one first.
    assert [line[-1] for line in lines(capsys)] == ["Login", "Page", "ok"]

    groups[1]["parent"] = "g1"
    assert main(["run", saved(tmp_path, logic)]) == 3
    assert capsys.readouterr().out.splitlines()[-1] == "Problems found: 2."


def test_a_failure_of_the_test_case_is_printed_with_its_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logic = document(
        graph(
            [
                START,
                node("no", "flow.fail", inputs={"message": "It is not there.", "code": "gone"}),
            ],
            ["start.then -> no"],
        )
    )
    assert main(["run", saved(tmp_path, logic)]) == 3
    assert lines(capsys)[-1] == "example: failed - It is not there. [gone]".split()


def test_a_test_case_that_cannot_run_ends_with_the_code_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", str(tmp_path / "missing.alyvix")]) == 3
    assert capsys.readouterr().err == "The file does not exist.\n"
    broken = document(graph([START, node("say", "util.log")]))
    assert main(["run", saved(tmp_path, broken)]) == 3
    assert capsys.readouterr().out.splitlines() == [
        "main / say / message: The input 'message' has no value: write one in the node, or "
        "connect an edge, a variable or a parameter to it. [input_missing]",
        "Problems found: 1.",
    ]


PARAMETERS = [
    {"name": "greeting", "type": "string"},
    {"name": "times", "type": "integer", "default": 1},
]


def test_parameters_come_from_the_command_line_and_from_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    logic = says({"expr": "${greeting} x${times}"}, parameters=PARAMETERS)
    path = saved(tmp_path, logic)
    assert main(["run", path, "-p", "greeting=5", "--param", "times=3"]) == 0
    # A text parameter keeps its text; another type is read as JSON writes it.
    assert lines(capsys)[0] == ["info", "5", "x3"]

    values = tmp_path / "values.json"
    values.write_text(json.dumps({"greeting": "from the file", "times": 2}), encoding="utf-8")
    assert main(["run", path, "--params-file", str(values), "-p", "times=4"]) == 0
    # The command line wins over the file.
    assert lines(capsys)[0] == ["info", "from", "the", "file", "x4"]


def test_a_file_parameter_takes_a_path_and_the_test_case_gets_a_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    given = tmp_path / "notes with spaces.txt"
    given.write_text("from the machine", encoding="utf-8")
    logic = says({"param": "document"}, parameters=[{"name": "document", "type": "file"}])
    path = saved(tmp_path, logic)
    assert main(["run", path, "-p", f"document={given}"]) == 0
    line = capsys.readouterr().out.splitlines()[0]
    # The test case reads the path of a copy that the run keeps, not the path it was given.
    assert line.endswith("notes with spaces.txt") and str(given) not in line

    assert main(["run", path, "-p", f"document={tmp_path / 'missing.txt'}"]) == 3
    assert capsys.readouterr().err.startswith(
        "The file of the parameter 'document' does not exist."
    )
    values = tmp_path / "values.json"
    values.write_text(json.dumps({"document": 5}), encoding="utf-8")
    assert main(["run", path, "--params-file", str(values)]) == 3
    assert capsys.readouterr().err.startswith(
        "The parameter 'document' is a file: its value must be a path."
    )


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["-p", "greeting"], "A parameter is written as NAME=VALUE, not as: greeting"),
        (["-p", "greeting=hi", "-p", "times=many"], "The parameter 'times': "),
        (["-p", "greeting=hi", "-p", "other=1"], "The test case has no parameter named other."),
        ([], "The parameter 'greeting' has no value."),
        (["--params-file", "missing.json"], "The parameters file could not be read."),
    ],
)
def test_arguments_that_cannot_be_used_stop_the_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], message: str
) -> None:
    path = saved(tmp_path, says({"param": "greeting"}, parameters=PARAMETERS))
    assert main(["run", path, *arguments]) == 3
    captured = capsys.readouterr()
    assert captured.err.startswith(message)
    assert captured.out == ""


def test_a_parameters_file_must_be_a_json_object(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = saved(tmp_path, says("hello"))
    values = tmp_path / "values.json"
    values.write_text("{nope", encoding="utf-8")
    assert main(["run", path, "--params-file", str(values)]) == 3
    assert capsys.readouterr().err == "The parameters file is not valid JSON.\n"
    values.write_text("[1, 2]", encoding="utf-8")
    assert main(["run", path, "--params-file", str(values)]) == 3
    assert capsys.readouterr().err == (
        "The parameters file must hold one JSON object: the values by name.\n"
    )


SECRET = [{"name": "password", "type": "secret"}]


def test_a_secret_is_refused_on_the_command_line_and_taken_from_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = saved(tmp_path, says("hello", parameters=SECRET))
    assert main(["run", path, "-p", "password=not-a-real-password"]) == 3
    assert capsys.readouterr().err.startswith("The parameter 'password' is a secret: ")
    # Not at a terminal, and no value anywhere.
    assert main(["run", path]) == 3
    assert capsys.readouterr().err == "The parameter 'password' has no value.\n"

    values = tmp_path / "values.json"
    values.write_text(json.dumps({"password": "not-a-real-password"}), encoding="utf-8")
    assert main(["run", path, "--params-file", str(values)]) == 0
    out = capsys.readouterr().out
    assert "not-a-real-password" not in out
    written = report.read(Path(out.splitlines()[-1].removeprefix("Report: ")))
    assert written.run["arguments"] == {"password": "***"}
    values.write_text(json.dumps({"password": 1234}), encoding="utf-8")
    assert main(["run", path, "--params-file", str(values)]) == 3
    assert capsys.readouterr().err == (
        "The parameter 'password' is a secret: its value must be a text.\n"
    )


def test_a_secret_without_a_value_is_asked_at_the_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def answer(prompt: str) -> str:
        asked.append(prompt)
        return "not-a-real-password"

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", answer)
    assert main(["run", saved(tmp_path, says("hello", parameters=SECRET))]) == 0
    assert asked == ["Value of the secret parameter 'password': "]
    assert lines(capsys)[-1] == ["example:", "ok"]


def test_the_report_is_written_next_to_the_test_case_or_where_asked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = saved(tmp_path, says("hello"))
    assert main(["run", path]) == 0
    first = Path(capsys.readouterr().out.splitlines()[-1].removeprefix("Report: "))
    assert first.parent == tmp_path
    written = report.read(first)
    assert (written.run["testcase_name"], written.run["trigger"]) == ("example", "manual")
    assert (written.run["exit"], written.run["state"]) == ("ok", 0)

    folder = tmp_path / "reports" / "today"
    assert main(["run", path, "--output-dir", str(folder)]) == 0
    second = Path(capsys.readouterr().out.splitlines()[-1].removeprefix("Report: "))
    assert second.parent == folder
    assert second.is_file()


def test_a_report_that_cannot_be_written_is_told_without_the_details_of_the_program(
    tmp_path: Path,
) -> None:
    path = saved(tmp_path, says("hello"))
    # A file is where the folder of the reports should be.
    command = [sys.executable, "-m", "alyvix", "run", path, "--output-dir", path]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0
    assert done.stdout.splitlines()[-2:] == [
        f"{'error':<12} {'':>10}  The report file could not be written.",
        "example: ok",
    ]
    assert done.stderr == ""
    # The details are for who asks for them.
    done = subprocess.run(
        [*command, "--verbose"], capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == 0
    assert "the report file could not be written" in done.stderr


class _Interrupted:
    """A run that gets Ctrl+C while it runs, and ends when it is asked to stop."""

    def __init__(self, *_arguments: object) -> None:
        self.stopped = threading.Event()

    def execute(self) -> Outcome:
        _thread.interrupt_main()
        assert self.stopped.wait(30)
        return Outcome(UUID(int=1), "ok", 0, 1000, None, None, None)

    def request_stop(self) -> None:
        self.stopped.set()


def test_ctrl_c_asks_the_run_to_stop_and_waits_for_its_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_command, "Run", _Interrupted)
    assert main(["run", saved(tmp_path, says("hello"))]) == 0
    captured = capsys.readouterr()
    assert captured.err == "Stopping the run.\n"
    assert captured.out == "example: ok\n"


def always_reported(logic: dict[str, Any]) -> dict[str, Any]:
    """The test case, with the measure of each group of its main graph always reported."""
    for group in logic["graphs"]["main"]["groups"]:
        group["measure"]["always_reported"] = True
    return logic


def only_line(capsys: pytest.CaptureFixture[str]) -> str:
    """The one line of the standard output, after a check that the standard error is empty."""
    captured = capsys.readouterr()
    assert captured.err == ""
    (line,) = captured.out.splitlines()
    return line


@pytest.mark.parametrize(
    ("limits", "code", "line"),
    [
        ({}, 0, r"OK - example ended ok in [\d.]+ ms \| example=[\d.]+ms Login=[\d.]+ms"),
        (
            {"warning_ms": 1},
            1,
            r'WARNING - example ended warning: "Login" took [\d.]+ ms, over its warning limit '
            r"of 1 ms \| example=[\d.]+ms Login=[\d.]+ms;1",
        ),
        (
            {"critical_ms": 1},
            2,
            r'CRITICAL - example ended critical: "Login" took [\d.]+ ms, over its critical '
            r"limit of 1 ms \| example=[\d.]+ms Login=[\d.]+ms;;1",
        ),
    ],
)
def test_the_nagios_output_is_one_line_with_the_state_and_the_stable_measures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], limits: dict[str, int], code: int, line: str
) -> None:
    path = saved(tmp_path, always_reported(measured(**limits)))
    assert main(["run", path, "--output", "nagios"]) == code
    assert re.fullmatch(line, only_line(capsys))


def test_a_stable_measure_that_did_not_run_is_unknown_and_an_unmarked_one_is_never_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    stable = {"enabled": True, "always_reported": True}
    checkout = function(
        [
            {"id": "entry", "type": "flow.function_entry"},
            node("no", "flow.fail", inputs={"message": "It is not there.", "code": "gone"}),
        ],
        ["entry.then -> no"],
        name="Checkout",
        measure=stable,
    )
    logic = document(
        graph(
            [
                START,
                node("branch", "flow.if", inputs={"condition": False}),
                node("yes", "util.log", inputs={"message": "taken"}),
                node("no", "util.log", inputs={"message": "not taken"}),
                node("call", "flow.call_function", config={"function": "f"}),
                node("later", "util.log", inputs={"message": "after"}),
            ],
            [
                "start.then -> branch",
                "branch.true -> yes",
                "branch.false -> no",
                "no.then -> call",
                "call.then -> later",
            ],
            groups=[
                {"id": "g1", "name": "Taken", "nodes": ["yes"], "measure": stable},
                {"id": "g2", "name": "Quiet", "nodes": ["no"], "measure": {"enabled": True}},
                {"id": "g3", "name": "Later", "nodes": ["later"], "measure": stable},
            ],
        ),
        functions={"f": checkout},
    )
    path = saved(tmp_path, logic)
    expected = (
        r'CRITICAL - example failed at "Checkout call": It is not there\. \[gone\] '
        r"\| example=[\d.]+ms Taken=U 'Checkout call'=U Later=U"
    )
    # The same labels in the same order, whatever the run did.
    for _ in range(2):
        assert main(["run", path, "--output", "nagios"]) == 2
        assert re.fullmatch(expected, only_line(capsys))


def test_the_labels_are_quoted_when_needed_and_told_apart_when_they_repeat() -> None:
    stable = [
        Stable({"graph": "main", "group": "a"}, "Log in", None, 2000),
        Stable({"graph": "main", "group": "b"}, "it's = |odd\n", 1500.5, None),
        Stable({"graph": "main", "group": "c"}, "Log in", None, None),
        Stable({"graph": "main", "node": "n"}, "example", 1, 2),
    ]
    spans = [
        {
            "span_id": 2,
            "ref": {"graph": "main", "group": "a"},
            "name": "Log in",
            "status": "critical",
            "duration_us": 2_500_000,
            "critical_ms": 2000,
        },
        {
            "span_id": 3,
            "ref": {"graph": "main", "group": "c"},
            "name": "Log in",
            "status": "ok",
            "duration_us": 12_250,
        },
    ]
    outcome = Outcome(UUID(int=1), "critical", 2, 3_000_250, None, None, None)
    assert nagios.line("example", outcome, spans, stable) == (
        'CRITICAL - example ended critical: "Log in" took 2500 ms, over its critical limit of '
        "2000 ms | example=3000.25ms 'Log in'=2500ms;;2000 'it''s _  odd '=U;1500.5 "
        "'Log in (2)'=12.25ms 'example (2)'=U;1;2"
    )


def test_a_run_that_cannot_start_prints_one_unknown_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", str(tmp_path / "missing.alyvix"), "--output", "nagios"]) == 3
    captured = capsys.readouterr()
    assert captured.out == "UNKNOWN - The file does not exist.\n"
    assert captured.err == "The file does not exist.\n"

    broken = saved(tmp_path, document(graph([START, node("say", "util.log")])))
    assert main(["run", broken, "--output", "nagios"]) == 3
    captured = capsys.readouterr()
    assert captured.out == (
        "UNKNOWN - The test case cannot run: main / say / message: The input 'message' has no "
        "value: write one in the node, or connect an edge, a variable or a parameter to it. "
        "[input_missing]\n"
    )
    assert captured.err.splitlines()[-1] == "Problems found: 1."

    path = saved(tmp_path, says({"param": "greeting"}, parameters=PARAMETERS))
    assert main(["run", path, "--output", "nagios"]) == 3
    assert capsys.readouterr().out == "UNKNOWN - The parameter 'greeting' has no value.\n"
    assert main(["run", path, "--output", "nagios", "--server", "https://alyvix.example"]) == 3
    assert capsys.readouterr().out == (
        "UNKNOWN - --server and --tenant go together: give both, or neither\n"
    )


def test_a_run_that_was_not_sent_to_the_server_is_unknown_with_its_measures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(_file: Path, _target: upload.Server) -> str:
        raise upload.UploadFailed("The server could not be reached.")

    monkeypatch.setenv(upload.TOKEN_VARIABLE, "not-a-real-token")
    monkeypatch.setattr(upload, "push", refused)
    path = saved(tmp_path, always_reported(measured()))
    server = ["--server", "https://alyvix.example", "--tenant", "acme"]
    assert main(["run", path, "--output", "nagios", *server]) == 3
    captured = capsys.readouterr()
    assert re.fullmatch(
        r"UNKNOWN - example ended ok in [\d.]+ ms\. The run was not sent to the server\. "
        r"\| example=[\d.]+ms Login=[\d.]+ms\n",
        captured.out,
    )
    assert captured.err.startswith("The server could not be reached.\n")


def test_an_error_of_the_program_is_an_unknown_line_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_arguments: object) -> None:
        raise RuntimeError("a fault of the program")

    monkeypatch.setattr(run_command, "Run", broken)
    assert main(["run", saved(tmp_path, says("hello")), "--output", "nagios"]) == 3
    captured = capsys.readouterr()
    assert captured.out == (
        "UNKNOWN - Something went wrong inside Alyvix. Run the command again with --verbose to "
        "see the details.\n"
    )
    assert "a fault of the program" not in captured.err


def test_without_the_nagios_output_a_run_prints_what_it_always_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", saved(tmp_path, always_reported(measured()))]) == 0
    measure, last = lines(capsys)
    assert (measure[0], measure[2], measure[3]) == ("ok", "ms", "Login")
    assert last == ["example:", "ok"]
