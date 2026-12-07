# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""One run of a test case: what the `alyvix run` command and the `run` command of a session
both do. The test case is validated and compiled, then the interpreter runs it with the
recorder of the measures and a browser session; the browser is closed when the run is over.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4

from alyvix import flow, nodes, perf, spec, web
from alyvix.testcase import Testcase

# What this process can give to the nodes of a test case.
CAPABILITIES: Final = ("browser", "network", "filesystem")


def new_run_id() -> UUID:
    # shortcut: a random identifier; the time-ordered one of the native module takes its
    # place when the report writer brings it (task P2-09).
    return uuid4()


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
    # manual, schedule or editor.
    trigger: str = "manual"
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
        problems = flow.check(case.logic)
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
        self._testcase_id = case.manifest.testcase_id
        self._emit = emit
        self._announced = False
        try:
            program = flow.compile_testcase(case.logic)
        except flow.ProgramError as error:
            raise RunRefused("testcase_invalid", error.message) from None
        self._recorder = perf.SpanRecorder(
            program, descriptors, name=options.testcase_name, emit=self._forward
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
                services={perf.SpanRecorder: self._recorder, web.WebSession: self._session},
            )
        except flow.ProgramError as error:
            raise RunRefused("arguments_invalid", error.message) from None

    def execute(self) -> Outcome:
        try:
            result = self._interpreter.run()
        finally:
            self._session.close()
        recorder = self._recorder
        return Outcome(
            run_id=self.run_id,
            exit=recorder.exit,
            state=recorder.state,
            # The first span is the run.
            duration_us=recorder.spans[0]["duration_us"],
            error_code=result.error_code,
            error_message=result.error_message,
            report_path=None,
        )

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
                    "testcase_id": str(self._testcase_id),
                    "started_at": flow.to_text(self._recorder.started_at),
                },
            )
        self._emit(event, record)
