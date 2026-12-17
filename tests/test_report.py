# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix.report`: the report file of a run, and `alyvix report show`."""

import itertools
import json
import re
from pathlib import Path
from typing import Any

import pytest
from flows import START, graph, node
from specs import FIXTURES, load_json, validator_for

from alyvix import flow, nodes, perf, report, spec, testcase
from alyvix._native import Archive, ArchiveError
from alyvix.cli import main
from alyvix.cli import report as report_command

FIXTURE = FIXTURES / "archives" / "portal_login_timeout.report.alyvix"
# The value of the secret parameter: no entry of a report may hold it.
HIDDEN = "do-not-store-7f3a"
BROWSER = {
    "engine": "chromium",
    "version": "143.0.7499.4",
    "headless": True,
    "viewport": {"width": 1280, "height": 800},
    "device_scale_factor": 1,
}
# The schema of every entry a written report holds.
SCHEMAS = {
    "manifest.json": "manifest.schema.json#/$defs/report",
    "run.json": "report.schema.json#/$defs/run",
    "spans.jsonl": "report.schema.json#/$defs/span",
    "flow.jsonl": "report.schema.json#/$defs/step",
    "values.jsonl": "report.schema.json#/$defs/value",
    "log.jsonl": "report.schema.json#/$defs/log",
    "testcase/manifest.json": "manifest.schema.json#/$defs/testcase",
    "testcase/testcase.json": "testcase.schema.json",
}


def checkout() -> dict[str, Any]:
    """A test case with a group, a custom measure, a secret output and a failure at the end."""
    logic: dict[str, Any] = load_json(FIXTURES / "testcases" / "minimal" / "testcase.json")
    ids = ["start", "begin", "secret", "orders", "say", "end", "fail"]
    logic["parameters"] = [
        {"name": "base_url", "type": "string", "default": "https://example.com"},
        {"name": "password", "type": "secret"},
    ]
    logic["graphs"]["main"] = graph(
        [
            START,
            node("begin", "perf.scope_begin", measure={"enabled": True, "name": "Checkout"}),
            node(
                "secret",
                "util.set_output",
                inputs={"name": "token", "value": {"param": "password"}},
            ),
            node("orders", "util.set_output", inputs={"name": "orders", "value": 3}),
            node("say", "util.log", inputs={"message": "Orders counted."}),
            node("end", "perf.scope_end", config={"scope": "begin"}),
            node("fail", "flow.fail", inputs={"message": "The basket is empty.", "code": "empty"}),
        ],
        [f"{a}.then -> {b}" for a, b in itertools.pairwise(ids)],
        groups=[
            {"id": "g1", "name": "Basket", "nodes": ["say", "end"], "measure": {"enabled": True}}
        ],
    )
    return logic


def run_and_write(
    folder: Path,
    name: str = "checkout",
    artifacts: dict[str, bytes] | None = None,
    video_starts: dict[str, int] | None = None,
    screenshots: bytes | None = None,
) -> tuple[Path, perf.SpanRecorder, testcase.Testcase]:
    case = testcase.new(checkout())
    program = flow.compile_testcase(case.logic)
    descriptors = spec.descriptors()
    recorder = perf.SpanRecorder(program, descriptors, name="checkout")
    secrets = {"password": HIDDEN}
    result = flow.Interpreter(
        program,
        descriptors,
        nodes.builtin(),
        arguments={"base_url": "https://shop.example.com"},
        secrets=secrets,
        observer=recorder,
        services={perf.SpanRecorder: recorder},
    ).run()
    if screenshots is not None:
        # As the recorder does for a picture taken after a node.
        recorder.spans[1]["screenshots"] = {"on_success": 0}
    path = report.write(
        case,
        recorder,
        result,
        run_id=report.new_run_id(),
        name=name,
        trigger="manual",
        arguments={"base_url": "https://shop.example.com"},
        secrets=secrets,
        browser=BROWSER,
        folder=folder,
        screenshots=screenshots,
        artifacts=artifacts,
        video_starts=video_starts,
    )
    return path, recorder, case


def test_a_run_with_measures_gives_a_report_that_follows_the_format(tmp_path: Path) -> None:
    path, recorder, case = run_and_write(tmp_path)
    named = re.fullmatch(
        r"checkout_\d{8}_\d{6}_\d{3}_UTC([+-])(\d\d)(\d\d)\.report\.alyvix", path.name
    )
    assert named is not None
    # Written in one step: no temporary file is left next to it.
    assert list(tmp_path.iterdir()) == [path]

    archive = Archive.read(path.read_bytes())
    assert archive.kind == "report"
    archive.verify()
    for entry, reference in SCHEMAS.items():
        data = archive.get(entry)
        assert data is not None, entry
        documents = (
            [json.loads(line) for line in data.splitlines()]
            if entry.endswith(".jsonl")
            else [json.loads(data)]
        )
        assert documents, entry
        for document in documents:
            validator_for(reference).validate(document)
    for entry in archive.paths():
        assert HIDDEN.encode() not in (archive.get(entry) or b""), entry

    run = json.loads(archive.get("run.json") or b"")
    assert run["arguments"] == {"base_url": "https://shop.example.com", "password": "***"}
    assert (run["testcase_name"], run["trigger"], run["browser"]) == ("checkout", "manual", BROWSER)
    assert (run["exit"], run["state"], run["error_code"]) == ("failed", 3, "empty")
    assert run["error_message"] == "The basket is empty."
    sign, hours, minutes = named.groups()
    offset = (int(hours) * 60 + int(minutes)) * (-1 if sign == "-" else 1)
    assert run["utc_offset_minutes"] == offset
    assert run["duration_us"] == recorder.spans[0]["duration_us"]

    manifest = json.loads(archive.get("manifest.json") or b"")
    assert manifest["testcase_id"] == str(case.manifest.testcase_id)
    assert json.loads(archive.get("testcase/testcase.json") or b"") == case.logic
    names = {span["name"]: span["status"] for span in recorder.spans}
    assert names["Checkout"] == names["Basket"] == "ok"
    assert {"name": "token", "type": "secret", "value": "***"}.items() <= recorder.values[0].items()

    found = report.read(path)
    assert found.run == run
    assert found.spans == recorder.spans
    assert found.flow == recorder.flow
    assert (found.values, found.logs) == (recorder.values, recorder.logs)


def test_an_artifact_too_large_for_the_report_file_is_left_out_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report, "MAX_BYTES", report._SPARE_BYTES + 100_000)
    artifacts = {"network.har": b"{}", "video.webm": bytes(200_000), "video-2.webm": b"small"}
    starts = {"video.webm": 1_500_000, "video-2.webm": 4_000_000}
    path, recorder, _ = run_and_write(tmp_path, artifacts=artifacts, video_starts=starts)
    found = report.read(path)
    archive = found.archive
    archive.verify()
    assert archive.get("artifacts/network.har") == b"{}"
    assert "artifacts/video.webm" not in archive.paths()
    # The run names the videos that the file holds, with their starts, and no other.
    assert found.run["videos"] == [{"file": "video-2.webm", "start_us": 4_000_000}]
    warning = report.TOO_LARGE.format("video.webm")
    assert recorder.logs[-1]["message"] == warning
    assert warning in (archive.get("log.jsonl") or b"").decode()


def test_screenshots_too_many_for_the_report_file_are_left_out_and_the_run_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report, "MAX_BYTES", report._SPARE_BYTES + 100_000)
    path, recorder, _ = run_and_write(tmp_path, screenshots=bytes(200_000))
    found = report.read(path)
    found.archive.verify()
    assert "screenshots/run.axs" not in found.archive.paths()
    # No span names a picture that the file does not hold; nothing else of the run is lost.
    assert "screenshots" in recorder.spans[1]
    assert all("screenshots" not in span for span in found.spans)
    without = [{k: v for k, v in span.items() if k != "screenshots"} for span in recorder.spans]
    assert found.spans == without
    assert recorder.logs[-1]["message"] == report.SCREENSHOTS_TOO_LARGE


def test_lines_that_a_reader_does_not_take_are_left_out_from_the_end_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report, "MAX_LINES", 4)
    path, recorder, _ = run_and_write(tmp_path)
    steps = len(recorder.flow)
    assert steps > 4
    found = report.read(path)
    found.archive.verify()
    assert found.flow == recorder.flow[:4]
    # The spans, which are the measures, are all there.
    assert found.spans == recorder.spans
    warning = report.FIRST_ONLY.format(steps, "steps", 4)
    assert warning in [line["message"] for line in found.logs]


def test_lines_of_more_text_than_a_reader_takes_are_left_out_from_the_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "whole").mkdir()
    whole = run_and_write(tmp_path / "whole")[1]
    two = len(report._lines(whole.flow[:2]))
    (tmp_path / "cut").mkdir()
    # Only for the write: the same number is the most that `report.read` takes.
    with monkeypatch.context() as smaller:
        smaller.setattr(report, "_MAX_LINES_BYTES", two + 5)
        path, recorder, _ = run_and_write(tmp_path / "cut")
    assert len(report.read(path).flow) == 2
    assert recorder.logs[-1]["message"].startswith(f"The run has {len(recorder.flow)} steps")


def test_a_report_holds_what_the_server_takes_for_one_run() -> None:
    # The same number as REPORT_MAX_BYTES of the Alyvix Server.
    assert report.MAX_BYTES == 64 * 1024 * 1024
    # MAX_LINES of the reader of the Alyvix Server.
    assert report.MAX_LINES == 200_000


def test_a_run_identifier_is_a_new_uuid_version_7() -> None:
    first, second = report.new_run_id(), report.new_run_id()
    assert first.version == second.version == 7
    assert first != second


def test_report_show_prints_the_summary_of_the_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", "show", str(FIXTURE)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Test case: portal_login",
        "Started:   2026-12-03T08:20:00.000Z (time zone of the host: UTC+01:00)",
        "Duration:  10.412 s",
        "Exit:      failed (state 3)",
        "Failure:   The page did not finish loading within 10 seconds. [web_timeout]",
        "Measures:",
        "  main               failed           10004.0 ms",
        "    Login            failed           10001.0 ms",
        "      open_login     timed_out        10000.0 ms  [web_timeout]",
        "      fill Password  not_executed",
        "  fail               ok                   1.0 ms",
        "  exit               ok                   1.0 ms",
    ]


def test_report_show_prints_the_summary_of_a_written_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path, _, _ = run_and_write(tmp_path)
    assert main(["report", "show", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Test case: checkout\n" in out
    assert "Exit:      failed (state 3)\n" in out
    assert "Failure:   The basket is empty. [empty]\n" in out
    assert re.search(r"^  main +failed .* ms$", out, re.MULTILINE)
    assert re.search(r"^    Checkout +ok .* ms$", out, re.MULTILINE)
    assert re.search(r"^    Basket +ok .* ms$", out, re.MULTILINE)


def changed_fixture(folder: Path, entry: str, data: bytes) -> Path:
    archive = Archive.read(FIXTURE.read_bytes())
    archive.insert(entry, data)
    path = folder / "changed.report.alyvix"
    path.write_bytes(archive.to_bytes())
    return path


def test_report_show_cannot_be_driven_by_the_text_of_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    span: dict[str, Any] = {
        "span_id": 1,
        "parent_span_id": None,
        "kind": "run",
        "ref": {},
        "name": "run",
    }
    inner = span | {"span_id": 2, "parent_span_id": 1, "kind": "node", "name": "a\x1b[2Jb"}
    lines = [line | {"iteration": [], "status": "not_executed"} for line in (span, inner)]
    text = "".join(json.dumps(line) + "\n" for line in lines)
    path = changed_fixture(tmp_path, "spans.jsonl", text.encode())
    assert main(["report", "show", str(path)]) == 0
    assert "  a?[2Jb  not_executed\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("entry", "data", "message"),
    [
        ("run.json", b'{"testcase_name": "x"}', '"run.json" does not follow the report format'),
        ("spans.jsonl", b"{}\n", 'line 1 of the entry "spans.jsonl" does not follow'),
        ("spans.jsonl", b'{"span_id": NaN}\n', 'line 1 of the entry "spans.jsonl" is not valid'),
    ],
)
def test_report_show_refuses_a_report_that_breaks_the_schema(
    entry: str, data: bytes, message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = changed_fixture(tmp_path, entry, data)
    assert main(["report", "show", str(path)]) == 2
    assert message in capsys.readouterr().err


def test_report_show_refuses_what_is_not_a_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", "show", str(FIXTURES / "archives" / "minimal.alyvix")]) == 2
    assert capsys.readouterr().err == (
        "The file cannot be used: this file is a test case, not a report.\n"
    )
    assert main(["report", "show", str(tmp_path / "missing.report.alyvix")]) == 2
    assert capsys.readouterr().err == "The file does not exist.\n"


def test_a_report_is_made_only_of_a_test_case(tmp_path: Path) -> None:
    fixture = Archive.read(FIXTURE.read_bytes())
    with pytest.raises(ArchiveError) as raised:
        Archive.new_report(fixture, str(report.new_run_id()))
    assert raised.value.kind == "not_a_testcase"


@pytest.mark.parametrize(
    ("name", "start"),
    [
        ("../outside", ".._outside_"),
        ("Login: portal?", "Login_ portal__"),
        ("tab\there", "tab_here_"),
    ],
)
def test_the_file_of_a_report_is_named_without_the_characters_a_file_name_cannot_hold(
    name: str, start: str, tmp_path: Path
) -> None:
    path, _, _ = run_and_write(tmp_path, name)
    # The file is in the folder it was asked for, whatever the name says.
    assert path.parent == tmp_path
    assert path.name.startswith(start + "2")
    assert report.read(path).run["testcase_name"] == name


def test_a_report_needs_a_name_for_the_test_case(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"run\.json does not follow its schema"):
        run_and_write(tmp_path, "")
    assert list(tmp_path.iterdir()) == []


def test_report_show_keeps_the_rows_of_spans_nested_without_end_short() -> None:
    spans: list[dict[str, Any]] = [
        {
            "span_id": number,
            "parent_span_id": number - 1 if number else None,
            "kind": "measure",
            "name": "step",
            "status": "passed",
        }
        for number in range(5000)
    ]
    rows = report_command._measures(spans)
    assert len(rows) == 5000
    assert max(len(name) for name, _ in rows) == 2 * 40 + len("step")


def test_the_lines_of_a_report_over_the_limit_are_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(report, "_MAX_LINES_BYTES", 10)
    with pytest.raises(ArchiveError, match="is larger than"):
        report._checked_lines("spans.jsonl", "span", b"{}\n" * 4)
