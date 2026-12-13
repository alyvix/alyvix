# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Breakpoints in the code files of a debug run.

The code of the test case runs without a debugger. A line monitor of the interpreter
(`sys.monitoring`) watches for the marked lines and costs nothing on the others. When a marked
line is reached, the debug server of `debugpy` starts on a loopback port, the host is told
where the IDE of the user attaches, and the thread of the run is stopped on that very line.
From there the user works in the IDE; the run goes on when the IDE lets it.

`debugpy.breakpoint()` stops one line late and in the calling function, so the thread is
suspended with two functions of the debugger that are not public. The version of `debugpy` is
pinned exactly, and a test fails when these functions change.
"""

import os
import sys
import threading
from collections.abc import Callable
from types import CodeType, FrameType, TracebackType
from typing import Final, Literal, Self

from alyvix.flow.code import apart

# The tool ids 0, 1, 2 and 5 have a fixed meaning (debugger, coverage, profiler, optimiser).
_TOOL: Final = 3
_LOOPBACK: Final = "127.0.0.1"
# How often the wait for the IDE looks whether the run was asked to end.
_ATTACH_POLL_S: Final = 0.05
# The debug server starts once in a process and stays: its port, once it listens.
_server_lock: Final = threading.Lock()
_server_port: int | None = None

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
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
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
        if self._cancelled.is_set() or not (
            # The thread of the run, or the one of a script of it that runs apart.
            threading.current_thread() is self._thread or (self._thread is not None and apart())
        ):
            return None
        frame = sys._getframe(1)
        self._hold(lambda: self._stop(frame, file, line))
        return None

    def _stop(self, frame: FrameType, file: str, line: int) -> None:
        # The debugger warns that it cannot stop inside the modules built into Python. The
        # code of a test case is never one of them.
        os.environ.setdefault("PYDEVD_DISABLE_FILE_VALIDATION", "1")
        import debugpy
        from debugpy.server import api

        port = _listening(debugpy.listen)
        if not debugpy.is_client_connected():
            self._tell("attach", file, line, port)
            # Not `debugpy.wait_for_client`: it can be cancelled only once it has begun.
            while not debugpy.is_client_connected():
                if self._cancelled.wait(_ATTACH_POLL_S):
                    return
        # The debugger must follow this thread, or a step after the stop would not stop again.
        api._settrace(  # type: ignore[no-untyped-call]
            suspend=False, trace_only_current_thread=True, patch_multiprocessing=False
        )
        self._tell("stopped", file, line, port)
        try:
            _suspend(frame)
        finally:
            self._tell("resumed", file, line, port)


def _listening(listen: Callable[[tuple[str, int]], tuple[str, int]]) -> int:
    """The port of the debug server of this process, started when it is first needed. The
    operating system chooses a free port, and only this machine can reach it."""
    global _server_port
    with _server_lock:
        if _server_port is None:
            _server_port = listen((_LOOPBACK, 0))[1]
        return _server_port


def _suspend(frame: FrameType) -> None:
    """Stop the attached debugger in `frame`, on the line that is about to run, as the
    debugger does for its own breakpoints. Returns when the user lets the code go on."""
    # Internal modules of the debugger: see the docstring of this module.
    from _pydevd_bundle.pydevd_comm_constants import (  # type: ignore[import-not-found]
        CMD_SET_BREAK,
    )
    from _pydevd_bundle.pydevd_constants import (  # type: ignore[import-not-found]
        get_global_debugger,
    )

    debugger = get_global_debugger()
    thread = threading.current_thread()
    debugger.set_suspend(thread, CMD_SET_BREAK)
    debugger.do_wait_suspend(thread, frame, "line", None)
