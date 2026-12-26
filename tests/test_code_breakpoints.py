# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Breakpoints in the code of a test case. A session runs in a process of its own, because the
debugger stays in the process that loaded it, and the test plays the part of the IDE: it
attaches to the debug server with the Debug Adapter Protocol.

These tests also guard the parts of the debugger that are not public
(`alyvix.session.code_debug`): they fail when a new version of `debugpy` changes them.
"""

import json
import queue
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from code_cases import code_case, python
from flows import node

from alyvix import testcase
from alyvix.session import protocol
from alyvix.session.runner import _check_out

PATIENCE_S = 30.0
RUN = {"trigger": "manual", "testcase_name": "example"}
CODE = """from alyvix import node


@node
def run(ctx):
    total = 30
    total = total + 3
    ctx.log(f"total {total}")
"""
MARKED_LINE = 7

type Message = dict[str, Any]


class Session:
    """A session process, driven on its standard streams."""

    def __init__(self) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "alyvix", "session", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._received: queue.Queue[Message | None] = queue.Queue()
        self._next_id = 1
        self.events: list[Message] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self._process.stdout is not None
        while (body := protocol.read_message(self._process.stdout)) is not None:
            self._received.put(json.loads(body))
        self._received.put(None)

    def call(self, method: str, params: Message | None = None) -> Message:
        """The result of a command; the events that come before it are kept."""
        assert self._process.stdin is not None
        request_id = self._next_id
        self._next_id += 1
        protocol.write_message(
            self._process.stdin,
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
        )
        while True:
            message = self._received.get(timeout=PATIENCE_S)
            assert message is not None, "the session ended"
            if message.get("id") == request_id:
                result: Message = message["result"]
                return result
            self.events.append(message)

    def event(self, name: str) -> Message:
        """The parameters of the next event with this name, from the kept ones first. The
        events before it are dropped."""
        while True:
            while self.events:
                message = self.events.pop(0)
                if message["method"] == name:
                    params: Message = message["params"]
                    return params
            received = self._received.get(timeout=PATIENCE_S)
            assert received is not None, "the session ended"
            self.events.append(received)

    def close(self) -> int:
        self._process.kill()
        return self._process.wait(PATIENCE_S)


class Ide:
    """The smallest client of the Debug Adapter Protocol that the tests need."""

    def __init__(self, port: int) -> None:
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=PATIENCE_S)
        self._stream = self._socket.makefile("rwb")
        self._sequence = 0
        self._events: list[Message] = []
        self.done(self.send("initialize", {"adapterID": "alyvix-test", "pathFormat": "path"}))
        attached = self.send("attach", {"justMyCode": True})
        self.event("initialized")
        self.done(self.send("configurationDone"))
        self.done(attached)

    def send(self, command: str, arguments: Message | None = None) -> int:
        self._sequence += 1
        message: Message = {"seq": self._sequence, "type": "request", "command": command}
        if arguments is not None:
            message["arguments"] = arguments
        body = json.dumps(message).encode()
        self._stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        self._stream.flush()
        return self._sequence

    def _read(self) -> Message:
        length = 0
        while (header := self._stream.readline().strip()) != b"":
            name, _, value = header.partition(b":")
            if name.lower() == b"content-length":
                length = int(value)
        message: Message = json.loads(self._stream.read(length))
        return message

    def done(self, sequence: int) -> Message:
        """The answer to a request; the events that arrive before it are kept."""
        while True:
            message = self._read()
            if message["type"] == "response" and message["request_seq"] == sequence:
                assert message["success"], message
                return message
            if message["type"] == "event":
                self._events.append(message)

    def event(self, name: str) -> Message:
        while True:
            for index, message in enumerate(self._events):
                if message["event"] == name:
                    return self._events.pop(index)
            message = self._read()
            if message["type"] == "event":
                self._events.append(message)

    def stopped(self) -> tuple[int, Message]:
        """The thread that stopped, and the frame where it stands."""
        thread: int = self.event("stopped")["body"]["threadId"]
        stack = self.done(self.send("stackTrace", {"threadId": thread}))
        frame: Message = stack["body"]["stackFrames"][0]
        return thread, frame

    def variables(self, frame: Message) -> dict[str, str]:
        scopes = self.done(self.send("scopes", {"frameId": frame["id"]}))["body"]["scopes"]
        reference = scopes[0]["variablesReference"]
        found = self.done(self.send("variables", {"variablesReference": reference}))
        return {item["name"]: item["value"] for item in found["body"]["variables"]}

    def close(self) -> None:
        # The socket stays open as long as its stream is.
        self._stream.close()
        self._socket.close()


@pytest.fixture
def session() -> Iterator[Session]:
    made = Session()
    yield made
    made.close()


def started(session: Session, tmp_path: Path, then: str | None = None) -> Path:
    """A session with a test case of one code node loaded and its line marked; the workspace
    folder. `then` is the code of a second node, which runs after the first."""
    path = tmp_path / "example.alyvix"
    steps, code = [python("n1")], {"code/n1.py": CODE}
    if then is not None:
        steps.append(python("n2"))
        code["code/n2.py"] = then
    testcase.save(code_case(steps, code), path)
    session.call("initialize", {"protocol_version": 1, "host": {"name": "test", "version": "1"}})
    assert session.call("load", {"path": str(path)})["problems"] == []
    marked = [{"file": "code/n1.py", "line": MARKED_LINE}]
    session.call("set_breakpoints", {"nodes": [], "code": marked})
    return tmp_path / "workspace"


def test_a_marked_line_stops_the_run_for_the_ide(session: Session, tmp_path: Path) -> None:
    workspace = started(session, tmp_path)
    session.call("debug", {"options": RUN, "workspace": str(workspace)})
    attach = session.event("debug.attach")
    file = workspace / "code" / "n1.py"
    # The code is a file of the workspace now, as the test case has it.
    assert file.read_text(encoding="utf-8") == CODE
    assert (attach["file"], attach["line"]) == (str(file), MARKED_LINE)

    ide = Ide(attach["port"])
    try:
        thread, frame = ide.stopped()
        assert Path(frame["source"]["path"]) == file
        assert (frame["name"], frame["line"]) == ("run", MARKED_LINE)
        # The line did not run yet.
        assert ide.variables(frame)["total"] == "30"
        assert session.event("paused") == {
            "reason": "code_breakpoint",
            "graph": "main",
            "node": "n1",
            "call_stack": [],
        }
        # The time that the run stands on the marked line is in no measure.
        time.sleep(0.5)
        ide.done(ide.send("next", {"threadId": thread}))
        session.event("resumed")
        assert ide.stopped()[1]["line"] == MARKED_LINE + 1
        # The line after a step is a stop like the first: told to the host, and in no measure.
        assert session.event("paused")["reason"] == "code_breakpoint"
        time.sleep(0.5)
        ide.done(ide.send("continue", {"threadId": thread}))
        session.event("resumed")
        spans = []
        while (span := session.event("span.finished"))["kind"] != "run":
            spans.append(span)
        assert all(span["duration_us"] < 400_000 for span in spans)
        assert session.event("run.finished")["exit"] == "ok"

        # The IDE stays attached: the next run stops there again, on a new thread, and the
        # host is not asked to bring the IDE.
        session.call("debug", {"options": RUN, "workspace": str(workspace)})
        thread, frame = ide.stopped()
        assert frame["line"] == MARKED_LINE
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
        assert "debug.attach" not in [event["method"] for event in session.events]

        # Without the mark the code runs through; a plain run never stops on a line.
        session.call("set_breakpoints", {"nodes": [], "code": []})
        session.call("debug", {"options": RUN, "workspace": str(workspace)})
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


def test_a_plain_run_never_stops_in_an_ide_that_stayed_attached(
    session: Session, tmp_path: Path
) -> None:
    workspace = started(session, tmp_path)
    file = workspace / "code" / "n1.py"
    debug = {"options": RUN, "workspace": str(workspace)}
    session.call("debug", debug)
    ide = Ide(session.event("debug.attach")["port"])
    try:
        thread, _ = ide.stopped()
        # A breakpoint that the user sets in the IDE itself, on the next line.
        own = {"source": {"path": str(file)}, "breakpoints": [{"line": MARKED_LINE + 1}]}
        ide.done(ide.send("setBreakpoints", own))
        ide.done(ide.send("continue", {"threadId": thread}))
        thread, frame = ide.stopped()
        assert frame["line"] == MARKED_LINE + 1
        # The host knows that the run stands in the IDE there, as on a marked line.
        session.event("resumed")
        assert session.event("paused")["node"] == "n1"
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"

        # A plain run is no debug run: it ends without anybody in the IDE letting it go on.
        session.call("run", RUN)
        assert session.event("run.finished")["exit"] == "ok"

        # The next debug run stops in the IDE again, on both lines and in the file.
        session.call("debug", debug)
        for line in (MARKED_LINE, MARKED_LINE + 1):
            thread, frame = ide.stopped()
            assert (Path(frame["source"]["path"]), frame["line"]) == (file, line)
            ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


def attached(session: Session) -> Ide:
    """The IDE, attached where the session says. An IDE that left a moment ago can take the
    debug server down: the session may tell its port once more before it tells the port of
    the new one."""
    while True:
        port = session.event("debug.attach")["port"]
        try:
            return Ide(port)
        except ConnectionRefusedError:
            continue


# What an IDE sends when its user ends the debug session; None when it only closes the
# connection. The last two ask to end the program that is debugged.
LEAVES: dict[str, tuple[str, Message] | None] = {
    "closes": None,
    "disconnects": ("disconnect", {}),
    "disconnects_and_ends": ("disconnect", {"terminateDebuggee": True}),
    "terminates": ("terminate", {}),
}


@pytest.mark.parametrize("leave", list(LEAVES))
def test_an_ide_that_leaves_on_a_marked_line_lets_the_run_go_on(
    leave: str, session: Session, tmp_path: Path
) -> None:
    workspace = started(session, tmp_path)
    debug = {"options": RUN, "workspace": str(workspace)}
    session.call("debug", debug)
    ide = Ide(session.event("debug.attach")["port"])
    ide.stopped()
    said = LEAVES[leave]
    if said is not None:
        ide.send(*said)
    ide.close()
    # The session is the program of the host and not of the IDE: it lives on, and the code
    # goes on to its end.
    assert session.event("run.finished")["exit"] == "ok"

    # The next debug run asks for the IDE again, and stops in it.
    session.call("debug", debug)
    ide = attached(session)
    try:
        thread, frame = ide.stopped()
        assert frame["line"] == MARKED_LINE
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


# The debugger closes its debug server by itself when its link to the IDE breaks.
GONE = """from alyvix import node


@node
def run(ctx):
    from _pydevd_bundle.pydevd_constants import get_global_debugger

    get_global_debugger().dispose_and_kill_all_pydevd_threads()
"""


def test_a_debug_server_that_is_gone_starts_again(session: Session, tmp_path: Path) -> None:
    workspace = started(session, tmp_path, then=GONE)
    debug = {"options": RUN, "workspace": str(workspace)}
    session.call("debug", debug)
    first = session.event("debug.attach")["port"]
    ide = Ide(first)
    thread, _ = ide.stopped()
    ide.done(ide.send("continue", {"threadId": thread}))
    assert session.event("run.finished")["exit"] == "ok"
    ide.close()

    # The host is told the port of the new debug server, and the IDE stops there.
    session.call("debug", debug)
    again = session.event("debug.attach")["port"]
    assert again != first
    ide = Ide(again)
    try:
        thread, frame = ide.stopped()
        assert frame["line"] == MARKED_LINE
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


# The same, but only when a file `gone` appears beside the code: the test chooses the moment.
GOES = """import sys
import threading
import time
from pathlib import Path

from alyvix import node


def close_when_asked(asked):
    from _pydevd_bundle.pydevd_constants import get_global_debugger

    while not asked.exists():
        time.sleep(0.05)
    get_global_debugger().dispose_and_kill_all_pydevd_threads()


@node
def run(ctx):
    asked = Path(sys._getframe().f_code.co_filename).with_name("gone")
    threading.Thread(target=close_when_asked, args=(asked,), daemon=True).start()
"""


def test_a_debug_server_that_closes_while_the_ide_is_awaited_starts_again(
    session: Session, tmp_path: Path
) -> None:
    workspace = started(session, tmp_path, then=GOES)
    debug = {"options": RUN, "workspace": str(workspace)}
    session.call("debug", debug)
    first = session.event("debug.attach")["port"]
    ide = Ide(first)
    thread, _ = ide.stopped()
    ide.done(ide.send("continue", {"threadId": thread}))
    assert session.event("run.finished")["exit"] == "ok"
    ide.close()

    # The run waits for the IDE at the debug server that it has, and that server closes.
    session.call("debug", debug)
    assert session.event("debug.attach")["port"] == first
    (workspace / "code" / "gone").touch()
    # The host is told again, with the port of the new debug server.
    again = session.event("debug.attach")["port"]
    assert again != first
    ide = Ide(again)
    try:
        thread, frame = ide.stopped()
        assert frame["line"] == MARKED_LINE
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


# A script that starts the browser library itself runs on a thread of its own.
SCRIPT = """from playwright.sync_api import sync_playwright

start = sync_playwright
total = 30
total = total + 3
"""


def test_a_marked_line_stops_a_script_that_runs_on_a_thread_of_its_own(
    session: Session, tmp_path: Path
) -> None:
    path = tmp_path / "example.alyvix"
    testcase.save(code_case([node("n1", "code.script")], {"code/n1.py": SCRIPT}), path)
    session.call("initialize", {"protocol_version": 1, "host": {"name": "test", "version": "1"}})
    assert session.call("load", {"path": str(path)})["problems"] == []
    session.call("set_breakpoints", {"nodes": [], "code": [{"file": "code/n1.py", "line": 5}]})
    workspace = tmp_path / "workspace"
    session.call("debug", {"options": RUN, "workspace": str(workspace)})
    ide = Ide(session.event("debug.attach")["port"])
    try:
        thread, frame = ide.stopped()
        assert Path(frame["source"]["path"]) == workspace / "code" / "n1.py"
        assert frame["line"] == 5
        assert ide.variables(frame)["total"] == "30"
        ide.done(ide.send("continue", {"threadId": thread}))
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert session.call("shutdown") == {}


# A test file for pytest, with a fixture of the conftest of the test case.
TESTS = """import pytest


@pytest.fixture
def doubled(start: int) -> int:
    return start * 2


def test_total(doubled: int) -> None:
    total = doubled
    total = total + 3
    assert total == 33
"""
CONFTEST = """import pytest


@pytest.fixture
def start() -> int:
    return 15
"""


def test_a_marked_line_stops_a_test_of_a_test_file(session: Session, tmp_path: Path) -> None:
    path = tmp_path / "example.alyvix"
    code = {"code/n1.py": TESTS, "code/lib/conftest.py": CONFTEST}
    testcase.save(code_case([node("n1", "code.script")], code), path)
    session.call("initialize", {"protocol_version": 1, "host": {"name": "test", "version": "1"}})
    assert session.call("load", {"path": str(path)})["problems"] == []
    marked = [{"file": "code/lib/conftest.py", "line": 6}, {"file": "code/n1.py", "line": 11}]
    session.call("set_breakpoints", {"nodes": [], "code": marked})
    workspace = tmp_path / "workspace"
    # A file of the user at the top of the workspace: the run leaves it as it is.
    workspace.mkdir()
    own = workspace / "conftest.py"
    own.write_text("raise ValueError\n", encoding="utf-8")
    session.call("debug", {"options": RUN, "workspace": str(workspace)})
    attach = session.event("debug.attach")
    # The fixture of the conftest runs first, from its file of the workspace.
    shared = workspace / "code" / "lib" / "conftest.py"
    assert (attach["file"], attach["line"]) == (str(shared), 6)
    ide = Ide(attach["port"])
    try:
        thread, frame = ide.stopped()
        assert Path(frame["source"]["path"]) == shared
        assert (frame["name"], frame["line"]) == ("start", 6)
        ide.done(ide.send("continue", {"threadId": thread}))
        # pytest runs the test file of the workspace, the one that the IDE has open.
        file = workspace / "code" / "n1.py"
        thread, frame = ide.stopped()
        assert Path(frame["source"]["path"]) == file
        assert (frame["name"], frame["line"]) == ("test_total", 11)
        assert ide.variables(frame)["total"] == "30"
        ide.done(ide.send("continue", {"threadId": thread}))
        statuses: dict[str, str] = {}
        while (span := session.event("span.finished"))["kind"] != "run":
            statuses[span["name"]] = span["status"]
        assert statuses["test_total"] == "ok"
        assert session.event("run.finished")["exit"] == "ok"
    finally:
        ide.close()
    assert own.read_text(encoding="utf-8") == "raise ValueError\n"
    assert session.call("shutdown") == {}


def test_the_workspace_has_the_settings_of_pytest_of_the_test_case(tmp_path: Path) -> None:
    _check_out({"code/n1.py": TESTS, "code/pytest.ini": "[pytest]\n"}, tmp_path)
    assert (tmp_path / "code" / "pytest.ini").read_text(encoding="utf-8") == "[pytest]\n"
    # Settings that the test case does not have any more are removed, as a code file is.
    _check_out({"code/n1.py": TESTS}, tmp_path)
    assert not (tmp_path / "code" / "pytest.ini").exists()
    assert (tmp_path / "code" / "n1.py").is_file()


def test_a_stop_ends_the_wait_for_the_ide(session: Session, tmp_path: Path) -> None:
    workspace = started(session, tmp_path)
    # Without a workspace folder the code is only in memory, and no line stops the run.
    session.call("debug", {"options": RUN})
    assert session.event("run.finished")["exit"] == "ok"

    session.call("debug", {"options": RUN, "workspace": str(workspace)})
    session.event("debug.attach")
    session.call("stop")
    # Nobody attaches any more: the code goes on to its end, and the run ends.
    session.event("run.finished")
    assert session.call("shutdown") == {}
