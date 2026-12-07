# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""One run of a test case: what the `alyvix run` command and the `run` command of a session
both do. The test case is validated and compiled, then the interpreter runs it with the
recorder of the measures and a browser session; the browser is closed when the run is over,
and the report file is written when a folder for it was given.

The texts of the secrets of a run are masked in everything that leaves it: the recorder masks
its lines and events, the run masks the failure it gives back, and the technical log of the
process masks them in every record from the start of the run on.
"""

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from alyvix import flow, nodes, perf, report, spec, web
from alyvix.nodes.code import CodeFiles
from alyvix.report import new_run_id
from alyvix.testcase import Testcase

__all__ = ["CAPABILITIES", "Outcome", "Run", "RunOptions", "RunRefused", "new_run_id"]

_LOG: Final = logging.getLogger(__name__)
# What this process can give to the nodes of a test case.
CAPABILITIES: Final = ("browser", "network", "filesystem")


class RunRefused(Exception):
    """The run cannot start: nothing was executed. `message` is safe to show to a user."""

    def __init__(self, code: str, message: str, problems: Sequence[flow.Issue] = ()) -> None:
        super().__init__(message)
        # testcase_invalid, capability_missing or arguments_invalid.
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
    # True: the browser shows its window.
    headed: bool = False
    # Where the report file is written; None: no report file.
    report_dir: Path | None = None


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
        problems = flow.check(case.logic, code)
        if problems:
            raise RunRefused(
                "testcase_invalid", "The test case has problems and cannot run.", problems
            )
        descriptors = spec.descriptors()
        missing = sorted(set(flow.capabilities(case.logic, descriptors)) - set(CAPABILITIES))
        if missing:
            raise RunRefused(
                "capability_missing",
                f"This machine cannot give what the test case needs: {', '.join(missing)}.",
            )
        self.run_id = run_id
        self._case = case
        self._options = options
        self._emit = emit
        self._announced = False
        try:
            program = flow.compile_testcase(case.logic)
        except flow.ProgramError as error:
            raise RunRefused("testcase_invalid", error.message) from None
        self._recorder = perf.SpanRecorder(
            program,
            descriptors,
            name=options.testcase_name,
            emit=self._forward,
            secrets=options.secrets.values(),
        )
        # The document follows its schema: it was checked above.
        settings: Any = case.logic["settings"]
        self._session = web.WebSession(
            web.BrowserSettings.of_testcase(settings["browser"], headless=not options.headed),
            log=self._recorder.runtime_log,
        )
        try:
            self._interpreter = flow.Interpreter(
                program,
                descriptors,
                nodes.builtin(),
                arguments=options.arguments,
                secrets=options.secrets,
                observer=self._recorder,
                services={
                    perf.SpanRecorder: self._recorder,
                    web.WebSession: self._session,
                    CodeFiles: CodeFiles(
                        code, declared_from_code=settings["measures"]["declared_from_code"]
                    ),
                },
            )
        except flow.ProgramError as error:
            raise RunRefused("arguments_invalid", error.message) from None

    def execute(self) -> Outcome:
        _TECHNICAL_LOG.hide(self._options.secrets)
        try:
            result = self._interpreter.run()
            # A closed session does not know its browser any more.
            browser = self._session.info()
        finally:
            self._session.close()
        recorder = self._recorder
        if result.error_message is not None:
            result = replace(result, error_message=recorder.mask(result.error_message))
        return Outcome(
            run_id=self.run_id,
            exit=recorder.exit,
            state=recorder.state,
            # The first span is the run.
            duration_us=recorder.spans[0]["duration_us"],
            error_code=result.error_code,
            error_message=result.error_message,
            report_path=self._write_report(result, browser),
        )

    def _write_report(
        self, result: flow.RunResult, browser: Mapping[str, Any] | None
    ) -> Path | None:
        """The path of the report file; None when none was asked or it could not be written.
        A run that ended keeps its exit also without its file."""
        options = self._options
        if options.report_dir is None:
            return None
        try:
            options.report_dir.mkdir(parents=True, exist_ok=True)
            return report.write(
                self._case,
                self._recorder,
                result,
                run_id=self.run_id,
                name=options.testcase_name,
                trigger=options.trigger,
                arguments=options.arguments,
                secrets=options.secrets,
                browser=browser,
                folder=options.report_dir,
            )
        except (OSError, report.ArchiveError):
            _LOG.exception("the report file could not be written")
            self._recorder.runtime_log("error", "The report file could not be written.")
            return None

    def request_stop(self) -> None:
        """End the run; the `exit` graph still runs. Safe from any thread."""
        self._interpreter.request_stop()

    def request_break(self) -> None:
        """End the run as a failure: `fail` runs, then `exit`. Safe from any thread."""
        self._interpreter.request_break()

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
