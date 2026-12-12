# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The `alyvix run` command: parameters, what it prints, and its exit code."""

import _thread
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from flows import START, document, graph, node

from alyvix import report, testcase
from alyvix.cli import main
from alyvix.cli import run as run_command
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
