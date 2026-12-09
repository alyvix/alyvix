# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""One run of a test case: what the `alyvix run` command and the `run` command of a session
both do. The test case is validated and compiled, then the interpreter runs it with the
recorder of the measures and a browser session. When a node needs the browser, it starts as
the run starts, before the first graph, and its start is in no measure. The browser is closed
when the run is over,
and the report file is written when a folder for it was given. Only then does the run take
screenshots and record the artifacts that the settings of the test case ask for: a video, the
network log and a diagnostic trace, recorded by the browser into a temporary folder of the run
and copied into the report when the policy and the end of the run ask for them.

The texts of the secrets of a run are masked in everything that leaves it: the recorder masks
its lines and events, the run masks the failure it gives back, and the technical log of the
process masks them in every record from the start of the run on. A network log and the
texts of a diagnostic trace are masked before they are stored. The pictures of a video or of
a trace cannot be changed afterwards: a field that gets a secret shows dots in place of its
text, and the video and the trace are left out of a run whose page was seen to show a secret
in clear.

A run of a session can wait after one node (`until`): its browser stays as that node left it,
and the host records there what the user does next. The wait is in no measure.
"""

import io
import json
import logging
import queue
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, cast
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from alyvix import flow, nodes, perf, report, spec, web
from alyvix._native import Archive, Picture, StoreError, StoreWriter
from alyvix.flow.values import MASK
from alyvix.nodes.code import CodeFiles
from alyvix.report import new_run_id
from alyvix.session.live import LiveBrowser
from alyvix.testcase import TEMPLATE_FOLDER, Testcase

__all__ = ["CAPABILITIES", "Outcome", "Run", "RunOptions", "RunRefused", "new_run_id"]

_LOG: Final = logging.getLogger(__name__)
# What this process can give to the nodes of a test case.
CAPABILITIES: Final = ("browser", "network", "filesystem")
# The longest wait for a screenshot of the run.
_SCREENSHOT_TIMEOUT_MS: Final = 5_000
# The videos of a run that a report file holds: `video.webm`, `video-2.webm`, ...
_MAX_VIDEOS: Final = 99
# How long a run that waits after a node looks for a request before the inspector gets a turn.
_HOLD_SLICE_S: Final = 0.05
# Why a recording with pictures of the pages is not stored; `{}` is its name.
_REVEALED: Final = (
    "The {} of the run is not stored: a page showed a secret or sensitive value in clear."
)
# Where the archive of a test case keeps the files that steps send to a page.
_FILES: Final = "assets/files/"
# The headers of a network log that carry credentials: their values are never stored.
_CREDENTIAL_HEADERS: Final = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie"}
)


class RunRefused(Exception):
    """The run cannot start: nothing was executed. `message` is safe to show to a user."""

    def __init__(self, code: str, message: str, problems: Sequence[flow.Issue] = ()) -> None:
        super().__init__(message)
        # testcase_invalid, capability_missing, arguments_invalid, file_not_found or
        # file_not_readable.
        self.code = code
        self.message = message
        self.problems = tuple(problems)


@dataclass(frozen=True)
class RunOptions:
    # The name of the test case in the report: the file name without extension, or the name
    # the server stores.
    testcase_name: str
    trigger: report.Trigger = "manual"
    # The values of the parameters as JSON gives them; the secret ones apart.
    arguments: Mapping[str, object] = field(default_factory=dict)
    secrets: Mapping[str, str] = field(default_factory=dict)
    # The files of the file parameters, as paths of this machine. The run works on a copy.
    files: Mapping[str, Path] = field(default_factory=dict)
    # True: the browser shows its window.
    headed: bool = False
    # Where the report file is written; None: no report file, and so no screenshot and no
    # artifact.
    report_dir: Path | None = None
    # False: no screenshot of the run, no video and no diagnostic trace (they hold pictures of
    # the page), whatever the test case says. A server sets it from its global setting.
    store_screenshots: bool = True
    # The run waits after this node, given as (graph, node), until it is asked to end. Only a
    # run that sends its events to a host waits.
    until: tuple[str, str] | None = None


@dataclass(frozen=True)
class Outcome:
    """How a run ended."""

    run_id: UUID
    # ok, warning, critical or failed, and the same as a state from 0 to 3.
    exit: str
    state: int
    duration_us: int
    error_code: str | None
    error_message: str | None
    report_path: Path | None


class Run:
    """A run that is ready to start. `execute` runs it on the thread that calls it; the
    requests to end it may come from another thread."""

    def __init__(
        self, case: Testcase, options: RunOptions, run_id: UUID, emit: perf.Emit | None = None
    ) -> None:
        """`emit` gets the events of the run when they happen: `run.started` first, then
        those of the recorder. Raises `RunRefused`."""
        code = case.code
        problems = flow.check(case.logic, code, case.templates)
        if problems:
            raise RunRefused(
                "testcase_invalid", "The test case has problems and cannot run.", problems
            )
        descriptors = spec.descriptors()
        needed = set(flow.capabilities(case.logic, descriptors))
        missing = sorted(needed - set(CAPABILITIES))
        if missing:
            raise RunRefused(
                "capability_missing",
                f"This machine cannot give what the test case needs: {', '.join(missing)}.",
            )
        self.run_id = run_id
        self._needs_browser = "browser" in needed
        self._case = case
        self._options = options
        self._emit = emit
        self._announced = False
        try:
            program = flow.compile_testcase(case.logic)
        except flow.ProgramError as error:
            raise RunRefused("testcase_invalid", error.message) from None
        if options.until is not None:
            graph_id, node_id = options.until
            graph = program.events.get(graph_id) or program.functions.get(graph_id)
            if graph is None or node_id not in graph.nodes:
                raise RunRefused("not_found", "The node to run up to is not in the test case.")
        # What the host asks a run that waits to do on its thread; None ends the wait.
        self._work: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        # The document follows its schema: it was checked above.
        settings: Any = case.logic["settings"]
        self._policies: Mapping[str, str] = settings["artifacts"]
        pictures = options.report_dir is not None and options.store_screenshots
        self._screenshots = StoreWriter() if pictures else None
        self._frames = 0
        self._recorder = perf.SpanRecorder(
            program,
            descriptors,
            name=options.testcase_name,
            emit=self._forward,
            secrets=options.secrets.values(),
            camera=self._screenshot if pictures else None,
            prepare=self._warm_up if self._needs_browser else None,
            hold=None if options.until is None or emit is None else self._hold,
        )
        archive = case.archive
        definitions = case.definitions
        self._session = web.WebSession(
            web.BrowserSettings.of_testcase(
                settings["browser"], headless=not options.headed, secrets=options.secrets
            ),
            log=self._recorder.runtime_log,
            private=options.secrets.values(),
            assets=lambda name: archive.get(_FILES + name),
            templates=lambda name: archive.get(TEMPLATE_FOLDER + name),
            definitions=definitions.get,
        )
        try:
            self._interpreter = flow.Interpreter(
                program,
                descriptors,
                nodes.builtin(),
                arguments=options.arguments,
                secrets=options.secrets,
                files=self._copied_files(program),
                observer=self._recorder,
                services={
                    perf.SpanRecorder: self._recorder,
                    web.WebSession: self._session,
                    CodeFiles: CodeFiles(
                        code, declared_from_code=settings["measures"]["declared_from_code"]
                    ),
                },
            )
        except (flow.ProgramError, RunRefused) as error:
            # The copies of the files go away with the working folder of the session.
            self._session.close()
            if isinstance(error, RunRefused):
                raise
            raise RunRefused("arguments_invalid", error.message) from None
        mask = self._recorder.mask
        # What the host does in the browser of the run while the run waits; its events and
        # its answers have the secrets of the run masked.
        self.live: Final = LiveBrowser(
            self._session,
            emit or (lambda _event, _params: None),
            lambda told: cast("dict[str, Any]", _masked_json(told, mask)),
        )

    def _copied_files(self, program: flow.Program) -> dict[str, str]:
        """Copy the files of the file parameters into the working folder of the session; the
        paths of the copies by name. A node may give a file of that folder to a page, and no
        other file of the machine: so the test case uses the file without reading its path.

        Raises `RunRefused` when a file cannot be copied."""
        copies: dict[str, str] = {}
        for name, source in self._options.files.items():
            parameter = program.parameters.get(name)
            if parameter is None or parameter.type != "file":
                # Not a file parameter: the interpreter refuses it with its reason.
                copies[name] = str(source)
                continue
            target = self._session.new_file(source.name)
            try:
                shutil.copyfile(source, target)
            except FileNotFoundError:
                raise RunRefused(
                    "file_not_found", f"The file of the parameter '{name}' does not exist."
                ) from None
            except OSError:
                raise RunRefused(
                    "file_not_readable", f"The file of the parameter '{name}' could not be read."
                ) from None
            copies[name] = str(target)
        return copies

    def execute(self) -> Outcome:
        _TECHNICAL_LOG.hide(self._options.secrets)
        # What the browser records stays in this folder, which goes away with everything in it.
        with tempfile.TemporaryDirectory(prefix="alyvix-run-", ignore_cleanup_errors=True) as name:
            folder = Path(name)
            recording = self._recording(folder)
            if recording is not None:
                self._session.record(recording)
            try:
                result = self._interpreter.run()
                # A closed session does not know its browser any more.
                browser = self._session.info()
            finally:
                self._session.close()
            recorder = self._recorder
            if result.error_message is not None:
                result = replace(result, error_message=recorder.mask(result.error_message))
            artifacts = {} if recording is None or browser is None else self._artifacts(recording)
            report_path = self._write_report(result, browser, artifacts)
        if folder.exists():
            _LOG.warning("the temporary folder of the run could not be removed: %s", folder)
        return Outcome(
            run_id=self.run_id,
            exit=recorder.exit,
            state=recorder.state,
            # The first span is the run.
            duration_us=recorder.spans[0]["duration_us"],
            error_code=result.error_code,
            error_message=result.error_message,
            report_path=report_path,
        )

    def _warm_up(self) -> None:
        """Start the browser ahead of the flow, so that no step and no group pays for it."""
        try:
            self._session.warm_up()
        except flow.NodeFailure:
            # The first step in the browser starts it again and reports why it cannot.
            _LOG.info("the browser did not start ahead of the flow")

    def _recording(self, folder: Path) -> web.Recording | None:
        """What the browser records, by the policies of the test case: nothing that cannot be
        stored, and nothing at all without a report file."""
        options, policies = self._options, self._policies
        if options.report_dir is None:
            return None
        pictures = options.store_screenshots
        return web.Recording(
            folder,
            video=pictures and policies["video"] != "off",
            network_log=policies["network_log"] != "off",
            trace=pictures and policies["diagnostic_trace"] != "off",
        )

    def _screenshot(self) -> int | None:
        """A screenshot of the run for the recorder: the frame of the store that holds it."""
        png = self._session.run_screenshot(timeout_ms=_SCREENSHOT_TIMEOUT_MS)
        if png is None or self._screenshots is None:
            return None
        try:
            frame = self._screenshots.push(Picture.from_png(png))
        except StoreError:
            _LOG.warning("a screenshot of the run could not be stored", exc_info=True)
            self._recorder.runtime_log("warning", "A screenshot of the run could not be taken.")
            return None
        self._frames += 1
        return frame

    def _artifacts(self, recording: web.Recording) -> dict[str, bytes]:
        """The artifacts that the policies and the end of the run ask for, by file name."""
        failed = self._recorder.exit == "failed"
        wanted = {
            name: policy == "always" or (policy == "on_failure" and failed)
            for name, policy in self._policies.items()
        }
        log, session = self._recorder.runtime_log, self._session
        found: dict[str, bytes] = {}
        if recording.network_log and wanted["network_log"]:
            data = self._read(recording.network_log_file, "network.har")
            if data is not None:
                try:
                    # Also the secrets that steps gave to the browser: a header, a cookie.
                    mask = flow.masker(session.private_texts)
                    found["network.har"] = _masked_network_log(data, mask)
                except ValueError:
                    self._unreadable("network.har")
        if recording.video and wanted["video"]:
            if session.revealed:
                log("warning", _REVEALED.format("video"))
            for number, path in enumerate(() if session.revealed else session.video_files, 1):
                name = "video.webm" if number == 1 else f"video-{number}.webm"
                if number > _MAX_VIDEOS:
                    log("warning", f"Only the videos of the first {_MAX_VIDEOS} pages are stored.")
                    break
                data = self._read(path, name)
                if data is not None:
                    found[name] = data
        if recording.trace and wanted["diagnostic_trace"]:
            private = session.private_texts
            if session.revealed:
                log("warning", _REVEALED.format("diagnostic trace"))
            elif any(len(text) < flow.MIN_MASKED_CHARACTERS for text in private):
                log(
                    "warning",
                    "The diagnostic trace of the run is not stored: a secret or sensitive value "
                    f"shorter than {flow.MIN_MASKED_CHARACTERS} characters cannot be masked in it.",
                )
            else:
                data = self._read(recording.trace_file, "diagnostic.zip")
                if data is not None:
                    try:
                        found["diagnostic.zip"] = _masked_trace(data, flow.masker(private))
                    except (BadZipFile, ValueError):
                        self._unreadable("diagnostic.zip")
        return found

    def _read(self, path: Path, name: str) -> bytes | None:
        """The bytes of the recorded file of the artifact `name`. None when the file cannot be
        read or is too large for a report file, and the log of the run says so."""
        try:
            with path.open("rb") as file:
                # One byte over the limit tells that the file is too large.
                data = file.read(Archive.MAX_BYTES + 1)
        except OSError:
            self._unreadable(name)
            return None
        if len(data) > Archive.MAX_BYTES:
            self._recorder.runtime_log("warning", report.TOO_LARGE.format(name))
            return None
        return data

    def _unreadable(self, name: str) -> None:
        _LOG.warning("the artifact %s could not be read", name, exc_info=True)
        self._recorder.runtime_log("warning", f"The artifact {name} could not be read.")

    def _write_report(
        self,
        result: flow.RunResult,
        browser: Mapping[str, Any] | None,
        artifacts: Mapping[str, bytes],
    ) -> Path | None:
        """The path of the report file; None when none was asked or it could not be written.
        A run that ended keeps its exit also without its file."""
        options = self._options
        if options.report_dir is None:
            return None
        writer = self._screenshots
        try:
            options.report_dir.mkdir(parents=True, exist_ok=True)
            return report.write(
                self._case,
                self._recorder,
                result,
                run_id=self.run_id,
                name=options.testcase_name,
                trigger=options.trigger,
                # A file is told by its name: its path says where the starter keeps it.
                arguments={
                    **options.arguments,
                    **{name: path.name for name, path in options.files.items()},
                },
                secrets=options.secrets,
                browser=browser,
                folder=options.report_dir,
                screenshots=writer.finish() if writer is not None and self._frames else None,
                artifacts=artifacts,
            )
        except (OSError, report.ArchiveError, StoreError):
            _LOG.exception("the report file could not be written")
            self._recorder.runtime_log("error", "The report file could not be written.")
            return None

    def request_stop(self) -> None:
        """End the run; the `exit` graph still runs. Safe from any thread."""
        self._interpreter.request_stop()
        self._work.put(None)

    def request_break(self) -> None:
        """End the run as a failure: `fail` runs, then `exit`. Safe from any thread."""
        self._interpreter.request_break()
        self._work.put(None)

    def _hold(self, position: flow.Position) -> None:
        """Wait after the node of `until` and do there what the host asks, on this thread:
        the browser of the run lives here. The wait has no time limit, because the user
        decides how long it is; it ends with a request to end the run. Between two looks at
        the requests, the inspector of the browser gets its turn."""
        if (position.graph, position.node) != self._options.until or self._emit is None:
            return
        self._emit(
            "paused",
            {
                "reason": "until",
                "graph": position.graph,
                "node": position.node,
                "call_stack": [
                    {"graph": graph, "node": node} for graph, node in position.call_stack
                ],
            },
        )
        try:
            while True:
                try:
                    work = self._work.get(timeout=_HOLD_SLICE_S)
                except queue.Empty:
                    self.live.turn()
                    continue
                if work is None:
                    break
                work()
        finally:
            # The rest of the run has the browser for itself.
            self.live.close()

    def do(self, work: Callable[[], None]) -> None:
        """Do `work` on the thread of the run, which waits after the node of `until`. Safe
        from any thread."""
        self._work.put(work)

    def _forward(self, event: str, record: dict[str, Any]) -> None:
        if self._emit is None:
            return
        if not self._announced:
            # The recorder took the start time of the run just before its first event.
            self._announced = True
            self._emit(
                "run.started",
                {
                    "run_id": str(self.run_id),
                    "testcase_id": str(self._case.manifest.testcase_id),
                    "started_at": flow.to_text(self._recorder.started_at),
                },
            )
        self._emit(event, record)


def _masked_trace(data: bytes, mask: Callable[[str], str]) -> bytes:
    """A diagnostic trace (a zip archive) with `***` in place of the private texts in every
    entry: the calls with their values, the snapshots of the documents, the resources. Its
    pictures stay as they are. Raises `BadZipFile`, or `ValueError` when the trace is too
    large to be read."""
    masked = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as source, ZipFile(masked, "w", ZIP_DEFLATED) as target:
        entries = source.infolist()
        if sum(entry.file_size for entry in entries) > Archive.MAX_BYTES:
            raise ValueError("the diagnostic trace is too large")
        for entry in entries:
            content = source.read(entry)
            try:
                content = mask(content.decode()).encode()
            except UnicodeDecodeError:
                # Not a text in UTF-8: a picture, a font, a page in another encoding. Byte for
                # byte, a private text of plain letters and digits is masked there too.
                content = mask(content.decode("latin-1")).encode("latin-1")
            target.writestr(entry.filename, content)
    return masked.getvalue()


def _masked_network_log(data: bytes, mask: Callable[[str], str]) -> bytes:
    """A network log (HAR) with `***` in place of the secrets in every text of it, and in
    place of the values of the headers and the cookies that carry credentials. Raises
    `ValueError` when it is not JSON."""
    return json.dumps(_masked_json(json.loads(data), mask), ensure_ascii=False).encode()


def _masked_json(value: object, mask: Callable[[str], str]) -> object:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [_masked_json(item, mask) for item in value]
    if not isinstance(value, dict):
        return value
    masked = {mask(str(key)): _masked_json(item, mask) for key, item in value.items()}
    for header in _objects(masked.get("headers")):
        if str(header.get("name", "")).lower() in _CREDENTIAL_HEADERS:
            header["value"] = MASK
    for cookie in _objects(masked.get("cookies")):
        cookie["value"] = MASK
    return masked


def _objects(value: object) -> list[dict[str, object]]:
    """The objects of a list of a network log; nothing when it is not a list."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


class _TechnicalLog:
    """Masks the secrets of the runs in the technical log of the process.

    A filter on the `alyvix` logger would not see the records of the loggers below it, nor
    those of the libraries, so the masking is done where every record is made: in the record
    factory of `logging`. The message is formatted at once and the traceback is turned into
    text, so no handler can format the values again without the mask. The secrets of a run
    stay in the list after the run: a line that a thread writes after the end of the run is
    masked too.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: set[str] = set()
        self._mask: Callable[[str], str] = flow.masker(())
        self._installed = False

    def hide(self, secrets: Mapping[str, str]) -> None:
        """Mask the texts of these secrets, given by name, from now on."""
        for name, text in secrets.items():
            if len(text) < flow.MIN_MASKED_CHARACTERS:
                _LOG.warning(
                    "the secret parameter %s is shorter than %d characters: it is not masked "
                    "inside texts",
                    name,
                    flow.MIN_MASKED_CHARACTERS,
                )
        with self._lock:
            new = set(secrets.values()) - self._secrets
            if not new:
                return
            self._secrets |= new
            self._mask = flow.masker(self._secrets)
            if not self._installed:
                self._installed = True
                made = logging.getLogRecordFactory()
                logging.setLogRecordFactory(
                    lambda *args, **kwargs: self._masked(made(*args, **kwargs))
                )

    def _masked(self, record: logging.LogRecord) -> logging.LogRecord:
        mask = self._mask
        try:
            message = record.getMessage()
        # A log call must not fail where it is made. The values of the line may hold a secret
        # in a form the mask does not know, so they are dropped.
        except Exception:
            message = "a line of the technical log could not be formatted"
        record.msg, record.args = mask(message), None
        if record.exc_info:
            record.exc_text = mask(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        if record.stack_info:
            record.stack_info = mask(record.stack_info)
        return record


_TECHNICAL_LOG: Final = _TechnicalLog()
