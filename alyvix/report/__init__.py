# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Report files (`.report.alyvix`): write the report of a run, read one back.

A report is an archive of the native module, like a test case: it holds `run.json`, the lines
of the recorder (`spans.jsonl`, `flow.jsonl`, `values.jsonl`, `log.jsonl`), a copy of the
test case that ran (`testcase/`), and when the run has them its screenshots
(`screenshots/run.axs`) and its artifacts (`artifacts/`), so the run can be shown and
replayed without the original file. The
rules are in `alyvix/spec/archive.md` and `alyvix/spec/schemas/report.schema.json`.
"""

import getpass
import json
import socket
import sys
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal
from uuid import UUID

from jsonschema import Draft202012Validator

from alyvix import __version__, spec
from alyvix._native import Archive, ArchiveError, new_id
from alyvix.flow import RunResult
from alyvix.perf import Record, SpanRecorder
from alyvix.testcase import Testcase, put_documents, read_json, replace_file
from alyvix.testcase.migrations import archive_error

__all__ = [
    "ArchiveError",
    "NetworkLog",
    "Report",
    "Trigger",
    "network_log",
    "new_run_id",
    "read",
    "write",
]

type Trigger = Literal["manual", "schedule", "editor"]

SUFFIX: Final = ".report.alyvix"
RUN_ENTRY: Final = "run.json"
SPANS_ENTRY: Final = "spans.jsonl"
FLOW_ENTRY: Final = "flow.jsonl"
VALUES_ENTRY: Final = "values.jsonl"
LOG_ENTRY: Final = "log.jsonl"
ARTIFACTS: Final = "artifacts/"
SCREENSHOTS_ENTRY: Final = "screenshots/run.axs"
# The most that a report holds, counted before compression: what the Alyvix Server takes for
# the report of one run. A larger file would be refused there, and the whole run with it.
MAX_BYTES: Final = 64 * 1024 * 1024
# The lines of the run log for what is left out of the report: an artifact, by its file name,
# and the screenshots.
TOO_LARGE: Final = (
    "The file {} was left out of the report: with it the report would hold more than 64 MiB. "
    "To keep it, make the run shorter, or record it only when the run fails (settings of "
    "the test case)."
)
SCREENSHOTS_TOO_LARGE: Final = (
    "The screenshots of the run were left out of the report: with them the report would hold "
    "more than 64 MiB. To keep them, make the run shorter, or take screenshots only when a "
    "node fails (settings of the test case)."
)
# The most lines of one list of a report that the Alyvix Server takes; the values and the
# lines of the log count together there, so each gets half.
MAX_LINES: Final = 200_000
FIRST_ONLY: Final = (
    "The run has {} {}: the report holds the first {}, which is the most it can hold. "
    "The measures of the run are complete."
)
# Room in an archive for the headers of its entries and for the last lines of the log.
_SPARE_BYTES: Final = 1024 * 1024
# The lines of the recorder and the network log are read whole, and each line is checked: a
# real run stays far under this size.
_MAX_LINES_BYTES: Final = 64 * 1024 * 1024
# The characters that a file name cannot hold on Windows, Linux or macOS (alyvix/spec/archive.md).
_NOT_IN_FILE_NAME: Final = frozenset('/\\:*?"<>|')
NETWORK_LOG_ENTRY: Final = ARTIFACTS + "network.har"
# The most requests that `network_log` gives, and the longest address of one: a host shows
# them in a table, and the answer of a command must stay small.
MAX_REQUESTS: Final = 5000
MAX_URL_CHARACTERS: Final = 2048
# The parts of a request in a network log (HAR 1.2) that `network_log` reads. A request that
# does not have them is left out: the file of a report is not trusted.
_HAR_ENTRY: Final = Draft202012Validator(
    {
        "type": "object",
        "properties": {
            "startedDateTime": {"type": "string"},
            "time": {"type": "number"},
            "request": {
                "type": "object",
                "properties": {"method": {"type": "string"}, "url": {"type": "string"}},
                "required": ["method", "url"],
            },
            "response": {
                "type": "object",
                "properties": {
                    "status": {"type": "integer"},
                    "content": {
                        "type": "object",
                        "properties": {"mimeType": {"type": "string"}},
                    },
                    "_transferSize": {"type": "integer"},
                },
                "required": ["status"],
            },
            "timings": {"type": "object", "additionalProperties": {"type": "number"}},
        },
        "required": ["startedDateTime", "time", "request", "response"],
    }
)
_TIMINGS: Final = ("blocked", "dns", "connect", "ssl", "send", "wait", "receive")


@dataclass(frozen=True)
class Report:
    """A report file that was read. `run` is `run.json`; `spans`, `flow`, `values` and `logs`
    are the lines of `spans.jsonl`, `flow.jsonl`, `values.jsonl` and `log.jsonl`, empty for an
    entry that the file does not have. All follow `report.schema.json`."""

    archive: Archive
    run: Record
    spans: list[Record]
    flow: list[Record]
    values: list[Record]
    logs: list[Record]


@dataclass(frozen=True)
class NetworkLog:
    """The requests of the network log of a report, as rows of a table, in the order they
    began. `truncated` is True when the log has more than `MAX_REQUESTS`."""

    requests: list[Record]
    truncated: bool


def network_log(found: Report) -> NetworkLog | None:
    """The requests of `artifacts/network.har`, None when the report has no network log.

    Each row has `start_ms` (from the start of the run, on the clock of the machine: the
    measures of the run leave out the time when their clock stood still, a network log does
    not), `duration_ms`, `method`, `url` (cut at `MAX_URL_CHARACTERS`; the other texts are
    cut too), `status` (0 when no answer came), `mime_type` and `bytes` (the size on the
    network) when the log says them, and `timings`, the phases of the request in
    milliseconds. A request without these parts is left out. Raises `ArchiveError` when the
    file is not a network log.
    """
    data = found.archive.get(NETWORK_LOG_ENTRY)
    if data is None:
        return None
    try:
        entries = read_json(data, _MAX_LINES_BYTES)["log"]["entries"]
        if not isinstance(entries, list):
            raise TypeError("the entries are not a list")
        # The schema of the run takes any text here.
        started = datetime.fromisoformat(found.run["started_at"])
    except (ValueError, KeyError, TypeError) as err:
        raise archive_error(
            "invalid_entry", f'the entry "{NETWORK_LOG_ENTRY}" is not a network log'
        ) from err
    rows: list[Record] = []
    for entry in entries:
        if not _HAR_ENTRY.is_valid(entry):
            continue
        try:
            began = datetime.fromisoformat(entry["startedDateTime"])
        except ValueError:
            continue
        if began.tzinfo is None:
            continue
        response = entry["response"]
        row: Record = {
            "start_ms": round((began - started).total_seconds() * 1000, 3),
            "duration_ms": max(0.0, entry["time"]),
            "method": entry["request"]["method"][:16],
            "url": entry["request"]["url"][:MAX_URL_CHARACTERS],
            "status": max(0, response["status"]),
            # A phase that does not apply is -1 in the log.
            "timings": {
                name: value
                for name, value in entry.get("timings", {}).items()
                if name in _TIMINGS and value >= 0
            },
        }
        mime_type = response.get("content", {}).get("mimeType", "")
        if mime_type:
            row["mime_type"] = mime_type[:255]
        if response.get("_transferSize", -1) >= 0:
            row["bytes"] = response["_transferSize"]
        rows.append(row)
    rows.sort(key=lambda row: row["start_ms"])
    return NetworkLog(rows[:MAX_REQUESTS], len(rows) > MAX_REQUESTS)


def new_run_id() -> UUID:
    """A new identifier for a run, a UUID version 7. It is made before the run starts, so a
    host can be told it at once; `write` stores it in the manifest of the report."""
    return UUID(new_id())


def _run_text(run: Record) -> bytes:
    return (json.dumps(run, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def write(
    testcase: Testcase,
    recorder: SpanRecorder,
    result: RunResult,
    *,
    run_id: UUID,
    name: str,
    trigger: Trigger,
    arguments: Mapping[str, object],
    secrets: Iterable[str],
    browser: Mapping[str, Any] | None,
    folder: Path,
    screenshots: bytes | None = None,
    artifacts: Mapping[str, bytes] | None = None,
    video_starts: Mapping[str, int] | None = None,
) -> Path:
    """Write the report of a finished run into `folder` and give the path of the file.

    `testcase` is the test case that ran, with the documents it ran with. `name` is the name of
    the test case, from 1 to 100 characters. `arguments` are the values of the parameters as
    JSON gives them; `secrets`
    are the names of the secret parameters that were given (the mapping of the secrets can be
    passed: only its names are read), and each is written as `***`. `browser` is what
    `WebSession.info()` says. `screenshots` is the screenshot store of the run, whose frames the
    spans name. `artifacts` are the files of `artifacts/` by name (`video.webm`, `network.har`,
    `diagnostic.zip`); one that would make the report hold more than `MAX_BYTES` is left out,
    and so are the screenshots when they alone do that; a warning in the log of the run says
    so each time. The steps, the values and the lines of the log that a reader of the report
    does not take (`MAX_LINES`) are left out from the end, with a warning too.
    `video_starts` says when each video of
    `artifacts` began, by file name: microseconds from the start of the run, on the clock of
    the machine. `run.json` names the videos that the file holds with their starts, so that a
    viewer shows a video in step with the run. The file is named from the start of the run
    in the local time of the host, and it is either written whole or not at all.
    """
    runs = [span for span in recorder.spans if span["kind"] == "run"]
    if not runs:
        raise ValueError("the recorder holds no finished run")
    started = recorder.started_at.astimezone()
    offset = started.utcoffset() or timedelta()
    run: Record = {
        "testcase_name": name,
        "hostname": socket.gethostname(),
        **_user(),
        "runtime_version": __version__,
        "platform": _platform(),
        "trigger": trigger,
        "arguments": dict(arguments) | dict.fromkeys(secrets, "***"),
        "started_at": recorder.started_at.astimezone(UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "utc_offset_minutes": round(offset.total_seconds() / 60),
        "duration_us": runs[0]["duration_us"],
        "exit": recorder.exit,
        "state": recorder.state,
    }
    if result.error_code is not None:
        run["error_code"] = result.error_code
    if result.error_message is not None:
        run["error_message"] = result.error_message
    if browser is not None:
        run["browser"] = dict(browser)
    if video_starts:
        run["videos"] = [{"file": file, "start_us": at} for file, at in video_starts.items()]
    error = next(iter(_validator("run").iter_errors(run)), None)
    if error is not None:
        raise ValueError(f"run.json does not follow its schema: {error.message}")

    archive = Archive.new_report(testcase.archive, str(run_id))
    put_documents(testcase, archive, "testcase/")
    archive.insert(RUN_ENTRY, _run_text(run))
    archive.insert(SPANS_ENTRY, _lines(recorder.spans))
    # The lines of the run; the warnings that are added from here on come after them.
    of_the_run = len(recorder.logs)
    archive.insert(FLOW_ENTRY, _first(recorder, recorder.flow, MAX_LINES, "steps"))
    archive.insert(VALUES_ENTRY, _first(recorder, recorder.values, MAX_LINES // 2, "values"))
    log = _first(recorder, recorder.logs[:of_the_run], MAX_LINES // 2, "lines of the log")
    # What the entries take in the file: they are text, which the file packs to a fraction of
    # its size. The screenshots and the artifacts are counted whole.
    used = _SPARE_BYTES + _packed(log)
    used += sum(_packed(archive.get(path) or b"") for path in archive.paths())
    if screenshots is not None and used + len(screenshots) > MAX_BYTES:
        # The run keeps its steps and its measures; no span names a picture that is not there.
        recorder.runtime_log("warning", SCREENSHOTS_TOO_LARGE)
        spans = [
            {key: value for key, value in span.items() if key != "screenshots"}
            for span in recorder.spans
        ]
        archive.insert(SPANS_ENTRY, _lines(spans))
    elif screenshots is not None:
        archive.insert(SCREENSHOTS_ENTRY, screenshots)
        used += len(screenshots)
    stored: list[str] = []
    for file_name, data in (artifacts or {}).items():
        if used + len(data) > MAX_BYTES:
            recorder.runtime_log("warning", TOO_LARGE.format(file_name))
            continue
        archive.insert(ARTIFACTS + file_name, data)
        used += len(data)
        stored.append(file_name)
    if any(video["file"] not in stored for video in run.get("videos", ())):
        # A video that the file does not hold is not named either.
        run["videos"] = [video for video in run["videos"] if video["file"] in stored]
        if not run["videos"]:
            del run["videos"]
        archive.insert(RUN_ENTRY, _run_text(run))
    archive.insert(LOG_ENTRY, log + _lines(recorder.logs[of_the_run:]))
    archive.seal()
    stamp = f"{started:%Y%m%d_%H%M%S}_{started.microsecond // 1000:03d}_UTC{started:%z}"
    path = folder / f"{_file_name(name)}_{stamp}{SUFFIX}"
    replace_file(path, archive.to_bytes())
    return path


def _file_name(name: str) -> str:
    """The name of a test case as the start of a file name: a character that a file name
    cannot hold on some system becomes `_`. `run.json` keeps the true name."""
    return "".join(
        "_" if not character.isprintable() or character in _NOT_IN_FILE_NAME else character
        for character in name
    )


def read(path: Path) -> Report:
    """Read a report file. `ArchiveError` says why a file is refused: the native module checks
    the archive, and `run.json` and every line of the recorder are checked against their
    schema here."""
    with path.open("rb") as file:
        # One byte over the limit is enough for the native reader to refuse the file.
        data = file.read(Archive.MAX_BYTES + 1)
    archive = Archive.read(data)
    if archive.kind != "report":
        raise archive_error("not_a_report", "this file is a test case, not a report")
    run = _checked(f'the entry "{RUN_ENTRY}"', "run", _entry(archive, RUN_ENTRY))
    return Report(
        archive,
        run,
        _checked_lines(SPANS_ENTRY, "span", _entry(archive, SPANS_ENTRY)),
        _checked_lines(FLOW_ENTRY, "step", archive.get(FLOW_ENTRY) or b""),
        _checked_lines(VALUES_ENTRY, "value", archive.get(VALUES_ENTRY) or b""),
        _checked_lines(LOG_ENTRY, "log", archive.get(LOG_ENTRY) or b""),
    )


def _checked_lines(entry: str, definition: str, data: bytes) -> list[Record]:
    """The lines of a JSON Lines entry, each checked against its definition in the schema."""
    if len(data) > _MAX_LINES_BYTES:
        raise archive_error(
            "invalid_entry",
            f'the entry "{entry}" is larger than {_MAX_LINES_BYTES // (1024 * 1024)} MiB',
        )
    return [
        _checked(f'line {number} of the entry "{entry}"', definition, line)
        for number, line in enumerate(data.split(b"\n"), start=1)
        if line.strip()
    ]


def _platform() -> Literal["windows", "linux", "macos"]:
    if sys.platform == "win32":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _user() -> dict[str, str]:
    """`user` of `run.json`: the account that runs the program. Empty when the system does
    not say, because the member is optional."""
    try:
        return {"user": getpass.getuser()}
    # Python 3.12 raises ImportError on Windows when the variables are not set, 3.13 OSError;
    # KeyError comes from the user database on the other systems.
    except (ImportError, KeyError, OSError):
        return {}


def _lines(records: Sequence[Record]) -> bytes:
    """The lines of a JSON Lines entry."""
    return "".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        for record in records
    ).encode()


def _first(recorder: SpanRecorder, records: Sequence[Record], most: int, what: str) -> bytes:
    """The lines of an entry that a reader of the report takes: at most `most` of them and
    `_MAX_LINES_BYTES` of text. The rest is left out from the end, and the log of the run says
    so."""
    text = _lines(records[:most])
    if len(text) > _MAX_LINES_BYTES:
        text = text[: text.rfind(b"\n", 0, _MAX_LINES_BYTES) + 1]
    # A line of JSON holds no line end of its own.
    kept = text.count(b"\n")
    if kept < len(records):
        recorder.runtime_log("warning", FIRST_ONLY.format(len(records), what, kept))
    return text


def _packed(text: bytes) -> int:
    """About the bytes that a text entry takes in the file, which stores it deflated."""
    return len(zlib.compress(text, 6))


def _validator(definition: str) -> Draft202012Validator:
    return spec.validator_for(f"report.schema.json#/$defs/{definition}")


def _entry(archive: Archive, path: str) -> bytes:
    data = archive.get(path)
    if data is None:
        raise archive_error("missing_entry", f'the entry "{path}" is missing')
    return data


def _checked(place: str, definition: str, data: bytes) -> Record:
    """A JSON object of the report, which must follow its definition in the schema."""
    try:
        document = read_json(data)
    except ValueError as err:
        raise archive_error("invalid_entry", f"{place} is not valid JSON") from err
    if not isinstance(document, dict) or not _validator(definition).is_valid(document):
        raise archive_error("invalid_entry", f"{place} does not follow the report format")
    return document
