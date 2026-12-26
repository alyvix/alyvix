# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Breakpoints in the code files of a debug run.

The code of the test case runs without a debugger. A line monitor of the interpreter
(`sys.monitoring`) watches for the marked lines and costs nothing on the others. When a marked
line is reached, the debug server of `debugpy` starts on a loopback port, the host is told
where the IDE of the user attaches, and the thread of the run is stopped on that very line.
From there the user works in the IDE; the run goes on when the IDE lets it. Every time the
code of the run stands in the IDE (on a marked line, on a breakpoint that the user set in
the IDE, on the line after a step), the clocks of the run stand still and the host is told.

`debugpy.breakpoint()` stops one line late and in the calling function, so the thread is
suspended with two functions of the debugger that are not public, and the wait of the
debugger for the user is wrapped.

The session is the program of the host, and the IDE only visits it. An IDE that is told to
stop can ask the debugger to end the program that it debugs: that request is changed into
"let the code go on and leave" (`_leave_when_told_to_end`). A debug server that an IDE
visited and left is not used again: for a while it can refuse the next IDE, or take it and
drop it, and the debugger may close it by itself. The next marked line starts a new server on
a new port (`_listening`). These use parts of the debugger that are not public, as the
suspension does. The version of `debugpy` is pinned exactly, and a test fails when these
parts change.
"""

import os
import sys
import threading
from collections.abc import Callable
from types import CodeType, FrameType, TracebackType
from typing import Any, Final, Literal, Self

from alyvix.flow.code import apart, code_context

# The tool ids 0, 1, 2 and 5 have a fixed meaning (debugger, coverage, profiler, optimiser).
_TOOL: Final = 3
_LOOPBACK: Final = "127.0.0.1"
# How often the wait for the IDE looks whether the run was asked to end.
_ATTACH_POLL_S: Final = 0.05
# The debug server of this process: its port once it listens, and whether an IDE was seen
# attached to it.
_server_lock: Final = threading.Lock()
_server_port: int | None = None
_server_visited = False
# The line monitor of the debug run that is going on: the wait of the debugger asks it.
_monitor: "CodeBreakpoints | None" = None

# What a stop on a line tells: "attach" with the file, the line and the port when the IDE
# must come, then "stopped" and "resumed".
type Moment = Literal["attach", "stopped", "resumed"]


class CodeBreakpoints:
    """The line monitor of one debug run. It is a context manager for the time the run
    lasts, on the thread of the run; `set` and `cancel` are safe from any thread."""

    def __init__(
        self,
        tell: Callable[[Moment, str, int, int], None],
        hold: Callable[[Callable[[], None]], None],
    ) -> None:
        """`tell` gets a moment of a stop with the file, the line and the port. `hold` does
        a piece of work while the clocks of the run stand still: the time in the IDE is in
        no measure."""
        self._tell = tell
        self._hold = hold
        self._lines: frozenset[tuple[str, int]] = frozenset()
        self._thread: threading.Thread | None = None
        self._cancelled = threading.Event()
        # The clocks stand still already: `hold` is not made to be entered twice.
        self._held = False

    def set(self, lines: frozenset[tuple[str, int]]) -> None:
        """Replace the marked lines, given as (file name of the compiled code, line)."""
        self._lines = lines
        if self._thread is not None:
            # A line that was found not marked is asked about again.
            sys.monitoring.restart_events()

    def cancel(self) -> None:
        """The run was asked to end: stop on no line any more, and wait for no IDE."""
        self._cancelled.set()

    def __enter__(self) -> Self:
        monitoring = sys.monitoring
        monitoring.use_tool_id(_TOOL, "alyvix-code-breakpoints")
        monitoring.register_callback(_TOOL, monitoring.events.LINE, self._on_line)
        monitoring.set_events(_TOOL, monitoring.events.LINE)
        self._thread = threading.current_thread()
        global _monitor
        _monitor = self
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        global _monitor
        _monitor = None
        self._thread = None
        monitoring = sys.monitoring
        monitoring.set_events(_TOOL, 0)
        monitoring.register_callback(_TOOL, monitoring.events.LINE, None)
        monitoring.free_tool_id(_TOOL)

    def _on_line(self, code: CodeType, line: int) -> object:
        file = code.co_filename
        if (file, line) not in self._lines:
            # Never call again for this line: it costs nothing after its first run.
            return sys.monitoring.DISABLE
        if self._cancelled.is_set() or not self._runs_here():
            return None
        frame = sys._getframe(1)
        self._off_the_clocks(lambda: self._stop(frame, file, line))
        return None

    def _runs_here(self) -> bool:
        """Whether this thread is the one of the run, or the one of a script of it that runs
        apart."""
        return threading.current_thread() is self._thread or (self._thread is not None and apart())

    def _off_the_clocks(self, work: Callable[[], None]) -> None:
        if self._held:
            work()
            return
        self._held = True
        try:
            self._hold(work)
        finally:
            self._held = False

    def stand(self, wait: Callable[[], None], frame: FrameType) -> None:
        """A thread of the run stands in the IDE until `wait` returns: the clocks stand still
        meanwhile, and the host is told when the stop begins and when it ends."""
        file, line = frame.f_code.co_filename, frame.f_lineno
        port = _server_port or 0

        def told() -> None:
            self._tell("stopped", file, line, port)
            try:
                wait()
            finally:
                self._tell("resumed", file, line, port)

        self._off_the_clocks(told)

    def _stop(self, frame: FrameType, file: str, line: int) -> None:
        # The debugger warns that it cannot stop inside the modules built into Python. The
        # code of a test case is never one of them.
        os.environ.setdefault("PYDEVD_DISABLE_FILE_VALIDATION", "1")
        import debugpy
        from debugpy.server import api

        port = _listening()
        if not debugpy.is_client_connected():
            self._tell("attach", file, line, port)
            # Not `debugpy.wait_for_client`: it can be cancelled only once it has begun.
            while not debugpy.is_client_connected():
                if self._cancelled.wait(_ATTACH_POLL_S):
                    return
                if _debugger() is None:
                    # The debug server closed while the IDE was awaited (an IDE that left a
                    # moment ago can take it down): the IDE is asked to a new one.
                    port = _listening()
                    self._tell("attach", file, line, port)
        _visited()
        _watch_the_stops()
        # The debugger must follow this thread, or a step after the stop would not stop again.
        api._settrace(  # type: ignore[no-untyped-call]
            suspend=False, trace_only_current_thread=True, patch_multiprocessing=False
        )
        _suspend(frame)


def _visited() -> None:
    """An IDE is attached to the debug server now."""
    global _server_visited
    with _server_lock:
        _server_visited = True


def _listening() -> int:
    """The port of a debug server of this process that an IDE can attach to. The server starts
    when it is first needed. A new one starts when the debugger closed it (it does so when its
    link to the IDE breaks), and when the IDE that was attached to it is gone: such a server
    may not take the next IDE. The operating system chooses a free port, and only this machine
    can reach it."""
    global _server_port, _server_visited
    with _server_lock:
        import debugpy

        left = _server_visited and not debugpy.is_client_connected()
        if _server_port is None or _debugger() is None or left:
            from debugpy.server import api

            if left and _debugger() is not None:
                # The debugger that the IDE left has not closed by itself: it ends here, and
                # its debug server with it. Its module is found once `api` is imported.
                import pydevd  # type: ignore[import-not-found]

                pydevd.stoptrace()
            _server_visited = False
            _leave_when_told_to_end()
            # The programs that the code of a test case starts are not debugged. The debugger
            # would start each of them, its own server too, with a link to the IDE.
            debugpy.configure(subProcess=False)
            # The debugger refuses a second start in a process, also when its server is gone.
            api.listen.called = False
            _server_port = debugpy.listen((_LOOPBACK, 0))[1]
        return _server_port


def _leave_when_told_to_end() -> None:
    """An IDE can tell the debugger to end the program that it debugs: the "Stop" of an IDE
    does it. Here that program is the session of the host, which the IDE did not start, so
    the debugger only lets the code go on and leaves, as when the IDE disconnects."""
    # An internal module of the debugger: see the docstring of this module.
    from _pydevd_bundle.pydevd_api import PyDevdAPI  # type: ignore[import-not-found]

    def leave(api: Any, debugger: Any) -> None:
        api.request_disconnect(debugger, resume_threads=True)

    PyDevdAPI.request_terminate_process = leave


def _debugger() -> Any:
    """The debugger of this process, once its debug server listens."""
    # An internal module of the debugger: see the docstring of this module.
    from _pydevd_bundle.pydevd_constants import (  # type: ignore[import-not-found]
        get_global_debugger,
    )

    return get_global_debugger()


# Whether this thread stands in a stop that was told.
_standing: Final = threading.local()


def _watch_the_stops() -> None:
    """Wrap the wait of the debugger for the user, once in a process: a stop of a thread of
    the debug run that is going on is given to its line monitor."""
    debugger = _debugger()
    wait = debugger.do_wait_suspend
    if getattr(wait, "watched", False):
        return

    def watched(thread: threading.Thread, frame: FrameType, *more: Any) -> None:
        monitor = _monitor
        if (
            monitor is None
            # Outside the code of a node there is no node to tell the host about.
            or code_context() is None
            or not monitor._runs_here()
            # The debugger calls itself again from inside a stop: that stop is told already.
            or getattr(_standing, "now", False)
        ):
            wait(thread, frame, *more)
            return
        _standing.now = True
        try:
            monitor.stand(lambda: wait(thread, frame, *more), frame)
        finally:
            _standing.now = False

    watched.watched = True  # type: ignore[attr-defined]
    debugger.do_wait_suspend = watched


def _suspend(frame: FrameType) -> None:
    """Stop the attached debugger in `frame`, on the line that is about to run, as the
    debugger does for its own breakpoints. Returns when the user lets the code go on."""
    # An internal module of the debugger: see the docstring of this module.
    from _pydevd_bundle.pydevd_comm_constants import (  # type: ignore[import-not-found]
        CMD_SET_BREAK,
    )

    debugger = _debugger()
    thread = threading.current_thread()
    debugger.set_suspend(thread, CMD_SET_BREAK)
    debugger.do_wait_suspend(thread, frame, "line", None)
