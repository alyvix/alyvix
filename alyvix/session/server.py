# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The runtime side of the session protocol (alyvix/spec/session-protocol.md): a host sends
commands on a byte stream and gets one answer for each, and the events of a run.

The thread that calls `serve` reads and answers the commands. A run has a thread of its own,
which sends the events; the browser of a run lives on that thread only.
"""

import dataclasses
import json
import logging
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final, cast
from uuid import uuid4

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from alyvix import __version__, flow, report, spec, testcase, web
from alyvix._native import Archive, Picture, Store, StoreError
from alyvix.convert.python import ConversionError
from alyvix.convert.script import convert_file
from alyvix.cv.errors import VisionFailure
from alyvix.session import protocol, vision
from alyvix.session.live import BrowserNotReady, LiveBrowser
from alyvix.session.record import Recording
from alyvix.session.runner import (
    CAPABILITIES,
    NotWaiting,
    Run,
    RunOptions,
    RunRefused,
    Step,
    new_run_id,
)
from alyvix.testcase import pictures
from alyvix.testcase.migrations import migrate
from alyvix.web.user_actions import FONT_RENDERING

_LOG: Final = logging.getLogger(__name__)
_SCHEMA: Final = "session-protocol.schema.json#/$defs/"
# The states where each command is allowed.
_WITH_BROWSER: Final = frozenset({"paused", "recording"})
_ALLOWED: Final[Mapping[str, frozenset[str]]] = {
    "initialize": frozenset({"created"}),
    "load": frozenset({"idle"}),
    "convert": frozenset({"idle"}),
    # The editor saves its work also while the user records.
    "save": frozenset({"idle", "paused", "recording"}),
    "validate": frozenset({"idle", "running", "paused", "recording"}),
    "run": frozenset({"idle"}),
    "debug": frozenset({"idle"}),
    "pause": frozenset({"running"}),
    "resume": frozenset({"paused"}),
    "step_over": frozenset({"paused"}),
    "step_into": frozenset({"paused"}),
    "step_out": frozenset({"paused"}),
    "set_breakpoints": frozenset({"idle", "running", "paused", "recording"}),
    "get_variables": frozenset({"paused"}),
    "set_variable": frozenset({"paused"}),
    "evaluate_pin": frozenset({"paused"}),
    "stop": frozenset({"running", "paused"}),
    "break": frozenset({"running", "paused"}),
    "record.start": frozenset({"idle", "paused"}),
    "record.stop": frozenset({"recording"}),
    "inspect.start": _WITH_BROWSER,
    "inspect.stop": _WITH_BROWSER,
    "inspect.pick": _WITH_BROWSER,
    "inspect.test_locator": _WITH_BROWSER,
    "inspect.outline": _WITH_BROWSER,
    "screenshot.read": frozenset({"idle", "running", "paused", "recording"}),
    "report.picture": frozenset({"idle", "running", "paused", "recording"}),
    "report.artifact": frozenset({"idle", "running", "paused", "recording"}),
    "report.network": frozenset({"idle", "running", "paused", "recording"}),
    "capture.screenshot": _WITH_BROWSER,
    "capture.report": frozenset({"idle", "paused", "recording"}),
    # On a picture of the session they need no browser.
    "vision.test": frozenset({"idle", "paused", "recording"}),
    "vision.suggest": frozenset({"idle", "paused", "recording"}),
    "shutdown": frozenset({"created", "idle", "running", "paused", "recording"}),
}
_MANIFEST: Final = "manifest.json"
_SCREENSHOTS: Final = "assets/screenshots/index.json"
# Where a report keeps the copy of the test case that ran.
_IN_REPORT: Final = "testcase/"
_PLATFORMS: Final = {"win32": "windows", "darwin": "macos"}
# How long `shutdown` waits for a run to end after it asked it to stop.
_SHUTDOWN_WAIT_S: Final = 30.0
# How long a command of the inspector waits for the thread of the browser. Reading a large
# page takes some seconds.
_BROWSER_WAIT_S: Final = 20.0
_INTERNAL: Final = "Something went wrong inside Alyvix."
# The largest picture that `capture.report` takes: a viewport of 3840 by 2160 at the scale
# factor 2. The store of a report already keeps a frame under 100 million pixels.
_MAX_CAPTURE_PIXELS: Final = 7680 * 4320
# The nodes that can change the locale or the colour scheme of the page during a run: after
# one of them the settings of the test case no longer tell how a picture was taken.
_CONTEXT_CHANGERS: Final = frozenset({"web.emulate", "web.emulate_media", "code.python"})

type _Json = dict[str, Any]


class _Refusal(Exception):
    """A command that gets an error as its answer. `message` is safe to show to a user."""

    def __init__(
        self,
        name: str | None,
        message: str,
        *,
        code: int = protocol.RUNTIME_ERROR,
        problems: Sequence[flow.Issue] = (),
        component: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        # The stable name of an error of the runtime; None for a JSON-RPC error.
        self.name = name
        self.message = message
        self.problems = problems
        # The component of a vision object that the refusal is about.
        self.component = component


class Server:
    """One session with a host."""

    def __init__(self, reader: IO[bytes], writer: IO[bytes]) -> None:
        self._reader = reader
        self._writer = writer
        self._write_lock = threading.Lock()
        self._writable = True
        # Guards the fields below, down to `_thread`: the thread of a run changes them when it
        # ends.
        self._state_lock = threading.Lock()
        self._state = "created"
        # True from the moment a command asked the run to end.
        self._ending = False
        self._run: Run | None = None
        self._recording: Recording | None = None
        # The browser of a recording that is not made in the browser of a run.
        self._live: LiveBrowser | None = None
        self._thread: threading.Thread | None = None
        self._case: testcase.Testcase | None = None
        # The report that `load` opened last: the `report.` commands read its pictures and
        # its artifacts.
        self._report: report.Report | None = None
        # The artifacts of that report that were written into the session folder, by name: a
        # video is written once, however often the host asks for it.
        self._report_artifacts: dict[str, Path] = {}
        # The breakpoints of the session: nodes as (graph, node), where a debug run waits,
        # and lines of code files as (entry, line), where it stops for the IDE of the user.
        self._breakpoints: frozenset[tuple[str, str]] = frozenset()
        self._code_breakpoints: frozenset[tuple[str, int]] = frozenset()
        # The folder of the pictures of this session: those of its recordings, which `save`
        # puts into the file, and those it reads from the file. Removed at the end.
        self._pictures: Path | None = None
        # What a command asks to do after its answer was sent.
        self._after: Callable[[], None] | None = None
        self._commands: Mapping[str, Callable[[_Json], _Json]] = {
            "initialize": self._initialize,
            "load": self._load,
            "convert": self._convert,
            "save": self._save,
            "validate": self._validate,
            "run": self._start_run,
            "debug": self._start_debug,
            "pause": self._pause,
            "resume": lambda _params: self._resume(None),
            "step_over": lambda _params: self._resume("step_over"),
            "step_into": lambda _params: self._resume("step_into"),
            "step_out": lambda _params: self._resume("step_out"),
            "set_breakpoints": self._set_breakpoints,
            "get_variables": lambda _params: self._ask(lambda run: {"variables": run.variables()}),
            "set_variable": self._set_variable,
            "evaluate_pin": lambda params: self._ask(
                lambda run: run.pin(
                    params["graph"],
                    params["node"],
                    params["pin"],
                    output=params["direction"] == "output",
                )
            ),
            "stop": self._stop,
            "break": self._break,
            "record.start": self._start_recording,
            "record.stop": self._stop_recording,
            "inspect.start": lambda _params: self._inspect(LiveBrowser.inspect_start),
            "inspect.stop": lambda _params: self._inspect(LiveBrowser.inspect_stop),
            "inspect.pick": lambda params: self._inspect(lambda live: live.inspect_pick(params)),
            "inspect.test_locator": lambda params: self._inspect(
                lambda live: live.inspect_test(params["locator"])
            ),
            "inspect.outline": lambda _params: self._inspect(LiveBrowser.inspect_outline),
            "screenshot.read": self._read_screenshot,
            "report.picture": self._report_picture,
            "report.artifact": self._report_artifact,
            "report.network": self._report_network,
            "capture.screenshot": self._capture,
            "capture.report": self._capture_report,
            "vision.test": self._test_vision,
            "vision.suggest": self._suggest,
            "shutdown": self._shutdown,
        }

    def serve(self) -> int:
        """Answer the commands until `shutdown`, or until the host closes its side. The exit
        code of the process."""
        try:
            return self._serve()
        finally:
            self._forget_pictures()

    def _serve(self) -> int:
        while True:
            try:
                body = protocol.read_message(self._reader)
            except protocol.FramingError:
                self._answer(
                    None,
                    _Refusal(None, "The message could not be read.", code=protocol.PARSE_ERROR),
                )
                self._end_run()
                return 1
            if body is None:
                # The host is gone without a shutdown.
                self._end_run()
                return 0
            if not self._handle(body):
                return 0

    # Commands --------------------------------------------------------------------------------

    def _handle(self, body: bytes) -> bool:
        """Answer one message. False when the session is over."""
        try:
            message = json.loads(body)
        except (ValueError, RecursionError):
            self._answer(
                None, _Refusal(None, "The message could not be read.", code=protocol.PARSE_ERROR)
            )
            return True
        if not spec.validator_for(_SCHEMA + "request").is_valid(message):
            given = message.get("id") if isinstance(message, dict) else None
            self._answer(
                given if type(given) is int and given >= 1 else None,
                _Refusal(
                    None,
                    "The message is not a command of the protocol.",
                    code=protocol.INVALID_REQUEST,
                ),
            )
            return True
        request_id: int = message["id"]
        method: str = message["method"]
        params: _Json = message["params"]
        try:
            result = self._command(method, params)
        except _Refusal as refusal:
            self._answer(request_id, refusal)
            # A host that speaks another version of the protocol cannot go on.
            return refusal.name != "protocol_version_not_supported"
        except Exception:
            # The last safety net of a command: the details stay in the log of the program.
            _LOG.exception("the command %s ended with an error of the program", method)
            self._answer(request_id, _Refusal("internal_error", _INTERNAL))
            return True
        try:
            self._send({"jsonrpc": "2.0", "id": request_id, "result": result})
        except ValueError:
            # The answer holds what JSON cannot write. Nothing of it was sent.
            _LOG.exception("the answer of the command %s could not be written", method)
            self._after = None
            self._answer(request_id, _Refusal("internal_error", _INTERNAL))
            return True
        after, self._after = self._after, None
        if after is not None:
            after()
        return method != "shutdown"

    def _command(self, method: str, params: _Json) -> _Json:
        handler = self._commands.get(method)
        if handler is None:
            raise _Refusal(
                None, "The protocol has no such command.", code=protocol.METHOD_NOT_FOUND
            )
        error = best_match(spec.validator_for(f"{_SCHEMA}params:{method}").iter_errors(params))
        if error is not None:
            place = "/".join(str(step) for step in error.absolute_path) or "the parameters"
            raise _Refusal(
                None,
                f"The parameters of the command are not valid, at: {place}.",
                code=protocol.INVALID_PARAMS,
            )
        with self._state_lock:
            state = self._state
        if state not in _ALLOWED[method]:
            raise _Refusal(
                "wrong_state",
                "The first command of a session must be initialize."
                if state == "created"
                else "The command is not allowed now.",
            )
        return handler(params)

    def _initialize(self, params: _Json) -> _Json:
        wanted = params["protocol_version"]
        if wanted != protocol.PROTOCOL_VERSION:
            raise _Refusal(
                "protocol_version_not_supported",
                f"This version of Alyvix speaks version {protocol.PROTOCOL_VERSION} of the "
                f"session protocol, not version {wanted}.",
            )
        with self._state_lock:
            self._state = "idle"
        return {
            "protocol_version": protocol.PROTOCOL_VERSION,
            "runtime_version": __version__,
            "platform": _PLATFORMS.get(sys.platform, "linux"),
            "capabilities": list(CAPABILITIES),
        }

    def _load(self, params: _Json) -> _Json:
        path = Path(params["path"])
        try:
            try:
                case = testcase.load(path)
            except testcase.ArchiveError as error:
                if error.kind != "not_a_testcase":
                    raise
                found = report.read(path)
                result = _report_content(found)
                self._report = found
                self._report_artifacts = {}
                return result
        except FileNotFoundError:
            raise _Refusal("file_not_found", "The file does not exist.") from None
        except OSError:
            raise _Refusal("file_not_readable", "The file could not be read.") from None
        except testcase.ArchiveError as error:
            raise _archive_refusal(error) from None
        result = _content("testcase", case.archive, case.logic, case.layout)
        self._case = case
        return result

    def _convert(self, params: _Json) -> _Json:
        """A script of the browser library as a new test case, to edit and save: nothing is
        written, and the loaded test case stays the one that `save` and `run` work on."""
        try:
            found = convert_file(Path(params["path"]), as_script=params.get("as_script", False))
        except FileNotFoundError:
            raise _Refusal("file_not_found", "The file does not exist.") from None
        except OSError:
            raise _Refusal("file_not_readable", "The file could not be read.") from None
        except ConversionError as error:
            raise _Refusal("script_invalid", str(error)) from None
        code = dict(found.code)
        return {
            "testcase": found.testcase,
            # The converter places no node: the editor lays out the graphs.
            "layout": {"format": found.testcase["format"], "graphs": {}, "functions": {}},
            "code": code,
            "problems": _problems(flow.check(found.testcase, code)),
            "notes": [dataclasses.asdict(note) for note in found.notes],
        }

    def _save(self, params: _Json) -> _Json:
        kept = self._case
        # A test case that the host made from nothing has nothing to do with the loaded one.
        fresh: bool = params.get("fresh", False)
        if kept is None or fresh or params.get("new_identity", False):
            # A new archive has a new identifier; a copy takes the other entries of the old one.
            archive = Archive.new_testcase()
            if kept is not None and not fresh:
                for entry in kept.archive.paths():
                    data = kept.archive.get(entry)
                    if entry != _MANIFEST and data is not None:
                        archive.insert(entry, data)
        else:
            # A copy: the test case that is kept stays whole when the file cannot be written.
            archive = Archive.read(kept.archive.to_bytes())
        code: Mapping[str, str] = params["code"]
        for entry in archive.paths():
            if entry.startswith("code/") and entry not in code:
                archive.remove(entry)
        case = testcase.Testcase(archive, params["testcase"], params["layout"])
        screenshots: Sequence[_Json] | None = params.get("screenshots")
        wanted = None if screenshots is None else self._wanted_pictures(screenshots)
        requirements: str | None = params.get("requirements")
        try:
            for entry, text in code.items():
                archive.insert(entry, text.encode())
            if requirements is not None and requirements.strip():
                archive.insert(testcase.REQUIREMENTS_ENTRY, requirements.encode())
            elif requirements is not None:
                archive.remove(testcase.REQUIREMENTS_ENTRY)
            if wanted is not None:
                pictures.rewrite(case, wanted)
            pictures.cut_templates(case)
            testcase.save(case, Path(params["path"]))
        except FileNotFoundError:
            raise _Refusal("file_not_found", "The folder of the file does not exist.") from None
        except OSError:
            raise _Refusal("file_not_readable", "The file could not be written.") from None
        except testcase.ArchiveError as error:
            raise _archive_refusal(error) from None
        self._case = case
        result: _Json = {"manifest": _document(archive, _MANIFEST)}
        if archive.get(_SCREENSHOTS) is not None:
            result["screenshots"] = _document(archive, _SCREENSHOTS)
        return result

    def _validate(self, params: _Json) -> _Json:
        document: object = params.get("testcase")
        # Without the code, a test case that the host sends is checked without its files.
        code: Mapping[str, str] | None = params.get("code")
        # The templates are in the archive only: a document of the host is checked without.
        templates: frozenset[str] | None = None
        requirements: str | None = params.get("requirements")
        if document is None:
            case = self._loaded()
            document, code, templates = case.logic, case.code, case.templates
            requirements = case.requirements
        # The document follows its schema: `load`, `save` and the parameters of this command
        # let no other in.
        logic = cast("Mapping[str, Any]", document)
        return {
            "problems": _problems(flow.check(document, code, templates, requirements)),
            "required_capabilities": flow.capabilities(logic, spec.descriptors()),
            "declared_measures": [] if code is None else flow.declared_measures(logic, code),
            "code_pins": [] if code is None else flow.code_pins(logic, code),
        }

    def _start_debug(self, params: _Json) -> _Json:
        workspace = Path(params["workspace"]) if "workspace" in params else None
        if workspace is not None and not workspace.is_absolute():
            raise _Refusal(
                None, "The workspace folder must be a whole path.", code=protocol.INVALID_PARAMS
            )
        return self._start_run(
            params["options"],
            debug=True,
            stop_on_entry=params.get("stop_on_entry", False),
            workspace=workspace,
        )

    def _start_run(
        self,
        params: _Json,
        *,
        debug: bool = False,
        stop_on_entry: bool = False,
        workspace: Path | None = None,
    ) -> _Json:
        until: _Json | None = params.get("until")
        options = RunOptions(
            testcase_name=params["testcase_name"],
            trigger=params["trigger"],
            arguments=params.get("arguments", {}),
            secrets=params.get("secrets", {}),
            files={name: Path(path) for name, path in params.get("files", {}).items()},
            headed=params.get("headed", False),
            report_dir=Path(params["report_dir"]) if "report_dir" in params else None,
            store_screenshots=params.get("store_screenshots", True),
            until=None if until is None else (until["graph"], until["node"]),
            until_before=params.get("until_before", False),
            debug=debug,
            stop_on_entry=stop_on_entry,
            breakpoints=self._breakpoints,
            workspace=workspace,
            code_breakpoints=self._code_breakpoints,
        )
        try:
            run = Run(self._loaded(), options, new_run_id(), self._run_event)
        except RunRefused as refused:
            if refused.code == "arguments_invalid":
                raise _Refusal(None, refused.message, code=protocol.INVALID_PARAMS) from None
            raise _Refusal(refused.code, refused.message, problems=refused.problems) from None
        thread = threading.Thread(target=self._execute, args=(run,), name="alyvix-run", daemon=True)
        with self._state_lock:
            self._state, self._run, self._thread = "running", run, thread
            self._ending = False
        # The answer with the run id goes out before the first event of the run.
        self._after = thread.start
        return {"run_id": str(run.run_id)}

    def _set_breakpoints(self, params: _Json) -> _Json:
        self._breakpoints = frozenset((item["graph"], item["node"]) for item in params["nodes"])
        self._code_breakpoints = frozenset((item["file"], item["line"]) for item in params["code"])
        with self._state_lock:
            run = self._run
        if run is not None:
            run.set_breakpoints(self._breakpoints, self._code_breakpoints)
        return {}

    def _pause(self, _params: _Json) -> _Json:
        with self._state_lock:
            run = self._run
        if run is not None:
            run.request_pause()
        return {}

    def _resume(self, step: Step | None) -> _Json:
        with self._state_lock:
            run = self._run
            # Running from now on: the next command of the host finds no run that waits.
            if self._state == "paused":
                self._state = "running"
        if run is not None:
            run.resume(step)
        return {}

    def _set_variable(self, params: _Json) -> _Json:
        def given(run: Run) -> _Json:
            run.set_variable(params["name"], params.get("function"), params["value"])
            return {}

        return self._ask(given)

    def _ask(self, work: Callable[[Run], _Json]) -> _Json:
        """Ask the run that waits about its values."""
        with self._state_lock:
            run = self._run
        try:
            if run is None:
                raise NotWaiting
            return work(run)
        except NotWaiting:
            raise _Refusal("wrong_state", "The run does not wait now.") from None
        except RunRefused as refused:
            if refused.code == "arguments_invalid":
                raise _Refusal(None, refused.message, code=protocol.INVALID_PARAMS) from None
            raise _Refusal(refused.code, refused.message) from None

    def _stop(self, _params: _Json) -> _Json:
        run = self._run_to_end()
        if run is not None:
            run.request_stop()
        return {}

    def _break(self, _params: _Json) -> _Json:
        run = self._run_to_end()
        if run is not None:
            run.request_break()
        return {}

    def _run_to_end(self) -> Run | None:
        """The run that a command asks to end. A run that waited goes on to its end: it takes
        no other command from here on."""
        with self._state_lock:
            self._ending = True
            if self._state == "paused":
                self._state = "running"
            return self._run

    def _run_event(self, method: str, params: _Json) -> None:
        """An event of a run. The session is paused before the host hears that the run
        waits, so the next command of the host is allowed."""
        # A run that stands in the IDE of the user is busy there: it takes no command.
        if method == "paused" and params["reason"] != "code_breakpoint":
            with self._state_lock:
                if self._ending:
                    # The run was asked to end just before it began to wait: it goes on.
                    return
                self._state = "paused"
        self._event(method, params)

    def _start_recording(self, params: _Json) -> _Json:
        with self._state_lock:
            # A run that waits: the recording is made in its browser, on its thread.
            run = self._run if self._state == "paused" else None
        try:
            folder = Path(tempfile.mkdtemp(prefix="recording-", dir=self._session_folder()))
        except OSError:
            raise _Refusal(
                "file_not_readable", "The folder of the recording could not be made."
            ) from None
        recording = Recording(
            folder,
            url=params.get("url"),
            screenshots=params.get("screenshots", True),
            wait_for_user=params.get("wait_for_user", False),
        )
        if run is not None:
            shared = run
            with self._state_lock:
                self._state, self._recording = "recording", recording
            self._after = lambda: shared.do(
                lambda: self._record(recording, lambda: shared.live.record(recording), "paused")
            )
            return {}
        headless = not params.get("headed", True)
        # The browser that the host names: the test case it edits may be new, or changed since
        # it was loaded. Without one, the browser of the loaded test case, or the default one.
        named: Any = params.get("browser")
        if named is None and self._case is not None:
            of_case: Any = self._case.logic["settings"]
            named = of_case["browser"]
        settings = web.BrowserSettings(headless=headless)
        if named is not None:
            settings = web.BrowserSettings.of_testcase(named, headless=headless)
        # Nothing of the browser starts here: it lives on the thread of the recording.
        session = web.WebSession(settings)
        live = LiveBrowser(session, self._event)
        thread = threading.Thread(
            target=self._record,
            args=(recording, lambda: _record_alone(recording, session, live), "idle"),
            name="alyvix-recording",
            daemon=True,
        )
        with self._state_lock:
            self._state, self._recording, self._thread = "recording", recording, thread
            self._live = live
        # The answer goes out before the first event of the recording.
        self._after = thread.start
        return {}

    def _stop_recording(self, _params: _Json) -> _Json:
        with self._state_lock:
            recording = self._recording
        if recording is not None:
            recording.request_stop()
        return {}

    def _inspect(self, work: Callable[[LiveBrowser], _Json]) -> _Json:
        """Do a command of the inspector on the thread of the open browser, and wait for
        it there for a limited time."""
        with self._state_lock:
            live = self._live if self._run is None else self._run.live
        if live is None:
            raise _Refusal("wrong_state", "The command is not allowed now.")
        try:
            return live.call(lambda: work(live), _BROWSER_WAIT_S)
        except BrowserNotReady:
            raise _Refusal(
                "browser_not_ready", "The browser did not answer in time. Try again."
            ) from None
        except web.WebFailure as failure:
            name = "locator_invalid" if failure.code == "locator_invalid" else "browser_not_ready"
            raise _Refusal(name, failure.message) from None

    def _shutdown(self, _params: _Json) -> _Json:
        self._end_run()
        return {}

    # A run -----------------------------------------------------------------------------------

    def _execute(self, run: Run) -> None:
        """The thread of a run."""
        finished: _Json
        try:
            outcome = run.execute()
        except Exception:
            # The last safety net of the thread: the host must always get `run.finished`.
            _LOG.exception("the run ended with an error of the program")
            finished = {
                "run_id": str(run.run_id),
                "exit": "failed",
                "state": 3,
                "duration_us": 0,
                "error_code": "internal_error",
                "error_message": _INTERNAL,
            }
        else:
            finished = {
                "run_id": str(outcome.run_id),
                "exit": outcome.exit,
                "state": outcome.state,
                "duration_us": outcome.duration_us,
            }
            if outcome.error_code is not None:
                finished["error_code"] = outcome.error_code
                finished["error_message"] = outcome.error_message or ""
            if outcome.report_path is not None:
                finished["report_path"] = str(outcome.report_path)
        with self._state_lock:
            self._state, self._run = "idle", None
        self._event("run.finished", finished)

    def _record(self, recording: Recording, record: Callable[[], str], after: str) -> None:
        """Make a recording with `record`, on the thread of its browser, and tell the host
        how it ended. `after` is the state of the session then."""
        finished: _Json
        try:
            finished = {"reason": record()}
        except web.WebFailure as failure:
            finished = {"reason": "failed", "error_message": failure.message}
        except Exception:
            # The last safety net of the thread: the host must always get `record.finished`.
            _LOG.exception("the recording ended with an error of the program")
            finished = {"reason": "failed", "error_message": _INTERNAL}
        with self._state_lock:
            self._state, self._recording, self._live = after, None, None
        self._event("record.finished", finished)

    def _end_run(self) -> None:
        """Ask the run or the recording to stop, and wait for its end for a limited time. A
        thread that does not end in that time ends with the process."""
        with self._state_lock:
            run, recording, thread = self._run, self._recording, self._thread
            self._ending = True
        if run is not None:
            run.request_stop()
        if recording is not None:
            recording.request_stop()
        if thread is not None and thread.is_alive():
            thread.join(_SHUTDOWN_WAIT_S)

    def _wanted_pictures(self, items: Sequence[_Json]) -> dict[str, pictures.Captured | None]:
        """The screenshots that `save` asks for, by their id: a new picture, or None for one
        that the file has already. A new picture is a file that this session wrote: a host
        cannot make the runtime read another file of the machine. A picture that cannot be
        taken does not stop the save: the file keeps the one it has under that id, if any."""
        wanted: dict[str, pictures.Captured | None] = {}
        for item in items:
            name: str = item["id"]
            if name in wanted:
                raise _Refusal(
                    None,
                    "The parameters of the command are not valid: a screenshot is there twice.",
                    code=protocol.INVALID_PARAMS,
                )
            if "path" not in item:
                wanted[name] = None
                continue
            path = self._session_file(item["path"])
            if path is None:
                # Never read. A host that started the runtime again still has old paths.
                _LOG.warning("the picture of the screenshot %s is not of this session", name)
                wanted[name] = None
                continue
            details: _Json = {}
            if "control_rect" in item:
                details["control_rect"] = item["control_rect"]
            try:
                details["captured_at"] = _utc(path.stat().st_mtime)
                png = path.read_bytes()
            except OSError:
                _LOG.warning("the picture of the screenshot %s is not there any more", name)
                wanted[name] = None
                continue
            details["context"] = item["context"]
            wanted[name] = pictures.Captured(png, details)
        return wanted

    def _read_screenshot(self, params: _Json) -> _Json:
        name: str = params["id"]
        try:
            picture = pictures.read(self._loaded(), name)
        except StoreError:
            _LOG.warning("the screenshot %s could not be read", name, exc_info=True)
            raise _Refusal(
                "archive_invalid", "The picture cannot be read: the file is damaged."
            ) from None
        if picture is None:
            raise _Refusal("not_found", "The test case has no screenshot with this id.")
        try:
            folder = self._session_folder() / "stored"
            folder.mkdir(exist_ok=True)
            # The name has a prefix: an id alone can be a name that Windows does not allow.
            path = folder / f"screenshot-{name}.png"
            path.write_bytes(pictures.png_of(picture))
        except OSError:
            raise _Refusal("file_not_readable", "The picture could not be written.") from None
        return {"path": str(path), "width": picture.width, "height": picture.height}

    def _report_picture(self, params: _Json) -> _Json:
        """A picture of the report loaded last, as a new PNG file of the session folder: a
        screenshot of the run by its frame, or a definition screenshot of the test case that
        ran by its id."""
        found = self._loaded_report()
        try:
            if "frame" in params:
                picture = _run_picture(found, params["frame"])
            else:
                picture = _definition_picture(found, params["id"])
        except StoreError:
            _LOG.warning("a picture of the report could not be read", exc_info=True)
            raise _Refusal(
                "archive_invalid", "The picture cannot be read: the report is damaged."
            ) from None
        if picture is None:
            raise _Refusal("not_found", "The report has no such picture.")
        path = self._report_file("picture.png", pictures.png_of(picture))
        return {"path": str(path), "width": picture.width, "height": picture.height}

    def _report_artifact(self, params: _Json) -> _Json:
        """An artifact of the report loaded last, as a new file of the session folder."""
        name: str = params["name"]
        data = self._loaded_report().archive.get(report.ARTIFACTS + name)
        if data is None:
            raise _Refusal("not_found", "The report has no artifact with this name.")
        path = self._report_artifacts.get(name)
        if path is None or not path.is_file():
            path = self._report_artifacts[name] = self._report_file(name, data)
        return {"path": str(path), "size": len(data)}

    def _report_network(self, _params: _Json) -> _Json:
        try:
            found = report.network_log(self._loaded_report())
        except report.ArchiveError:
            _LOG.warning("the network log of a report could not be read", exc_info=True)
            raise _Refusal(
                "archive_invalid", "The network log cannot be read: the report is damaged."
            ) from None
        if found is None:
            raise _Refusal("not_found", "The report has no network log.")
        return {"requests": found.requests, "truncated": found.truncated}

    def _loaded_report(self) -> report.Report:
        if self._report is None:
            raise _Refusal("not_found", "No report is loaded.")
        return self._report

    def _report_file(self, name: str, data: bytes) -> Path:
        """A new file of the session folder with `data`. The name has a part of its own: the
        host may still hold the path of a file of another report."""
        try:
            folder = self._session_folder() / "report"
            folder.mkdir(exist_ok=True)
            path = folder / f"{uuid4().hex}-{name}"
            path.write_bytes(data)
        except OSError:
            raise _Refusal("file_not_readable", "The file could not be written.") from None
        return path

    def _capture(self, _params: _Json) -> _Json:
        """A picture of the page of the open browser, as a new file of the session folder."""
        taken = self._inspect(LiveBrowser.picture)
        png: bytes = taken["png"]
        try:
            size = Picture.from_png(png)
        except StoreError:
            _LOG.warning("a picture of the page could not be read", exc_info=True)
            raise _Refusal("file_not_readable", "The picture could not be written.") from None
        return {
            "path": str(self._captured(png)),
            "width": size.width,
            "height": size.height,
            "context": taken["context"],
        }

    def _capture_report(self, params: _Json) -> _Json:
        """A picture of a step of a report file, as a new captured picture of the session
        folder, with the capture context that the report tells."""
        try:
            found = report.read(Path(params["path"]))
        except FileNotFoundError:
            raise _Refusal("file_not_found", "The file does not exist.") from None
        except OSError:
            raise _Refusal("file_not_readable", "The file could not be read.") from None
        except report.ArchiveError as error:
            raise _archive_refusal(error) from None
        span = next((span for span in found.spans if span["span_id"] == params["span_id"]), None)
        frame = None if span is None else span.get("screenshots", {}).get(params["role"])
        try:
            picture = None if frame is None else _run_picture(found, frame)
        except StoreError:
            _LOG.warning("a picture of a report could not be read", exc_info=True)
            raise _Refusal(
                "archive_invalid", "The picture cannot be read: the report is damaged."
            ) from None
        if picture is None:
            raise _Refusal(
                "not_found",
                "The report has no picture of this step for this moment. Choose a step that "
                "shows a picture in the report.",
            )
        if picture.width * picture.height > _MAX_CAPTURE_PIXELS:
            raise _Refusal(
                "picture_too_large",
                f"The picture is {picture.width} by {picture.height} pixels: a vision node can "
                "be drawn on a picture of at most 33,177,600 pixels (7680 by 4320). Choose a "
                "picture of a run with a smaller viewport or scale factor.",
            )
        context, missing = _report_context(found, picture)
        return {
            "path": str(self._captured(pictures.png_of(picture))),
            "width": picture.width,
            "height": picture.height,
            "context": context,
            "missing": missing,
        }

    def _captured(self, png: bytes) -> Path:
        """A new file of `captured/` in the session folder, with a PNG picture."""
        try:
            folder = self._session_folder() / "captured"
            folder.mkdir(exist_ok=True)
            # A name of its own: the host may still hold the path of an earlier picture.
            path = folder / f"capture-{uuid4().hex}.png"
            path.write_bytes(png)
        except OSError:
            _LOG.warning("a captured picture could not be kept", exc_info=True)
            raise _Refusal("file_not_readable", "The picture could not be written.") from None
        return path

    def _test_vision(self, params: _Json) -> _Json:
        config: _Json = params["config"]
        schema = spec.descriptors()["vision.object"]["config_schema"]
        if not Draft202012Validator(schema).is_valid(config):
            raise _Refusal(
                "components_invalid",
                "The components are not written as a vision object needs them.",
            )
        scale: float = params.get("scaling_factor", 1.0)
        if "image_path" in params:
            image = self._session_picture(params["image_path"])
        else:
            # The page as it is now, with the scale of its browser.
            taken = self._capture({})
            image = self._session_picture(taken["path"])
            scale = taken["context"]["device_scale_factor"]
        definition: Picture | None = None
        if "definition_path" in params:
            try:
                definition = Picture.from_png(self._session_picture(params["definition_path"]))
            except StoreError:
                raise _Refusal(
                    "image_invalid", "The picture is not a PNG image that can be read."
                ) from None
        case = self._case

        def stored(name: str) -> bytes | None:
            return None if case is None else case.archive.get(testcase.TEMPLATE_FOLDER + name)

        components: list[_Json] = config["components"]
        try:
            return vision.detect(
                components, image, vision.templates(components, definition, stored), scale
            )
        except VisionFailure as failure:
            raise _Refusal(failure.code, failure.message, component=failure.component) from None

    def _suggest(self, params: _Json) -> _Json:
        image = self._session_picture(params["image_path"])
        try:
            return vision.suggest(image, params.get("scaling_factor", 1.0))
        except VisionFailure as failure:
            raise _Refusal(failure.code, failure.message) from None

    def _session_file(self, given: str) -> Path | None:
        """The path of a file that this session wrote; None for any other path: a host cannot
        make the runtime read another file of the machine."""
        try:
            path = Path(given).resolve()
            inside = self._pictures is not None and path.is_relative_to(self._pictures)
        except (OSError, ValueError):
            inside = False
        return path if inside else None

    def _session_picture(self, given: str) -> bytes:
        """The bytes of a picture of the session folder, for a command that needs them."""
        path = self._session_file(given)
        try:
            if path is not None:
                return path.read_bytes()
        except OSError:
            _LOG.warning("a picture of the session could not be read", exc_info=True)
        raise _Refusal("not_found", "The picture is not a file of this session.")

    def _session_folder(self) -> Path:
        """The folder of the pictures of this session; made when the first one is needed."""
        if self._pictures is None:
            try:
                # Resolved, so that the paths that `save` gets back can be compared with it.
                self._pictures = Path(tempfile.mkdtemp(prefix="alyvix-session-")).resolve()
            except OSError:
                raise _Refusal(
                    "file_not_readable", "The folder of the pictures could not be made."
                ) from None
        return self._pictures

    def _forget_pictures(self) -> None:
        """Remove the pictures of the session."""
        folder, self._pictures = self._pictures, None
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    def _loaded(self) -> testcase.Testcase:
        if self._case is None:
            raise _Refusal("not_found", "No test case is loaded.")
        return self._case

    # Messages --------------------------------------------------------------------------------

    def _event(self, method: str, params: _Json) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _answer(self, request_id: int | None, refusal: _Refusal) -> None:
        error: _Json = {"code": refusal.code, "message": refusal.message}
        if refusal.name is not None:
            error["data"] = {"code": refusal.name}
            if refusal.problems:
                error["data"]["problems"] = _problems(refusal.problems)
            if refusal.component is not None:
                error["data"]["component_id"] = refusal.component
        self._send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def _send(self, message: _Json) -> None:
        with self._write_lock:
            if not self._writable:
                return
            try:
                protocol.write_message(self._writer, message)
            except OSError:
                # The host closed its side: the reading loop ends the session.
                self._writable = False
                _LOG.warning("the host does not read the messages any more")


def _record_alone(recording: Recording, session: web.WebSession, live: LiveBrowser) -> str:
    """Make a recording in a browser of its own, which is closed at the end."""
    try:
        return live.record(recording)
    finally:
        live.close()
        session.close()


def _problems(issues: Sequence[flow.Issue]) -> list[_Json]:
    problems: list[_Json] = []
    for issue in issues:
        problem: _Json = {"severity": "error", "code": issue.code, "message": issue.message}
        for key, value in (("graph", issue.graph), ("node", issue.node), ("pin", issue.pin)):
            if value is not None:
                problem[key] = value
        problems.append(problem)
    return problems


def _archive_refusal(error: testcase.ArchiveError) -> _Refusal:
    if error.kind == "newer_format":
        return _Refusal("format_too_new", f"The file cannot be opened: {error}.")
    return _Refusal("archive_invalid", f"The file cannot be used: {error}.")


def _document(archive: Archive, path: str) -> _Json:
    data = archive.get(path)
    try:
        document = testcase.read_json(data) if data is not None else None
    except ValueError:
        document = None
    if not isinstance(document, dict):
        raise _Refusal("archive_invalid", "The file cannot be used: an entry is not valid JSON.")
    return document


def _utc(seconds: float) -> str:
    """A time of the clock of the machine, as the documents of the format write it."""
    moment = datetime.fromtimestamp(seconds, UTC)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _content(
    kind: str, archive: Archive, logic: _Json, layout: _Json | None, prefix: str = ""
) -> _Json:
    """The answer to `load`. `prefix` is where the entries of the test case are in the archive."""
    manifest = _document(archive, _MANIFEST)
    code = _code_files(archive, prefix)
    listed = archive.get(prefix + testcase.REQUIREMENTS_ENTRY)
    requirements = None if listed is None else listed.decode(errors="replace")
    templates = testcase.templates_of(archive, prefix)
    result: _Json = {
        "kind": kind,
        "manifest": manifest,
        "testcase": logic,
        # A test case without a layout has no node placed yet.
        "layout": layout or {"format": manifest["format"], "graphs": {}, "functions": {}},
        "code": code,
        "problems": _problems(flow.check(logic, code, templates, requirements)),
    }
    if requirements is not None:
        result["requirements"] = requirements
    if archive.get(prefix + _SCREENSHOTS) is not None:
        result["screenshots"] = _document(archive, prefix + _SCREENSHOTS)
    # A host gets only documents that follow their schema: it could not show the others.
    error = best_match(spec.validator_for(_SCHEMA + "result:load").iter_errors(result))
    if error is not None:
        place = "/".join(str(step) for step in error.absolute_path)
        raise _Refusal(
            "archive_invalid",
            "The file cannot be used: it is not written as its format asks. "
            f"'{place}' {spec.wrong(error)}.",
        )
    return result


def _report_content(found: report.Report) -> _Json:
    """A report gives the test case that ran and what the run did, to look at and to replay:
    the loaded test case stays the one that `save` and `run` work on."""
    archive = found.archive
    logic = _document(archive, _IN_REPORT + "testcase.json")
    stored = archive.get(_IN_REPORT + "layout.json")
    layout = None if stored is None else _document(archive, _IN_REPORT + "layout.json")
    # The copy is brought to the format and the node versions of today, in memory only, so
    # that a host can show a report of an older Alyvix: its pins have the names of today.
    # The lines of the run keep the names the run wrote.
    written = logic.get("format")
    if type(written) is int and written >= 1:
        migrate(logic, layout, written)
    result = _content("report", archive, logic, layout, _IN_REPORT)
    # Added after the check of the answer: the reader of the report checked every line.
    result["report"] = {
        "run": found.run,
        "spans": found.spans,
        "flow": found.flow,
        "values": found.values,
        "log": found.logs,
        "artifacts": sorted(
            path.removeprefix(report.ARTIFACTS)
            for path in archive.paths()
            if path.startswith(report.ARTIFACTS)
        ),
        "pictures": archive.get(report.SCREENSHOTS_ENTRY) is not None,
    }
    return result


def _run_picture(found: report.Report, frame: int) -> Picture | None:
    """A screenshot of the run. Raises `StoreError` for a store that cannot be read."""
    data = found.archive.get(report.SCREENSHOTS_ENTRY)
    if data is None:
        return None
    store = Store(data)
    return store.rebuild(frame) if frame < len(store) else None


def _report_context(found: report.Report, picture: Picture) -> tuple[_Json, list[str]]:
    """The capture context of a picture of a run, as far as the report tells it, and the
    members that a definition screenshot needs and the report does not tell. Nothing is
    guessed: a member that the run may have changed before the picture is left out."""
    context: _Json = {
        "operating_system": found.run["platform"],
        # The runtime that captures a picture names it from the system in the same way.
        "font_rendering": FONT_RENDERING[found.run["platform"]],
    }
    browser = found.run.get("browser")
    if browser is not None:
        context["browser_engine"] = browser["engine"]
        context["browser_version"] = browser["version"]
        viewport, scale = browser["viewport"], browser["device_scale_factor"]
        # `run.json` has the browser as the run ended: a step may have changed the viewport,
        # so it tells the picture only when it gives the size of the picture.
        size = (round(viewport["width"] * scale), round(viewport["height"] * scale))
        if size == (picture.width, picture.height):
            context["viewport"] = viewport
            context["device_scale_factor"] = scale
    settings = _browser_settings(found)
    if settings is not None:
        context["locale"] = settings["locale"]
        # A browser without a colour scheme of the test case is light.
        context["color_scheme"] = settings.get("color_scheme", "light")
    index = spec.schemas()["screenshots-index.schema.json"]
    required: list[str] = index["$defs"]["captureContext"]["required"]
    return context, [name for name in required if name not in context]


def _browser_settings(found: report.Report) -> _Json | None:
    """The browser settings of the test case that ran, when they tell the locale and the
    colour scheme of every picture of the run: None when the copy of the test case does not
    follow its schema, or when one of its nodes can change them."""
    data = found.archive.get(_IN_REPORT + "testcase.json")
    try:
        logic: _Json = testcase.read_json(data or b"")
    except ValueError:
        return None
    if not spec.validator_for("testcase.schema.json").is_valid(logic):
        return None
    graphs = [*logic["graphs"].values(), *logic["functions"].values()]
    if any(node["type"] in _CONTEXT_CHANGERS for graph in graphs for node in graph["nodes"]):
        return None
    settings: _Json = logic["settings"]["browser"]
    return settings


def _definition_picture(found: report.Report, screenshot_id: str) -> Picture | None:
    """A definition screenshot of the test case that ran, as the report keeps it. Raises
    `StoreError` for a store that cannot be read."""
    copy = Archive.new_testcase()
    folder = _IN_REPORT + pictures.FOLDER
    for entry in found.archive.paths():
        data = found.archive.get(entry)
        if entry.startswith(folder) and data is not None:
            copy.insert(entry.removeprefix(_IN_REPORT), data)
    return pictures.read(testcase.Testcase(copy, {}, None), screenshot_id)


def _code_files(archive: Archive, prefix: str = "") -> dict[str, str]:
    files: dict[str, str] = {}
    for entry in archive.paths():
        path = entry.removeprefix(prefix)
        data = archive.get(entry)
        if data is not None and entry.startswith(prefix) and testcase.CODE_FILE.fullmatch(path):
            try:
                files[path] = data.decode()
            except UnicodeDecodeError:
                raise _Refusal(
                    "archive_invalid", "The file cannot be used: a code file is not text."
                ) from None
    return files
