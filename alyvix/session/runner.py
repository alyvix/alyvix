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

A run of a session can wait between two nodes: after one node (`until`), before a node with a
breakpoint, after a step, or when the host asks for a pause. Its browser stays as the last
node left it, and the host looks at the values of the run, changes a variable, inspects the
page or records there what the user does next. The wait is in no measure, in no budget and
in no timeout.
"""

import io
import json
import logging
import queue
import re
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Literal, cast
from uuid import UUID
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from alyvix import flow, nodes, packages, perf, report, spec, web
from alyvix._native import Archive, Picture, StoreError, StoreWriter
from alyvix.flow.code import SCRIPT, running
from alyvix.flow.values import MASK
from alyvix.nodes.code import CodeFiles
from alyvix.report import new_run_id
from alyvix.session.code_debug import CodeBreakpoints, Moment
from alyvix.session.live import LiveBrowser
from alyvix.testcase import (
    CODE_FILE,
    PYTEST_SETTINGS_ENTRY,
    TEMPLATE_FOLDER,
    Testcase,
    pinned,
)

__all__ = [
    "CAPABILITIES",
    "NotWaiting",
    "Outcome",
    "Run",
    "RunOptions",
    "RunRefused",
    "Step",
    "new_run_id",
]

# How a run that waits goes on up to its next wait.
type Step = Literal["step_over", "step_into", "step_out"]

_LOG: Final = logging.getLogger(__name__)
# What this process can give to the nodes of a test case.
CAPABILITIES: Final = ("browser", "network", "filesystem")
# The longest wait for a screenshot of the run.
_SCREENSHOT_TIMEOUT_MS: Final = 5_000
# The videos of a run that a report file holds: `video.webm`, `video-2.webm`, ...
_MAX_VIDEOS: Final = 99
# How long a run that waits looks for a request before the inspector gets a turn.
_HOLD_SLICE_S: Final = 0.05
# How long a question about the values of a run waits for the thread of the run.
_ASK_WAIT_S: Final = 5.0
# Why a recording with pictures of the pages is not stored; `{}` is its name.
_REVEALED: Final = (
    "The {} of the run is not stored: a page showed a secret or sensitive value in clear."
)
_TOO_SHORT: Final = (
    "The {} of the run is not stored: a secret or sensitive value shorter than "
    f"{flow.MIN_MASKED_CHARACTERS} characters cannot be masked in it."
)
# Where the archive of a test case keeps the files that steps send to a page.
_FILES: Final = "assets/files/"
# The headers of a network log that carry credentials: their values are never stored.
_CREDENTIAL_HEADERS: Final = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie"}
)


class NotWaiting(Exception):
    """The run does not wait between two nodes, so it cannot be asked about its values."""


class RunRefused(Exception):
    """The run cannot start: nothing was executed. `message` is safe to show to a user."""

    def __init__(self, code: str, message: str, problems: Sequence[flow.Issue] = ()) -> None:
        super().__init__(message)
        # testcase_invalid, capability_missing, packages_missing, packages_changed,
        # arguments_invalid, file_not_found or file_not_readable.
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
    # The run waits after this node, given as (graph, node), until it is asked to go on or to
    # end. Only a run that sends its events to a host waits.
    until: tuple[str, str] | None = None
    # True: the run waits before the node of `until` instead, and that node never starts, so
    # what is wrong with it does not refuse the run. Nor does a problem of another node: that
    # node fails if the flow reaches it. When the wait ends, the run ends.
    until_before: bool = False
    # A debug run waits before each node of `breakpoints`, given as (graph, node), and with
    # `stop_on_entry` before its first node. Only a run of a session can wait.
    debug: bool = False
    stop_on_entry: bool = False
    breakpoints: frozenset[tuple[str, str]] = frozenset()
    # A debug run writes the code files of the test case into this folder and stops on the
    # lines of `code_breakpoints`, given as (entry such as "code/n7.py", line), for the IDE of
    # the user. None: the code is only in memory, and no line stops the run.
    workspace: Path | None = None
    code_breakpoints: frozenset[tuple[str, int]] = frozenset()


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
        self,
        case: Testcase,
        options: RunOptions,
        run_id: UUID,
        emit: perf.Emit | None = None,
        problems: Sequence[flow.Issue] | None = None,
    ) -> None:
        """`emit` gets the events of the run when they happen: `run.started` first, then
        those of the recorder. `problems` is what `flow.check` said of this test case, from
        a caller that has just asked: the check of a large test case takes seconds.
        Raises `RunRefused`."""
        code = case.code
        requirements = case.requirements
        if problems is None:
            problems = flow.check(case.logic, code, case.templates, requirements)
        # The nodes that have a problem and may still be in a run, each with its first problem.
        unfit: dict[tuple[str, str], str] = {}
        if options.until_before:
            # The node of `until` never starts: its problems do not matter to this run. A
            # problem of another node does not refuse the run either: the run may never come
            # to that node, and it fails there if it does.
            for issue in problems:
                if issue.graph is None or issue.node is None:
                    continue
                place = (issue.graph, issue.node)
                if place != options.until:
                    unfit.setdefault(place, issue.message)
            # What is wrong with a graph or with the test case as a whole still refuses it.
            problems = [issue for issue in problems if issue.graph is None or issue.node is None]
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
        wanted = pinned(requirements)[0]
        extra = packages.folder(wanted) if wanted else None
        if extra is not None and not extra.is_dir():
            raise RunRefused(
                "packages_missing",
                "The Python packages that the code of the test case asks for are not "
                "installed on this machine.",
            )
        if extra is not None and packages.loaded_from_another(extra):
            raise RunRefused(
                "packages_changed",
                "The Python packages of the test case changed after its code ran. Start "
                "Alyvix again to use the new ones.",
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
        # What the host asks a run that waits to do on its thread; None only wakes it up.
        self._work: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._breakpoints: frozenset[tuple[str, str]] = frozenset()
        self._entry = options.stop_on_entry
        # The host asked the run to wait before its next node.
        self._pause_asked = False
        # The run was asked to end: it waits no more.
        self._ending = False
        # The step that the run makes now: its kind, and how deep in function calls and in
        # which groups the flow was when it began.
        self._step: tuple[Step, int, tuple[str, ...]] | None = None
        # Where the run waits now, and whether the wait is over. Of the thread of the run.
        self._scene: flow.Scene | None = None
        self._leave = False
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
            settle=self._after_node,
        )
        folder = options.workspace if options.debug and emit is not None else None
        if folder is not None:
            try:
                _check_out(code, folder)
            except OSError:
                raise RunRefused(
                    "file_not_readable", "The code of the test case could not be written."
                ) from None
        self._code = CodeFiles(
            code,
            declared_from_code=settings["measures"]["declared_from_code"],
            folder=folder,
            packages=extra,
        )
        self._code_lines = (
            None if folder is None else CodeBreakpoints(self._code_stop, self._off_the_clocks)
        )
        # A script that starts the browser library itself has a browser of its own: the
        # browser of the run is started ahead only when another node works with it.
        logic: Any = case.logic
        self._warm = any(
            node["type"] != SCRIPT or not self._code.apart(node["id"])
            for body in (*logic["graphs"].values(), *logic["functions"].values())
            for node in body["nodes"]
            if "browser" in descriptors.get(node["type"], {}).get("capabilities", [])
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
        # A browser that the code started itself is gone when its node ends: the picture
        # of a node that ends well is then taken before that browser closes.
        self._session.picture_at_end = pictures and any(
            {**settings["screenshots"], **node.get("screenshots", {})}.get("on_success") is True
            for body in (*logic["graphs"].values(), *logic["functions"].values())
            for node in body["nodes"]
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
                    CodeFiles: self._code,
                },
                watch=None if emit is None else self._watch,
                unfit=unfit,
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
        self.set_breakpoints(options.breakpoints, options.code_breakpoints)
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
                if self._code_lines is None:
                    result = self._interpreter.run()
                else:
                    with self._code_lines:
                        result = self._interpreter.run()
                # A closed session does not know its browser any more.
                browser = self._session.info()
            finally:
                self._session.close()
            recorder = self._recorder
            if result.error_message is not None:
                result = replace(result, error_message=recorder.mask(result.error_message))
            artifacts: dict[str, bytes] = {}
            video_starts: dict[str, int] = {}
            if recording is not None:
                artifacts, video_starts = self._artifacts(recording, browser is not None)
            report_path = self._write_report(result, browser, artifacts, video_starts)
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
        if not self._warm:
            return
        try:
            self._session.warm_up()
        except flow.NodeFailure:
            # The first step in the browser starts it again and reports why it cannot.
            _LOG.info("the browser did not start ahead of the flow")

    def _after_node(self) -> None:
        """After a node: let the video of a page that just opened take its first picture, so
        that the video shows the page as it was before the next node does something to it.
        The picture that failed code left belongs to its node only."""
        self._session.code_picture = self._session.code_end_picture = None
        if self._needs_browser:
            self._session.await_first_pictures()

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

    def _artifacts(
        self, recording: web.Recording, started: bool
    ) -> tuple[dict[str, bytes], dict[str, int]]:
        """The artifacts that the policies and the end of the run ask for, by file name, and
        when each video began: microseconds from the start of the run, on the clock of the
        machine. `started`: the browser of the run started, so it recorded too. The contexts
        that the code made itself have a network log and a trace each: they are joined with
        the ones of the browser of the run."""
        failed = self._recorder.exit == "failed"
        wanted = {
            name: policy == "always" or (policy == "on_failure" and failed)
            for name, policy in self._policies.items()
        }
        log, session = self._recorder.runtime_log, self._session
        found: dict[str, bytes] = {}
        video_starts: dict[str, int] = {}
        # A form sends so short a text in the address or in a field of the request, where the
        # mask does not look for it.
        too_short = any(len(text) < flow.MIN_MASKED_CHARACTERS for text in session.private_texts)
        if recording.network_log and wanted["network_log"] and too_short:
            log("warning", _TOO_SHORT.format("network log"))
        elif recording.network_log and wanted["network_log"]:
            own = (recording.network_log_file,) if started else ()
            # A context of the code that never closed wrote no log.
            ended = [path for path in session.code_network_logs if path.exists()]
            logs = [self._read(path, "network.har") for path in (*own, *ended)]
            if logs and None not in logs:
                try:
                    # Also the secrets that steps gave to the browser: a header, a cookie.
                    mask = flow.masker(session.private_texts)
                    joined = _joined_network_logs([data for data in logs if data is not None])
                    found["network.har"] = _masked_network_log(joined, mask)
                except ValueError:
                    self._unreadable("network.har")
        if recording.video and wanted["video"]:
            if session.revealed:
                log("warning", _REVEALED.format("video"))
            videos = () if session.revealed else session.videos
            for number, (path, began) in enumerate(videos, 1):
                name = "video.webm" if number == 1 else f"video-{number}.webm"
                if number > _MAX_VIDEOS:
                    log("warning", f"Only the videos of the first {_MAX_VIDEOS} pages are stored.")
                    break
                data = self._read(path, name)
                if data is not None:
                    found[name] = data
                    since_start = (began - self._recorder.started_at).total_seconds()
                    video_starts[name] = max(0, round(since_start * 1_000_000))
        if recording.trace and wanted["diagnostic_trace"]:
            private = session.private_texts
            if session.revealed:
                log("warning", _REVEALED.format("diagnostic trace"))
            elif too_short:
                log("warning", _TOO_SHORT.format("diagnostic trace"))
            else:
                # The trace of the browser of the run, when it started, and the traces of
                # the contexts that the code made itself.
                own = (recording.trace_file,) if started else ()
                traces = [
                    self._read(path, "diagnostic.zip") for path in (*own, *session.code_traces)
                ]
                if traces and None not in traces:
                    try:
                        joined = _joined_traces([data for data in traces if data is not None])
                        found["diagnostic.zip"] = _masked_trace(joined, flow.masker(private))
                    except (BadZipFile, ValueError):
                        self._unreadable("diagnostic.zip")
        return found, video_starts

    def _read(self, path: Path, name: str) -> bytes | None:
        """The bytes of the recorded file of the artifact `name`. None when the file cannot be
        read or is too large for a report file, and the log of the run says so."""
        try:
            with path.open("rb") as file:
                # One byte over the limit tells that the file is too large.
                data = file.read(report.MAX_BYTES + 1)
        except OSError:
            self._unreadable(name)
            return None
        if len(data) > report.MAX_BYTES:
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
        video_starts: Mapping[str, int],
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
                video_starts=video_starts,
            )
        except (OSError, report.ArchiveError, StoreError):
            _LOG.exception("the report file could not be written")
            self._recorder.runtime_log("error", "The report file could not be written.")
            return None

    def request_stop(self) -> None:
        """End the run; the `exit` graph still runs. Safe from any thread."""
        self._end_waits()
        self._interpreter.request_stop()
        self._work.put(None)

    def request_break(self) -> None:
        """End the run as a failure: `fail` runs, then `exit`. Safe from any thread."""
        self._end_waits()
        self._interpreter.request_break()
        self._work.put(None)

    def _end_waits(self) -> None:
        self._ending = True
        if self._code_lines is not None:
            self._code_lines.cancel()

    # A run that waits ------------------------------------------------------------------------

    def set_breakpoints(
        self, nodes: frozenset[tuple[str, str]], code: frozenset[tuple[str, int]]
    ) -> None:
        """Replace the breakpoints of a debug run: nodes as (graph, node), and lines of code
        files as (entry, line). Safe from any thread."""
        self._breakpoints = nodes
        if self._code_lines is not None:
            self._code_lines.set(
                frozenset((self._code.file_name(entry), line) for entry, line in code)
            )

    def request_pause(self) -> None:
        """Wait before the next node. Safe from any thread."""
        self._pause_asked = True

    def resume(self, step: Step | None = None) -> None:
        """Let a run that waits go on: to its end or its next breakpoint, or for one step.
        Safe from any thread."""
        self._work.put(lambda: self._go_on(step))

    def do(self, work: Callable[[], None]) -> None:
        """Do `work` on the thread of the run, which waits. Safe from any thread."""
        self._work.put(work)

    def variables(self) -> list[dict[str, Any]]:
        """The variables where the run waits, as the session protocol gives them. Safe from
        any thread; raises `NotWaiting`."""
        return self._ask(lambda scene: [self._variable(found) for found in scene.variables()])

    def set_variable(self, name: str, function: str | None, value: object) -> None:
        """Give a value to a variable where the run waits. Safe from any thread; raises
        `NotWaiting`, and `RunRefused` when the variable cannot take the value."""
        self._ask(lambda scene: scene.set_variable(name, function, value))

    def pin(self, graph: str, node: str, pin: str, *, output: bool) -> dict[str, Any]:
        """The type and the value of a data pin where the run waits. Safe from any thread;
        raises `NotWaiting`, and `RunRefused` when the pin has no value."""
        return self._ask(
            lambda scene: self._recorder.shown(scene.pin(graph, node, pin, output=output))
        )

    def _variable(self, found: flow.Variable) -> dict[str, Any]:
        shown: dict[str, Any] = {"name": found.name}
        if found.function is not None:
            shown["function"] = found.function
        return {**shown, "type": found.type, "value": self._recorder.shown(found.value)["value"]}

    def _ask[T](self, work: Callable[[flow.Scene], T]) -> T:
        """Do `work` on the thread of the run, where it waits, and give its result. Raises
        `NotWaiting`, and `RunRefused` for what the test case does not have (`not_found`) or
        cannot take (`arguments_invalid`)."""
        answer: Future[T] = Future()

        def answered() -> None:
            scene = self._scene
            if scene is None or not answer.set_running_or_notify_cancel():
                return
            try:
                answer.set_result(work(scene))
            # Whatever the work raises belongs to the thread that asked for it.
            except Exception as error:
                answer.set_exception(error)

        self._work.put(answered)
        try:
            return answer.result(_ASK_WAIT_S)
        except TimeoutError:
            answer.cancel()
            raise NotWaiting from None
        except flow.NodeFailure as failure:
            code = "arguments_invalid" if failure.code == "type_mismatch" else "not_found"
            raise RunRefused(code, self._recorder.mask(failure.message)) from None

    def _watch(self, scene: flow.Scene) -> None:
        """The interpreter shows where the flow stands, before each node and after it: hold
        the run there when the host asked for it."""
        reason = self._reason(scene)
        if reason is not None:
            self._recorder.off_the_clock(lambda: self._wait(scene, reason))
            if reason == "until" and scene.before:
                # The run was let in with the problems of this node: it never starts.
                self.request_stop()

    def _reason(self, scene: flow.Scene) -> str | None:
        """Why the run waits here; None when it goes on."""
        position = scene.position
        place = (position.graph, position.node)
        if self._ending:
            return None
        at_until = place == self._options.until
        if not scene.before:
            after = at_until and not self._options.until_before
            return "until" if after and not scene.failed else None
        if at_until and self._options.until_before:
            return "until"
        if self._entry:
            self._entry = False
            return "entry"
        if self._options.debug and place in self._breakpoints:
            return "breakpoint"
        if self._pause_asked:
            return "pause"
        step = self._step
        if step is not None and _reached(step, len(position.call_stack), scene.groups):
            return "step"
        return None

    def _wait(self, scene: flow.Scene, reason: str) -> None:
        """Wait here and do what the host asks, on this thread: the browser of the run lives
        here. The wait has no time limit, because the user decides how long it is; it ends
        when the host lets the run go on or asks it to end. Between two looks at the
        requests, the inspector of the browser gets its turn."""
        emit = self._emit
        if emit is None:
            return
        self._pause_asked, self._step = False, None
        self._scene, self._leave = scene, False
        self.live.open()
        emit("paused", _paused(reason, scene.position))
        try:
            while not self._leave and not self._ending:
                try:
                    work = self._work.get(timeout=_HOLD_SLICE_S)
                except queue.Empty:
                    self.live.turn()
                    continue
                if work is not None:
                    work()
        finally:
            self._scene = None
            # The rest of the run has the browser for itself.
            self.live.close()

    def _off_the_clocks(self, work: Callable[[], None]) -> None:
        """Do `work` on the thread of the run, in no measure, no budget and no timeout."""
        self._recorder.off_the_clock(lambda: self._interpreter.off_the_clock(work))

    def _code_stop(self, moment: Moment, file: str, line: int, port: int) -> None:
        """The code of a node reached a marked line: tell the host, which brings the IDE of
        the user, and say when the run stands in the IDE and when it goes on."""
        emit = self._emit
        if emit is None:
            return
        if moment == "attach":
            emit("debug.attach", {"file": file, "line": line, "port": port})
        elif moment == "stopped":
            emit("paused", _paused("code_breakpoint", running().position))
        else:
            emit("resumed", {})

    def _go_on(self, step: Step | None) -> None:
        scene, emit = self._scene, self._emit
        if scene is None or emit is None:
            return
        if step is not None:
            self._step = (step, len(scene.position.call_stack), scene.groups)
        self._leave = True
        emit("resumed", {})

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


def _paused(reason: str, position: flow.Position) -> dict[str, Any]:
    """The event `paused` for a run that stands at a node."""
    return {
        "reason": reason,
        "graph": position.graph,
        "node": position.node,
        "call_stack": [{"graph": graph, "node": node} for graph, node in position.call_stack],
    }


def _check_out(code: Mapping[str, str], folder: Path) -> None:
    """Write the code files of the test case into the workspace folder of a debug run, where
    the IDE of the user opens them. A file that is the same already is not touched; a code
    file of the folder that the test case does not have is removed. Raises `OSError`."""
    wanted = {entry: text.encode() for entry, text in code.items() if CODE_FILE.fullmatch(entry)}
    for entry, data in wanted.items():
        path = folder / entry
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
    for pattern in ("code/*.py", "code/lib/*.py", PYTEST_SETTINGS_ENTRY):
        for path in folder.glob(pattern):
            if path.relative_to(folder).as_posix() not in wanted:
                path.unlink()


def _reached(step: tuple[Step, int, tuple[str, ...]], depth: int, groups: tuple[str, ...]) -> bool:
    """Whether a step that began at this depth of function calls and in these groups ends at
    a node of the given depth and groups. The groups are those around a node, the outermost
    first.

    A step into stops at the next node. A step over stays out of the functions that the node
    calls and of the groups it is not in. A step out leaves the innermost group of the node,
    or the function when the node is in no group."""
    kind, began_depth, began_groups = step
    if kind == "step_into":
        return True
    if depth != began_depth:
        return depth < began_depth
    if kind == "step_over":
        return began_groups[: len(groups)] == groups
    return bool(began_groups) and began_groups[-1] not in groups


# The parts of a diagnostic trace that tell what happened: `trace.trace`, `trace.network`,
# `trace.stacks`. The other entries are resources, named after their content.
_TRACE_PART: Final = re.compile(r"[\d-]*trace\.[a-z]+")


def _joined_traces(traces: Sequence[bytes]) -> bytes:
    """Several diagnostic traces as one archive, the way the test runner of the browser
    library joins them, so that its trace viewer opens the result: the parts of each trace
    get its number in front of their names, and a resource is stored once. One trace stays
    as it is. Raises `BadZipFile`."""
    if len(traces) == 1:
        return traces[0]
    joined = io.BytesIO()
    stored: set[str] = set()
    with ZipFile(joined, "w", ZIP_DEFLATED) as target:
        for number, data in enumerate(traces):
            with ZipFile(io.BytesIO(data)) as source:
                for entry in source.infolist():
                    name = entry.filename
                    if _TRACE_PART.fullmatch(name):
                        name = f"{number}-{name}"
                    if name not in stored:
                        stored.add(name)
                        target.writestr(name, source.read(entry))
    return joined.getvalue()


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


def _joined_network_logs(logs: Sequence[bytes]) -> bytes:
    """Several network logs (HAR) as one: the pages and the requests of all of them, in the
    order of the logs. One log stays as it is. Raises `ValueError` when one is not a
    network log."""
    if len(logs) == 1:
        return logs[0]
    joined: Any = None
    for data in logs:
        log = json.loads(data)
        if not isinstance(log, dict) or not isinstance(log.get("log"), dict):
            raise ValueError("not a network log")
        if joined is None:
            joined = log
            continue
        for part in ("pages", "entries"):
            joined["log"].setdefault(part, []).extend(_objects(log["log"].get(part)))
    return json.dumps(joined, ensure_ascii=False).encode()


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
