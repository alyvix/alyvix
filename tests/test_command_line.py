# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""What every command of `alyvix` has: `--verbose`, and a safe message when the program
itself fails."""

from pathlib import Path

import pytest
from flows import START, document, graph
from specs import FIXTURES

from alyvix import flow, testcase
from alyvix.cli import main

REPORT = FIXTURES / "archives" / "portal_login_timeout.report.alyvix"


@pytest.fixture
def file(tmp_path: Path) -> str:
    path = tmp_path / "example.alyvix"
    testcase.save(testcase.new(document(graph([START]))), path)
    return str(path)


def test_an_error_of_the_program_gives_a_safe_message_and_its_details_to_the_log(
    file: str,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_arguments: object) -> list[flow.Issue]:
        raise RuntimeError("inner detail of the program")

    monkeypatch.setattr(flow, "check", broken)
    assert main(["validate", file]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "Something went wrong inside Alyvix. Run the command again with --verbose to see the "
        "details.\n"
    )
    assert "inner detail of the program" in caplog.text


def test_ctrl_c_ends_a_command_without_a_trace(
    file: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(*_arguments: object) -> list[flow.Issue]:
        raise KeyboardInterrupt

    monkeypatch.setattr(flow, "check", interrupted)
    assert main(["validate", file]) == 130
    assert capsys.readouterr().err == ""


def test_every_command_that_reads_a_file_takes_verbose(file: str) -> None:
    assert main(["validate", file, "--verbose"]) == 0
    assert main(["run", file, "--verbose"]) == 0
    assert main(["report", "show", str(REPORT), "--verbose"]) == 0


def test_a_text_of_a_file_cannot_drive_the_terminal() -> None:
    from alyvix.cli.terminal import printable

    assert printable("a\x1b[2Jb\nc\u009b") == "a?[2Jb?c?"
    assert printable("a\x1b\nb", keep="\n") == "a?\nb"
