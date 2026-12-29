# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The session protocol server, driven as a host drives it: commands on a pipe, answers and
events on another. Every message of the server is checked against the schemas of the protocol.
"""

import itertools
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from flows import START, document, function, graph, node
from specs import FIXTURES, load_json, validator_for

from alyvix import __version__, flow, report, testcase, web
from alyvix._native import Archive, Picture
from alyvix.convert.script import convert_file
from alyvix.session import Run, RunOptions, Server, new_run_id, protocol
from alyvix.session import server as session_server

ARCHIVES = FIXTURES / "archives"
PROTOCOL = "session-protocol.schema.json#/$defs/"
# No answer of the server takes longer than this in a test.
PATIENCE_S = 30.0
HOST = {"name": "test-host", "version": "1.0"}
RUN = {"trigger": "manual", "testcase_name": "example"}

type Message = dict[str, Any]


class Host:
    """The host side of a session with a server on a thread of this process."""

    def __init__(self) -> None:
        commands_out, commands_in = os.pipe()
        answers_out, answers_in = os.pipe()
        self._commands = os.fdopen(commands_in, "wb")
        self._answers = os.fdopen(answers_out, "rb")
        self._server_reader = os.fdopen(commands_out, "rb")
        self._server_writer = os.fdopen(answers_in, "wb")
        self.exit_code: int | None = None
        self.events: list[Message] = []
        self._received: queue.Queue[Message | None] = queue.Queue()
        self._methods: dict[int, str] = {}
        self._next_id = 1
        self._server = threading.Thread(target=self._serve, daemon=True)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._server.start()
        self._reader.start()

    def _serve(self) -> None:
        self.exit_code = Server(self._server_reader, self._server_writer).serve()
        self._server_writer.close()

    def _read(self) -> None:
        while (body := protocol.read_message(self._answers)) is not None:
            self._received.put(json.loads(body))
        self._received.put(None)

    def send(self, method: str, params: Message | None = None) -> int:
        request_id = self._next_id
        self._next_id += 1
        self._methods[request_id] = method
        protocol.write_message(
            self._commands,
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
        )
        return request_id

    def send_bytes(self, data: bytes) -> None:
        self._commands.write(data)
        self._commands.flush()

    def receive(self) -> Message:
        """The next message of the server, checked against its schema."""
        message = self._received.get(timeout=PATIENCE_S)
        assert message is not None, "the server closed its side"
        if "id" in message:
            validator_for(PROTOCOL + "response").validate(message)
            method = self._methods.get(message["id"])
            if "result" in message and method is not None:
                validator_for(f"{PROTOCOL}result:{method}").validate(message["result"])
        else:
            validator_for(PROTOCOL + "notification").validate(message)
            validator_for(f"{PROTOCOL}event:{message['method']}").validate(message["params"])
        return message

    def answer(self, request_id: int) -> Message:
        """The answer to a command; the events that come before it are kept in `events`."""
        while True:
            message = self.receive()
            if message.get("id") == request_id:
                return message
            assert "id" not in message, message
            self.events.append(message)

    def call(self, method: str, params: Message | None = None) -> Message:
        """The result of a command that must not fail."""
        message = self.answer(self.send(method, params))
        assert "result" in message, message
        result: Message = message["result"]
        return result

    def refused(self, method: str, params: Message | None = None) -> tuple[int, str | None, str]:
        """The error of a command that must fail: JSON-RPC code, name, message."""
        error = self.answer(self.send(method, params))["error"]
        return error["code"], error.get("data", {}).get("code"), error["message"]

    def until(self, event: str) -> Message:
        """The parameters of the event with this name: one that came before the answer to a
        command and is in `events`, or the next one. The others are kept in `events`."""
        for message in self.events:
            if message["method"] == event:
                early: Message = message["params"]
                return early
        while True:
            message = self.receive()
            assert "id" not in message, message
            self.events.append(message)
            if message["method"] == event:
                params: Message = message["params"]
                return params

    def initialize(self) -> Message:
        return self.call("initialize", {"protocol_version": 1, "host": HOST})

    def ended(self) -> int | None:
        """The exit code of the server once it is over; nothing more must come from it."""
        self._server.join(PATIENCE_S)
        assert self._received.get(timeout=PATIENCE_S) is None
        return self.exit_code

    def close(self) -> None:
        self._commands.close()
        self._server.join(PATIENCE_S)


@pytest.fixture
def host() -> Iterator[Host]:
    made = Host()
    yield made
    made.close()


def saved(tmp_path: Path, logic: Message, name: str = "example.alyvix") -> Path:
    path = tmp_path / name
    testcase.save(testcase.new(logic), path)
    return path


def names(events: list[Message]) -> list[str]:
    return [event["method"] for event in events]


def hello(message: str = "hello") -> Message:
    return document(
        graph([START, node("say", "util.log", inputs={"message": message})], ["start.then -> say"])
    )


def waiting() -> Message:
    """A test case that waits for a minute, and says in its log which event graphs ran."""
    return document(
        graph(
            [START, node("wait", "flow.delay", inputs={"duration": 60_000})], ["start.then -> wait"]
        ),
        fail=graph(
            [START, node("failed", "util.log", inputs={"message": "fail ran"})],
            ["start.then -> failed"],
        ),
        exit_=graph(
            [START, node("left", "util.log", inputs={"message": "exit ran"})],
            ["start.then -> left"],
        ),
    )


def user_logs(events: list[Message]) -> list[str]:
    return [
        event["params"]["message"]
        for event in events
        if event["method"] == "log" and event["params"]["source"] == "user"
    ]


# The session ---------------------------------------------------------------------------------


def test_initialize_tells_what_this_process_is(host: Host) -> None:
    result = host.initialize()
    assert result["protocol_version"] == 1
    assert result["runtime_version"] == __version__
    assert result["platform"] in ("windows", "linux", "macos")
    assert result["capabilities"] == ["browser", "network", "filesystem"]
    assert host.refused("initialize", {"protocol_version": 1, "host": HOST}) == (
        -32000,
        "wrong_state",
        "The command is not allowed now.",
    )


def test_a_command_before_initialize_is_refused(host: Host) -> None:
    assert host.refused("validate") == (
        -32000,
        "wrong_state",
        "The first command of a session must be initialize.",
    )
    assert host.call("shutdown") == {}
    assert host.ended() == 0


def test_another_protocol_version_ends_the_session(host: Host) -> None:
    assert host.refused("initialize", {"protocol_version": 2, "host": HOST}) == (
        -32000,
        "protocol_version_not_supported",
        "This version of Alyvix speaks version 1 of the session protocol, not version 2.",
    )
    assert host.ended() == 0


def test_the_session_ends_when_the_host_closes_its_side(host: Host) -> None:
    host.initialize()
    host.close()
    assert host.ended() == 0


def test_a_message_that_cannot_be_read_is_answered_without_an_id(host: Host) -> None:
    host.initialize()
    host.send_bytes(b"Content-Length: 5\r\n\r\n{nope")
    assert host.receive() == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32700, "message": "The message could not be read."},
    }
    # The session goes on: the body was not JSON, but the place of the next message is known.
    assert host.refused("stop")[1] == "wrong_state"


def test_a_stream_without_the_header_of_a_message_ends_the_session(host: Host) -> None:
    host.send_bytes(b"hello\r\n\r\n")
    assert host.receive()["error"]["code"] == -32700
    assert host.ended() == 1


def test_a_message_that_is_not_a_command_is_refused(host: Host) -> None:
    host.initialize()
    body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "validate"}).encode()
    host.send_bytes(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    assert host.receive() == {
        "jsonrpc": "2.0",
        "id": 7,
        "error": {"code": -32600, "message": "The message is not a command of the protocol."},
    }


def test_a_command_the_protocol_does_not_have_is_refused(host: Host) -> None:
    host.initialize()
    assert host.refused("dance") == (-32601, None, "The protocol has no such command.")


def test_parameters_that_break_their_schema_are_refused_with_the_place(host: Host) -> None:
    host.initialize()
    assert host.refused("load", {"path": 3}) == (
        -32602,
        None,
        "The parameters of the command are not valid, at: path.",
    )
    assert host.refused("stop", {"now": True}) == (
        -32602,
        None,
        "The parameters of the command are not valid, at: the parameters.",
    )


def test_an_error_of_the_program_gives_a_safe_message(
    host: Host, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_what_to_check: object) -> list[flow.Issue]:
        raise RuntimeError("secret detail of the program")

    host.initialize()
    monkeypatch.setattr(flow, "check", broken)
    assert host.refused("validate", {"testcase": hello()}) == (
        -32000,
        "internal_error",
        "Something went wrong inside Alyvix.",
    )
    assert "secret detail of the program" in caplog.text
    # The session goes on.
    assert host.call("shutdown") == {}


# Files ---------------------------------------------------------------------------------------


def test_load_gives_the_documents_of_a_test_case(host: Host) -> None:
    host.initialize()
    result = host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    folder = FIXTURES / "testcases" / "portal_login"
    assert result == {
        "kind": "testcase",
        "manifest": load_json(folder / "manifest.json"),
        "testcase": load_json(folder / "testcase.json"),
        "layout": load_json(folder / "layout.json"),
        "screenshots": load_json(folder / "assets" / "screenshots" / "index.json"),
        "code": {},
        "problems": [],
    }


def test_load_lists_the_problems_and_gives_an_empty_layout_when_there_is_none(
    host: Host, tmp_path: Path
) -> None:
    logic = document(graph([START, node("say", "util.log")]))
    host.initialize()
    result = host.call("load", {"path": str(saved(tmp_path, logic))})
    assert result["layout"] == {"format": 1, "graphs": {}, "functions": {}}
    assert result["problems"] == [
        {
            "severity": "error",
            "code": "input_missing",
            "message": "The input 'message' has no value: write one in the node, or connect "
            "an edge, a variable or a parameter to it.",
            "graph": "main",
            "node": "say",
            "pin": "message",
        }
    ]


def test_load_refuses_a_file_it_cannot_use(host: Host, tmp_path: Path) -> None:
    host.initialize()
    assert host.refused("load", {"path": str(tmp_path / "missing.alyvix")}) == (
        -32000,
        "file_not_found",
        "The file does not exist.",
    )
    assert host.refused("load", {"path": str(tmp_path)}) == (
        -32000,
        "file_not_readable",
        "The file could not be read.",
    )
    garbage = tmp_path / "garbage.alyvix"
    garbage.write_bytes(b"not an archive")
    code, name, message = host.refused("load", {"path": str(garbage)})
    assert (code, name) == (-32000, "archive_invalid")
    assert message.startswith("The file cannot be used: ")
    # A document that breaks its schema: a host could not show it.
    broken = saved(tmp_path, {"format": 1, "graphs": {}}, "broken.alyvix")
    assert host.refused("load", {"path": str(broken)}) == (
        -32000,
        "archive_invalid",
        "The file cannot be used: it is not written as its format asks. 'testcase' has no "
        "value for: settings, parameters, variables, functions.",
    )
    # Nothing was loaded.
    assert host.refused("validate")[1:] == ("not_found", "No test case is loaded.")


def test_save_writes_the_test_case_the_host_sends(host: Host, tmp_path: Path) -> None:
    host.initialize()
    loaded = host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    logic = loaded["testcase"]
    logic["variables"].append({"name": "retries", "type": "integer", "default": 2})
    path = tmp_path / "copy.alyvix"
    # The settings of pytest are a file of the code too.
    code = {"code/n7.py": "def run(ctx):\n    return 1\n", "code/pytest.ini": "[pytest]\n"}
    result = host.call(
        "save", {"path": str(path), "testcase": logic, "layout": loaded["layout"], "code": code}
    )
    written = testcase.load(path)
    written.archive.verify()
    assert written.logic == logic
    assert written.layout == loaded["layout"]
    assert written.archive.get("code/n7.py") == code["code/n7.py"].encode()
    assert host.call("load", {"path": str(path)})["code"] == code
    # The other entries of the loaded file are kept, and so is its identifier.
    assert "assets/screenshots/definition.axs" in written.archive.paths()
    assert result["manifest"]["testcase_id"] == loaded["manifest"]["testcase_id"]
    assert result["manifest"]["logic_sha256"] != loaded["manifest"]["logic_sha256"]

    # A code file that the host does not send any more is gone; a new identity on request.
    again = host.call(
        "save",
        {
            "path": str(path),
            "testcase": logic,
            "layout": loaded["layout"],
            "code": {},
            "new_identity": True,
        },
    )
    written = testcase.load(path)
    assert "code/n7.py" not in written.archive.paths()
    assert "assets/screenshots/definition.axs" in written.archive.paths()
    assert again["manifest"]["testcase_id"] != loaded["manifest"]["testcase_id"]
    # The saved test case is the loaded one from now on.
    assert host.call("validate")["problems"] == []


def test_a_screenshot_of_the_loaded_test_case_is_given_as_a_picture(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    assert host.refused("screenshot.read", {"id": "s0"})[1] == "not_found"
    source = ARCHIVES / "portal_login.alyvix"
    loaded = host.call("load", {"path": str(source)})
    stored = host.call("screenshot.read", {"id": "s0"})
    picture = Picture.from_png(Path(stored["path"]).read_bytes())
    assert (stored["width"], stored["height"]) == (picture.width, picture.height) == (1280, 800)
    assert host.refused("screenshot.read", {"id": "none"})[1] == "not_found"

    # A screenshot that the host keeps by its id stays as it is, byte for byte.
    path = tmp_path / "copy.alyvix"
    result = host.call(
        "save",
        {
            "path": str(path),
            "testcase": loaded["testcase"],
            "layout": loaded["layout"],
            "code": {},
            "screenshots": [{"id": "s0"}],
        },
    )
    assert result["screenshots"] == loaded["screenshots"]
    written, original = testcase.load(path).archive, testcase.load(source).archive
    for entry in ("assets/screenshots/index.json", "assets/screenshots/definition.axs"):
        assert written.get(entry) == original.get(entry)

    # An image component that is drawn on that picture gets its template with the save.
    drawn = {
        "id": "c1",
        "type": "image",
        "rect": {"x": 10, "y": 20, "width": 8, "height": 6},
        "image": {"template": "find_c1.png", "threshold": 0.9, "colors": True},
    }
    find = node("find", "vision.object", screenshot_id="s0", config={"components": [drawn]})
    loaded["testcase"]["graphs"]["main"]["nodes"].append(find)
    file = {"path": str(path), "testcase": loaded["testcase"], "layout": loaded["layout"]}
    host.call("save", {**file, "code": {}})
    template = testcase.load(path).archive.get(testcase.TEMPLATE_FOLDER + "find_c1.png")
    cut = Picture.from_png(template or b"")
    assert (cut.width, cut.height) == (8, 6)
    problems = host.call("validate")["problems"]
    assert "template_missing" not in [problem["code"] for problem in problems]

    # The pictures that the session wrote go away with it.
    host.call("shutdown")
    assert host.ended() == 0
    assert not Path(stored["path"]).exists()


def test_save_of_a_fresh_test_case_takes_nothing_from_the_loaded_one(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    loaded = host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    path = tmp_path / "new.alyvix"
    layout = {"format": 1, "graphs": {}, "functions": {}}
    result = host.call(
        "save",
        {"path": str(path), "testcase": hello(), "layout": layout, "code": {}, "fresh": True},
    )
    written = testcase.load(path)
    written.archive.verify()
    assert written.logic == hello()
    assert not [entry for entry in written.archive.paths() if entry.startswith("assets/")]
    assert result["manifest"]["testcase_id"] != loaded["manifest"]["testcase_id"]


def test_save_without_a_loaded_test_case_makes_a_new_file(host: Host, tmp_path: Path) -> None:
    host.initialize()
    path = tmp_path / "new.alyvix"
    layout = {"format": 1, "graphs": {}, "functions": {}}
    host.call("save", {"path": str(path), "testcase": hello(), "layout": layout, "code": {}})
    assert testcase.load(path).logic == hello()
    # The saved test case is the loaded one from now on.
    assert host.call("validate")["problems"] == []
    assert host.refused(
        "save",
        {
            "path": str(tmp_path / "no" / "such" / "new.alyvix"),
            "testcase": hello(),
            "layout": layout,
            "code": {},
        },
    ) == (-32000, "file_not_found", "The folder of the file does not exist.")


def test_convert_gives_a_script_as_a_new_test_case_and_changes_nothing(
    host: Host, tmp_path: Path
) -> None:
    script = tmp_path / "orders.py"
    script.write_text(
        "from playwright.sync_api import sync_playwright\n"
        "\n"
        "with sync_playwright() as p:\n"
        "    browser = p.chromium.launch()\n"
        "    page = browser.new_page()\n"
        "    page.goto('https://example.com/')\n"
        "    rows = [row.inner_text() for row in page.locator('tr').all()]\n",
        encoding="utf-8",
    )
    host.initialize()
    loaded = host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    result = host.call("convert", {"path": str(script)})
    found = convert_file(script)
    assert result == {
        "testcase": found.testcase,
        "layout": {"format": 1, "graphs": {}, "functions": {}},
        "code": dict(found.code),
        "problems": [],
        "notes": [
            {
                "kind": "code",
                "line": 7,
                "message": "Line 7 of the script has no node: kept as code.",
                "node": "n3",
            }
        ],
    }
    # Nothing is written, and the loaded test case is still the one that save and run use.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["orders.py"]
    assert host.call("validate")["problems"] == loaded["problems"]
    # The host saves the converted test case as one it made from nothing.
    path = tmp_path / "orders.alyvix"
    file = {key: result[key] for key in ("testcase", "layout", "code")}
    host.call("save", {"path": str(path), **file, "fresh": True})
    assert testcase.load(path).code == result["code"]


def test_convert_refuses_a_script_it_cannot_use(host: Host, tmp_path: Path) -> None:
    host.initialize()
    assert host.refused("convert", {"path": str(tmp_path / "missing.py")}) == (
        -32000,
        "file_not_found",
        "The file does not exist.",
    )
    assert host.refused("convert", {"path": str(tmp_path)}) == (
        -32000,
        "file_not_readable",
        "The file could not be read.",
    )
    # The ending of the name says the language, as on the command line.
    script = tmp_path / "notes.mjs"
    script.write_text("console.log('hello');\n", encoding="utf-8")
    code, name, message = host.refused("convert", {"path": str(script)})
    assert (code, name) == (-32000, "script_invalid")
    assert message.startswith("The file does not look like a script of the browser library")
    script.write_bytes(b"\xff\xfe not text")
    assert host.refused("convert", {"path": str(script)})[1:] == (
        "script_invalid",
        "The script is not a text in UTF-8: save it as UTF-8 and try again.",
    )


def test_the_list_of_packages_goes_with_load_save_and_validate(host: Host, tmp_path: Path) -> None:
    host.initialize()
    path = tmp_path / "packages.alyvix"
    sent: Message = {
        "path": str(path),
        "testcase": hello(),
        "layout": {"format": 1, "graphs": {}, "functions": {}},
        "code": {},
    }
    host.call("save", {**sent, "requirements": "requests==2.32.3\n"})
    assert host.call("load", {"path": str(path)})["requirements"] == "requests==2.32.3\n"
    # A host that says nothing about the list keeps it; an empty list takes it out of the file.
    host.call("save", sent)
    assert testcase.load(path).requirements == "requests==2.32.3\n"
    host.call("save", {**sent, "requirements": "\n"})
    assert "requirements" not in host.call("load", {"path": str(path)})
    # A line that is not one package with one exact version is a problem of the test case.
    host.call("save", {**sent, "requirements": "requests>=2\n"})
    assert [problem["code"] for problem in host.call("validate")["problems"]] == [
        "requirements_invalid"
    ]
    asked = {"testcase": hello(), "requirements": "--index-url https://example.org\n"}
    assert host.call("validate", asked)["problems"] == [
        {
            "severity": "error",
            "code": "requirements_invalid",
            "message": "Line 1 of the list of packages cannot be used: a line names one "
            "package, once, with one exact version, like name==1.2.3.",
        }
    ]
    asked["requirements"] = "requests==2.32.3"
    assert host.call("validate", asked)["problems"] == []


def test_validate_checks_the_loaded_test_case_or_the_one_it_gets(host: Host) -> None:
    host.initialize()
    host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    assert host.call("validate") == {
        "problems": [],
        "required_capabilities": ["browser"],
        "declared_measures": [],
        "code_pins": [],
    }
    edited = document(graph([START, node("say", "util.log")]))
    result = host.call("validate", {"testcase": edited})
    assert [problem["code"] for problem in result["problems"]] == ["input_missing"]
    assert result["required_capabilities"] == []


def test_validate_reads_the_code_it_gets(host: Host) -> None:
    host.initialize()
    script = document(graph([START, node("n1", "code.script")], ["start.then -> n1"]))
    code = {"code/n1.py": "from alyvix import perf\nwith perf.measure('login'):\n    pass\n"}
    assert host.call("validate", {"testcase": script, "code": code}) == {
        "problems": [],
        "required_capabilities": ["browser"],
        "declared_measures": [{"graph": "main", "node": "n1", "name": "login"}],
        "code_pins": [],
    }
    result = host.call("validate", {"testcase": script, "code": {}})
    assert [problem["code"] for problem in result["problems"]] == ["code_missing"]
    # Without the code, the nodes are not compared with their files.
    assert host.call("validate", {"testcase": script})["problems"] == []


def test_validate_gives_the_pins_that_the_code_of_a_node_has(host: Host) -> None:
    host.initialize()
    stale = node("n1", "code.python", config={"inputs": [], "outputs": []})
    logic = document(graph([START, stale], ["start.then -> n1"]))
    source = (
        "from alyvix import node\n\n\n@node\n"
        'def run(ctx, name: str, times: int = 1) -> {"total": float}:\n'
        '    return {"total": 1.0}\n'
    )
    result = host.call("validate", {"testcase": logic, "code": {"code/n1.py": source}})
    # The config of the node is older than its file: the editor takes the pins from here.
    assert "code_signature_mismatch" in [problem["code"] for problem in result["problems"]]
    assert result["code_pins"] == [
        {
            "graph": "main",
            "node": "n1",
            "inputs": [
                {"id": "name", "type": "string"},
                {"id": "times", "type": "integer", "optional": True},
            ],
            "outputs": [{"id": "total", "type": "float"}],
        }
    ]
    # A file that cannot be read gives no pins; the problem says why.
    broken = host.call("validate", {"testcase": logic, "code": {"code/n1.py": "def run(:\n"}})
    assert broken["code_pins"] == []
    assert [problem["code"] for problem in broken["problems"]] == ["code_invalid"]


# Runs ----------------------------------------------------------------------------------------


def test_a_run_answers_with_its_id_and_tells_what_happens_in_events(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    loaded = host.call("load", {"path": str(saved(tmp_path, hello()))})
    run_id = host.call("run", RUN)["run_id"]
    # The answer comes before the first event of the run.
    assert host.events == []
    finished = host.until("run.finished")
    assert finished["run_id"] == run_id
    assert (finished["exit"], finished["state"]) == ("ok", 0)
    assert "error_code" not in finished
    assert "report_path" not in finished
    assert names(host.events)[:2] == ["run.started", "span.started"]
    assert names(host.events)[-1] == "run.finished"
    started = host.events[0]["params"]
    assert started["run_id"] == run_id
    assert started["testcase_id"] == loaded["manifest"]["testcase_id"]
    assert host.events[1]["params"]["kind"] == "run"
    assert host.events[1]["params"]["name"] == "example"
    assert user_logs(host.events) == ["hello"]
    spans = [e["params"] for e in host.events if e["method"] == "span.finished"]
    assert spans[-1]["kind"] == "run"
    assert spans[-1]["duration_us"] == finished["duration_us"]

    # The session is idle again: another run gets another id.
    host.events.clear()
    assert host.call("run", RUN)["run_id"] != run_id
    assert host.until("run.finished")["exit"] == "ok"


def test_a_run_writes_its_report_where_the_host_asks_and_load_reads_it(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, hello()))})
    folder = tmp_path / "reports" / "today"
    run_id = host.call("run", {**RUN, "trigger": "editor", "report_dir": str(folder)})["run_id"]
    # Time-ordered identifiers: the server sorts the runs by them.
    assert UUID(run_id).version == 7
    path = Path(host.until("run.finished")["report_path"])
    assert path.parent == folder
    written = report.read(path)
    assert (written.run["testcase_name"], written.run["trigger"]) == ("example", "editor")
    assert written.run["exit"] == "ok"
    assert "browser" not in written.run

    loaded = host.call("load", {"path": str(path)})
    assert loaded["kind"] == "report"
    assert loaded["manifest"]["run_id"] == run_id
    assert loaded["testcase"] == hello()
    # What the run did, as the file keeps it: enough to replay the run on the graph.
    told = loaded["report"]
    assert (told["run"], told["spans"], told["flow"]) == (written.run, written.spans, written.flow)
    assert told["flow"][0]["ref"]["graph"] == "main"
    assert (told["values"], told["log"]) == (written.values, written.logs)
    assert (told["artifacts"], told["pictures"]) == ([], False)
    # A report is only looked at: the loaded test case is still the one that runs.
    host.events.clear()
    host.call("run", RUN)
    assert host.until("run.finished")["exit"] == "ok"
    assert user_logs(host.events) == ["hello"]


def test_the_run_command_tells_the_run_whether_screenshots_are_stored(
    host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bool] = []

    def run(case: testcase.Testcase, options: RunOptions, *rest: Any) -> Run:
        asked.append(options.store_screenshots)
        return Run(case, options, *rest)

    monkeypatch.setattr(session_server, "Run", run)
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, hello()))})
    for params in (RUN, {**RUN, "store_screenshots": False}):
        host.events.clear()
        host.call("run", params)
        host.until("run.finished")
    assert asked == [True, False]


def test_load_gives_the_test_case_inside_a_report(host: Host) -> None:
    host.initialize()
    result = host.call("load", {"path": str(ARCHIVES / "portal_login_timeout.report.alyvix")})
    folder = FIXTURES / "reports" / "portal_login_timeout"
    assert result["kind"] == "report"
    assert result["manifest"] == load_json(folder / "manifest.json")
    assert result["testcase"] == load_json(folder / "testcase" / "testcase.json")
    assert result["layout"] == load_json(folder / "testcase" / "layout.json")
    assert result["screenshots"] == load_json(
        folder / "testcase" / "assets" / "screenshots" / "index.json"
    )
    assert result["problems"] == []
    # A report without the entry of the flow: the list is empty and the spans tell the run.
    assert result["report"]["flow"] == []
    assert result["report"]["run"] == load_json(folder / "run.json")
    assert [span["span_id"] for span in result["report"]["spans"]] == [1, 2, 3, 4, 5, 6, 7]
    assert result["report"]["pictures"] is True
    assert host.refused("validate")[1] == "not_found"


def test_the_test_case_inside_a_report_has_the_node_versions_of_today(
    host: Host, tmp_path: Path
) -> None:
    """A report of an older Alyvix: the copy of its test case is given with the pins of
    today, and the file stays as it is."""
    archive = Archive.read((ARCHIVES / "portal_login_timeout.report.alyvix").read_bytes())
    logic = json.loads(archive.get("testcase/testcase.json") or b"")
    box = {"x": 0, "y": 0, "width": 8, "height": 8}
    sides = dict.fromkeys(("left", "up", "right", "down"), False)
    components = [
        {
            "id": "logo",
            "type": "image",
            "rect": box,
            "image": {"template": "logo.png", "threshold": 0.9, "colors": True},
        },
        {
            "id": "label",
            "type": "text",
            "rect": box,
            "region": {"rect": box, "unlimited": sides},
            "text": {"mode": "read", "language": "eng"},
        },
    ]
    main = logic["graphs"]["main"]
    # A vision object as version 1 wrote it, with an edge from the text of its sub.
    main["nodes"] += [
        {"id": "look", "type": "vision.object", "config": {"components": components}},
        {"id": "say", "type": "util.log"},
    ]
    main["edges"].append({"kind": "data", "from": ["look", "label_text"], "to": ["say", "message"]})
    stored = json.dumps(logic).encode()
    archive.insert("testcase/testcase.json", stored)
    path = tmp_path / "older.report.alyvix"
    path.write_bytes(archive.to_bytes())

    host.initialize()
    given = host.call("load", {"path": str(path)})["testcase"]["graphs"]["main"]
    assert next(node for node in given["nodes"] if node["id"] == "look")["version"] == 2
    assert given["edges"][-1]["from"] == ["look", "label_scraped"]
    assert Archive.read(path.read_bytes()).get("testcase/testcase.json") == stored


def test_the_pictures_of_a_report_are_given_as_files(host: Host) -> None:
    host.initialize()
    assert host.refused("report.picture", {"frame": 0}) == (
        protocol.RUNTIME_ERROR,
        "not_found",
        "No report is loaded.",
    )
    host.call("load", {"path": str(ARCHIVES / "portal_login_timeout.report.alyvix")})
    shot = host.call("report.picture", {"frame": 0})
    picture = Picture.from_png(Path(shot["path"]).read_bytes())
    assert (shot["width"], shot["height"]) == (picture.width, picture.height) == (1280, 800)
    # The definition screenshot of the test case as it ran, not of the loaded test case.
    definition = host.call("report.picture", {"id": "s0"})
    assert Picture.from_png(Path(definition["path"]).read_bytes()).pixels == picture.pixels
    # Every answer is a file of its own.
    assert host.call("report.picture", {"frame": 0})["path"] != shot["path"]
    assert host.refused("report.picture", {"frame": 1})[1] == "not_found"
    assert host.refused("report.picture", {"id": "s1"})[1] == "not_found"
    for wrong in ({}, {"frame": 0, "id": "s0"}, {"frame": -1}):
        assert host.refused("report.picture", wrong)[0] == protocol.INVALID_PARAMS
    # The report stays the one of these commands when a test case is loaded.
    host.call("load", {"path": str(ARCHIVES / "portal_login.alyvix")})
    assert host.call("report.picture", {"frame": 0})["width"] == 1280


def network_entry(started: str, url: str, **response: Any) -> Message:
    return {
        "startedDateTime": started,
        "time": 12.5,
        "request": {"method": "GET", "url": url},
        "response": {"status": 200, **response},
        "timings": {"blocked": -1, "dns": 1.5, "wait": 10, "receive": 1},
    }


def with_artifacts(tmp_path: Path, artifacts: dict[str, bytes]) -> Path:
    """A copy of the report fixture with these files in `artifacts/`."""
    archive = Archive.read((ARCHIVES / "portal_login_timeout.report.alyvix").read_bytes())
    for name, data in artifacts.items():
        archive.insert(report.ARTIFACTS + name, data)
    path = tmp_path / "with-artifacts.report.alyvix"
    path.write_bytes(archive.to_bytes())
    return path


def test_the_artifacts_of_a_report_are_given_as_files(host: Host, tmp_path: Path) -> None:
    host.initialize()
    video = b"\x1a\x45\xdf\xa3 not a whole video"
    loaded = host.call("load", {"path": str(with_artifacts(tmp_path, {"video.webm": video}))})
    assert loaded["report"]["artifacts"] == ["video.webm"]
    given = host.call("report.artifact", {"name": "video.webm"})
    assert (Path(given["path"]).read_bytes(), given["size"]) == (video, len(video))
    assert Path(given["path"]).name.endswith("video.webm")
    # Asked again, it is the same file: a video is written once for a loaded report.
    assert host.call("report.artifact", {"name": "video.webm"})["path"] == given["path"]
    assert host.refused("report.artifact", {"name": "network.har"})[1] == "not_found"
    # A name is a plain file name: it cannot leave the folder of the artifacts.
    for wrong in ("../run.json", "video.webm/", ".hidden"):
        assert host.refused("report.artifact", {"name": wrong})[0] == protocol.INVALID_PARAMS


def test_the_network_log_of_a_report_is_given_as_rows(
    host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The run of the fixture started at 2026-12-03T08:20:00.000Z.
    log = {
        "log": {
            "entries": [
                network_entry(
                    "2026-12-03T08:20:01.250Z",
                    "https://example.com/app.js",
                    content={"mimeType": "text/javascript"},
                    _transferSize=2048,
                ),
                network_entry("2026-12-03T08:20:00.500Z", "https://example.com/" + "a" * 3000),
                # Not a request that can be read: left out.
                {"startedDateTime": "2026-12-03T08:20:02Z", "request": {}},
                network_entry("2026-12-03T08:20:03", "https://example.com/no-zone"),
            ]
        }
    }
    host.initialize()
    assert host.refused("report.network")[1] == "not_found"
    host.call("load", {"path": str(ARCHIVES / "portal_login_timeout.report.alyvix")})
    assert host.refused("report.network") == (
        protocol.RUNTIME_ERROR,
        "not_found",
        "The report has no network log.",
    )
    path = with_artifacts(tmp_path, {"network.har": json.dumps(log).encode()})
    host.call("load", {"path": str(path)})
    rows = host.call("report.network")
    assert rows["truncated"] is False
    first, second = rows["requests"]
    assert (first["start_ms"], len(first["url"])) == (500.0, report.MAX_URL_CHARACTERS)
    assert "mime_type" not in first and "bytes" not in first
    assert first["timings"] == {"dns": 1.5, "wait": 10, "receive": 1}
    assert second == {
        "start_ms": 1250.0,
        "duration_ms": 12.5,
        "method": "GET",
        "url": "https://example.com/app.js",
        "status": 200,
        "mime_type": "text/javascript",
        "bytes": 2048,
        "timings": {"dns": 1.5, "wait": 10, "receive": 1},
    }
    monkeypatch.setattr(report, "MAX_REQUESTS", 1)
    assert host.call("report.network") == {"requests": [first], "truncated": True}

    host.call("load", {"path": str(with_artifacts(tmp_path, {"network.har": b"[1, 2]"}))})
    assert host.refused("report.network")[1] == "archive_invalid"


def test_a_report_that_cannot_be_written_does_not_change_the_exit_of_the_run(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, hello()))})
    # A file is where the folder of the reports should be.
    host.call("run", {**RUN, "report_dir": str(tmp_path / "example.alyvix")})
    finished = host.until("run.finished")
    assert finished["exit"] == "ok"
    assert "report_path" not in finished
    told = [event["params"] for event in host.events if event["method"] == "log"]
    assert (told[-1]["level"], told[-1]["source"]) == ("error", "runtime")
    assert told[-1]["message"] == "The report file could not be written."


def test_a_run_closes_its_browser_session(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[web.WebSession] = []
    monkeypatch.setattr(web.WebSession, "close", lambda session: closed.append(session))
    run = Run(testcase.new(hello()), RunOptions("example"), new_run_id())
    assert run.execute().exit == "ok"
    assert len(closed) == 1


def test_a_run_takes_arguments_and_secrets(host: Host, tmp_path: Path) -> None:
    logic = document(
        graph(
            [START, node("say", "util.log", inputs={"message": {"param": "greeting"}})],
            ["start.then -> say"],
        ),
        parameters=[{"name": "greeting", "type": "string"}, {"name": "password", "type": "secret"}],
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    secrets = {"password": "not-a-real-password"}
    assert host.refused("run", {**RUN, "secrets": secrets}) == (
        -32602,
        None,
        "The parameter 'greeting' has no value.",
    )
    host.call("run", {**RUN, "arguments": {"greeting": "good morning"}, "secrets": secrets})
    assert host.until("run.finished")["exit"] == "ok"
    assert user_logs(host.events) == ["good morning"]
    assert "not-a-real-password" not in json.dumps(host.events)


def test_a_run_gives_a_page_the_file_that_its_starter_gave(
    host: Host, home: str, tmp_path: Path
) -> None:
    given = tmp_path / "notes.txt"
    given.write_text("from the machine", encoding="utf-8")

    def uploading(file: object) -> Message:
        return document(
            graph(
                [
                    START,
                    node("open", "web.goto", inputs={"url": home}),
                    node(
                        "give",
                        "web.upload_file",
                        inputs={
                            "locator": {"value": {"strategy": "label", "name": "Document"}},
                            "file": file,
                        },
                    ),
                    node(
                        "check",
                        "web.assert_text",
                        inputs={
                            "locator": {"value": {"strategy": "css", "value": "#got"}},
                            "expected": "notes.txt: from the machine",
                        },
                    ),
                ],
                ["start.then -> open", "open.then -> give", "give.then -> check"],
            ),
            parameters=[{"name": "document", "type": "file"}],
        )

    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, uploading({"param": "document"})))})
    # The file must be given, as a file, and it must be there.
    assert host.refused("run", RUN) == (-32602, None, "The parameter 'document' has no value.")
    assert host.refused("run", {**RUN, "arguments": {"document": str(given)}}) == (
        -32602,
        None,
        "The parameter 'document' is a file and must be given as one.",
    )
    missing = {"document": str(tmp_path / "missing.txt")}
    assert host.refused("run", {**RUN, "files": missing})[1:] == (
        "file_not_found",
        "The file of the parameter 'document' does not exist.",
    )
    files = {"document": str(given)}
    host.call("run", {**RUN, "files": files, "report_dir": str(tmp_path)})
    finished = host.until("run.finished")
    assert finished["exit"] == "ok", host.events
    # The report names the file, not the place where its starter keeps it.
    told = report.read(Path(finished["report_path"])).run["arguments"]
    assert told == {"document": "notes.txt"}

    # The same file, by a path that the test case writes itself, is still refused.
    host.events.clear()
    host.call("load", {"path": str(saved(tmp_path, uploading(str(given)), "written.alyvix"))})
    host.call("run", {**RUN, "files": files})
    finished = host.until("run.finished")
    assert (finished["exit"], finished["error_code"]) == ("failed", "file_not_allowed")


def test_a_test_case_with_problems_does_not_run(host: Host, tmp_path: Path) -> None:
    host.initialize()
    assert host.refused("run", RUN)[1:] == ("not_found", "No test case is loaded.")
    logic = document(graph([START, node("say", "util.log")]))
    host.call("load", {"path": str(saved(tmp_path, logic))})
    error = host.answer(host.send("run", RUN))["error"]
    assert error["message"] == "The test case has problems and cannot run."
    assert error["data"]["code"] == "testcase_invalid"
    assert [problem["code"] for problem in error["data"]["problems"]] == ["input_missing"]


def test_a_failure_of_the_test_case_is_the_exit_of_the_run_not_an_error(
    host: Host, tmp_path: Path
) -> None:
    logic = document(
        graph(
            [START, node("no", "flow.fail", inputs={"message": "It is not there."})],
            ["start.then -> no"],
        )
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    host.call("run", RUN)
    finished = host.until("run.finished")
    assert (finished["exit"], finished["state"]) == ("failed", 3)
    assert finished["error_message"] == "It is not there."
    assert finished["error_code"]


def test_stop_ends_a_run_and_the_exit_graph_still_runs(host: Host, tmp_path: Path) -> None:
    host.initialize()
    assert host.refused("stop")[1] == "wrong_state"
    host.call("load", {"path": str(saved(tmp_path, waiting()))})
    host.call("run", RUN)
    assert host.refused("run", RUN)[1] == "wrong_state"
    assert host.refused("load", {"path": "any.alyvix"})[1] == "wrong_state"
    began = time.monotonic()
    assert host.call("stop") == {}
    host.until("run.finished")
    assert time.monotonic() - began < 10
    assert user_logs(host.events) == ["exit ran"]


def test_break_ends_a_run_as_a_failure(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, waiting()))})
    host.call("run", RUN)
    assert host.call("break") == {}
    assert host.until("run.finished")["exit"] == "failed"
    assert user_logs(host.events) == ["fail ran", "exit ran"]


def test_shutdown_stops_the_run_and_ends_the_session(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, waiting()))})
    host.call("run", RUN)
    assert host.call("shutdown") == {}
    # The run was over before the answer.
    assert names(host.events)[-1] == "run.finished"
    assert host.ended() == 0


def test_the_host_that_goes_away_stops_the_run(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, waiting()))})
    host.call("run", RUN)
    began = time.monotonic()
    host.close()
    assert host.exit_code == 0
    assert time.monotonic() - began < 10


def test_a_stream_that_breaks_during_a_run_stops_the_run(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, waiting()))})
    host.call("run", RUN)
    began = time.monotonic()
    host.send_bytes(b"hello\r\n\r\n")
    while "error" not in (message := host.receive()):
        host.events.append(message)
    assert message["error"]["code"] == -32700
    host.until("run.finished")
    assert user_logs(host.events) == ["exit ran"]
    assert host.ended() == 1
    assert time.monotonic() - began < 10


class _Page(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (
            b"<!doctype html><title>Home</title><h1>Welcome</h1>"
            b'<input aria-label="Name"><input type="file" aria-label="Document"><p id="got"></p>'
            b"<script>document.querySelector('[type=file]').addEventListener('change',"
            b" async (event) => { const file = event.target.files[0];"
            b" document.getElementById('got').textContent = file.name + ': ' + await file.text();"
            b" });</script>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """The test output stays clean."""


def test_a_run_with_a_browser_works_on_the_thread_of_the_run(host: Host, tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        logic = document(
            graph([START, node("open", "web.goto", inputs={"url": url})], ["start.then -> open"])
        )
        host.initialize()
        host.call("load", {"path": str(saved(tmp_path, logic))})
        # Two runs: each starts and closes its own browser.
        for _ in range(2):
            host.events.clear()
            host.call("run", {**RUN, "report_dir": str(tmp_path)})
            finished = host.until("run.finished")
            assert finished["exit"] == "ok"
            # The report tells which browser ran.
            browser = report.read(Path(finished["report_path"])).run["browser"]
            assert (browser["engine"], browser["headless"]) == ("chromium", True)
            opened = [
                event["params"]
                for event in host.events
                if event["method"] == "span.finished" and event["params"]["kind"] == "node"
            ]
            assert [span["ref"]["node"] for span in opened] == ["open"]
            assert opened[0]["timing_source"] == "browser"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def home() -> Iterator[str]:
    """The address of a page on this machine."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


def recorded(host: Host, count: int) -> list[Message]:
    """The first `count` recorded actions, as soon as the server told them."""
    while True:
        told = [event["params"] for event in host.events if event["method"] == "record.action"]
        if len(told) >= count:
            return told[:count]
        host.events.append(host.receive())


def test_a_recording_tells_its_nodes_until_the_host_stops_it(host: Host, home: str) -> None:
    host.initialize()
    assert host.refused("record.stop")[1] == "wrong_state"
    assert host.call("record.start", {"url": home, "headed": False}) == {}
    opened, reached = recorded(host, 2)
    assert opened["node"] == {
        "id": "rec_1",
        "type": "web.goto",
        "inputs": {"url": {"value": home}},
    }
    assert (reached["node"]["type"], reached["node"]["inputs"]) == (
        "web.expect_url",
        {"url": {"value": home}},
    )
    # The pictures are files that the host reads: the page as the browser of a new test case
    # shows it.
    picture = reached["screenshot"]
    assert (picture["width"], picture["height"]) == (1280, 720)
    assert Path(picture["path"]).read_bytes()[1:4] == b"PNG"

    # While the user records, the test case is saved and checked, and nothing else starts.
    assert host.refused("run", RUN)[1] == "wrong_state"
    assert host.refused("record.start", {})[1] == "wrong_state"
    assert host.call("validate", {"testcase": hello()})["problems"] == []

    assert host.call("record.stop") == {}
    assert host.until("record.finished") == {"reason": "stopped"}
    assert names(host.events)[-1] == "record.finished"
    # The pictures stay for `save`, also when another recording starts, and go away with the
    # session.
    host.events.clear()
    host.call("record.start", {"headed": False, "screenshots": False})
    assert Path(picture["path"]).exists()
    host.call("record.stop")
    assert host.until("record.finished") == {"reason": "stopped"}
    assert "record.action" not in names(host.events)
    host.call("shutdown")
    assert host.ended() == 0
    assert not Path(picture["path"]).exists()


def test_save_puts_the_pictures_of_a_recording_into_the_file(
    host: Host, home: str, tmp_path: Path
) -> None:
    host.initialize()
    host.call("record.start", {"url": home, "headed": False})
    picture = recorded(host, 1)[0]["screenshot"]
    host.call("record.stop")
    host.until("record.finished")
    taken = Path(picture["path"])
    path = tmp_path / "recorded.alyvix"
    file = {
        "path": str(path),
        "testcase": hello(),
        "layout": {"format": 1, "graphs": {}, "functions": {}},
        "code": {},
    }
    new = {"id": "shot", "path": str(taken), "context": picture["context"]}

    # A picture that was lost, a file that the session did not write (it is never read) and a
    # screenshot that the file never had are left out, and the test case is saved.
    lost = {**new, "id": "lost", "path": str(taken.with_name("lost.png"))}
    other = tmp_path / "other.png"
    other.write_bytes(taken.read_bytes())
    foreign = {**new, "id": "foreign", "path": str(other)}
    result = host.call("save", {**file, "screenshots": [new, lost, foreign, {"id": "never"}]})
    (entry,) = result["screenshots"]["screenshots"]
    assert (entry["id"], entry["store"], entry["frame"]) == ("shot", "rec-1.axs", 0)
    assert (entry["width"], entry["height"], entry["context"]) == (1280, 720, picture["context"])

    # The file gives the same picture back.
    stored = host.call("screenshot.read", {"id": "shot"})
    assert (stored["width"], stored["height"]) == (1280, 720)
    read = Picture.from_png(Path(stored["path"]).read_bytes())
    assert read.pixels == Picture.from_png(taken.read_bytes()).pixels

    # A new picture that cannot be taken, under the id of a stored one: the stored one stays.
    again = host.call("save", {**file, "screenshots": [{**lost, "id": "shot"}]})
    assert again["screenshots"] == result["screenshots"]

    # Each id once.
    twice = host.refused("save", {**file, "screenshots": [{"id": "shot"}, {"id": "shot"}]})
    assert twice[0] == protocol.INVALID_PARAMS

    # A new picture goes into a new store; a store that no screenshot uses goes away.
    result = host.call("save", {**file, "screenshots": [{"id": "shot"}, {**new, "id": "again"}]})
    assert [(entry["id"], entry["store"]) for entry in result["screenshots"]["screenshots"]] == [
        ("shot", "rec-1.axs"),
        ("again", "rec-2.axs"),
    ]
    kept = host.call("save", {**file, "screenshots": [{"id": "again"}]})["screenshots"]
    entries = testcase.load(path).archive.paths()
    assert "assets/screenshots/rec-2.axs" in entries
    assert "assets/screenshots/rec-1.axs" not in entries
    assert host.refused("screenshot.read", {"id": "shot"})[1] == "not_found"

    # Without the list the file keeps what it has; an empty list removes everything.
    assert host.call("save", file)["screenshots"] == kept
    assert "screenshots" not in host.call("save", {**file, "screenshots": []})
    entries = testcase.load(path).archive.paths()
    assert not any(entry.startswith("assets/screenshots/") for entry in entries)


def test_a_recording_uses_the_browser_of_the_loaded_test_case(
    host: Host, home: str, tmp_path: Path
) -> None:
    logic = hello()
    logic["settings"]["browser"]["viewport"] = {"width": 400, "height": 200}
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    host.call("record.start", {"url": home, "headed": False})
    picture = recorded(host, 1)[0]["screenshot"]
    assert (picture["width"], picture["height"]) == (400, 200)
    assert picture["context"]["viewport"] == {"width": 400, "height": 200}
    folder = Path(picture["path"]).parent
    # A shutdown ends the recording first, and the pictures go away with the session.
    assert host.call("shutdown") == {}
    assert names(host.events)[-1] == "record.finished"
    assert host.ended() == 0
    assert not folder.exists()


def test_a_recording_that_waits_for_the_user_tells_nothing_before(host: Host, home: str) -> None:
    host.initialize()
    # Without the wait, the start address is told before the recording looks for a stop.
    host.call("record.start", {"url": home, "headed": False, "wait_for_user": True})
    host.call("record.stop")
    assert host.until("record.finished") == {"reason": "stopped"}
    assert "record.action" not in names(host.events)


def paging(url: str) -> Message:
    """A test case that opens a page and then writes a line; its exit graph writes one too.
    It has a secret parameter."""
    return document(
        graph(
            [
                START,
                node("open", "web.goto", inputs={"url": url}),
                node("say", "util.log", inputs={"message": "after"}),
            ],
            ["start.then -> open", "open.then -> say"],
        ),
        exit_=graph(
            [START, node("left", "util.log", inputs={"message": "exit ran"})],
            ["start.then -> left"],
        ),
        parameters=[{"name": "password", "type": "secret"}],
    )


UNTIL_OPEN = {
    **RUN,
    "until": {"graph": "main", "node": "open"},
    "secrets": {"password": "kept-out-123"},
}


def test_a_run_waits_after_a_node_and_the_user_records_in_its_browser(
    host: Host, home: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed: list[web.WebSession] = []
    close = web.WebSession.close

    def counted(session: web.WebSession) -> None:
        closed.append(session)
        close(session)

    monkeypatch.setattr(web.WebSession, "close", counted)
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, paging(home)))})
    nowhere = {**RUN, "until": {"graph": "main", "node": "nowhere"}}
    assert host.refused("run", nowhere)[1:] == (
        "not_found",
        "The node to run up to is not in the test case.",
    )
    host.call("run", UNTIL_OPEN)
    assert host.until("paused") == {
        "reason": "until",
        "graph": "main",
        "node": "open",
        "call_stack": [],
    }
    # The node is over, with its span; the node after it did not start.
    ended = [e["params"] for e in host.events if e["method"] == "span.finished"]
    assert [span["ref"] for span in ended] == [{"graph": "main", "node": "open"}]
    assert user_logs(host.events) == []
    assert host.refused("run", RUN)[1] == "wrong_state"
    assert host.call("validate")["problems"] == []

    # Two recordings, one after the other, in the browser of the run.
    for number, place in enumerate(("first", "second?word=kept-out-123")):
        host.events.clear()
        host.call("record.start", {"url": home + place, "screenshots": False})
        opened, reached = recorded(host, 2)
        # The ids go on, and a secret of the run is never in a recorded node.
        assert opened["node"] == {
            "id": f"rec_{2 * number + 1}",
            "type": "web.goto",
            "inputs": {"url": {"value": home + place.replace("kept-out-123", "***")}},
        }
        assert reached["node"]["type"] == "web.expect_url"
        assert host.refused("stop")[1] == "wrong_state"
        host.call("record.stop")
        assert host.until("record.finished") == {"reason": "stopped"}
        assert closed == []

    host.events.clear()
    assert host.call("stop") == {}
    assert host.refused("record.start", {})[1] == "wrong_state"
    assert host.until("run.finished")["error_code"] == "stop_requested"
    assert user_logs(host.events) == ["exit ran"]
    assert len(closed) == 1
    assert "kept-out-123" not in json.dumps(host.events)
    # The session is idle again.
    assert host.refused("record.stop")[1] == "wrong_state"
    assert host.call("validate")["problems"] == []


def test_a_shutdown_ends_a_run_that_waits_after_a_node(
    host: Host, home: str, tmp_path: Path
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, paging(home)))})
    host.call("run", UNTIL_OPEN)
    host.until("paused")
    assert host.call("shutdown") == {}
    assert names(host.events)[-1] == "run.finished"
    assert user_logs(host.events) == ["exit ran"]
    assert host.ended() == 0


def test_a_run_that_does_not_reach_its_node_ends_as_any_other(host: Host, tmp_path: Path) -> None:
    logic = document(
        graph(
            [
                START,
                node("no", "flow.fail", inputs={"message": "It is not there."}),
                node("say", "util.log", inputs={"message": "after"}),
            ],
            # Nothing leads to the second node.
            ["start.then -> no"],
        )
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    for target in ("no", "say"):
        host.events.clear()
        host.call("run", {**RUN, "until": {"graph": "main", "node": target}})
        assert host.until("run.finished")["exit"] == "failed"
        assert "paused" not in names(host.events)


@pytest.mark.parametrize(
    "unfinished",
    [
        # A node of a web page without its address.
        node("look", "util.log"),
        # A vision node that has no picture and no components yet.
        node("look", "vision.object", config={"components": []}),
    ],
)
def test_a_run_waits_before_a_node_with_problems_and_never_starts_it(
    host: Host, tmp_path: Path, unfinished: Message
) -> None:
    logic = document(
        graph(
            [
                START,
                node("say", "util.log", inputs={"message": "before"}),
                unfinished,
                node("after", "util.log", inputs={"message": "after"}),
            ],
            ["start.then -> say", "say.then -> look", "look.then -> after"],
        )
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    up_to = {**RUN, "until": {"graph": "main", "node": "look"}}
    # A run that would start the node is refused for its problems, as any other.
    assert host.refused("run", up_to)[1] == "testcase_invalid"
    host.call("run", {**up_to, "until_before": True})
    assert host.until("paused") == {
        "reason": "until",
        "graph": "main",
        "node": "look",
        "call_stack": [],
    }
    assert user_logs(host.events) == ["before"]
    # The host lets the run go on: the node never starts, and the run ends as a stopped one.
    host.call("resume")
    assert host.until("run.finished")["error_code"] == "stop_requested"
    assert user_logs(host.events) == ["before"]
    # At most the report says that the node was not executed.
    spans = [e["params"] for e in host.events if e["method"].startswith("span.")]
    looked = [span for span in spans if span["ref"].get("node") == "look"]
    assert all(span.get("status") == "not_executed" for span in looked)


# Nodes with a problem: a log without its message, a node of a type that nobody knows, a call of
# a function that is not there, and a log whose message comes from a sum without one of its
# numbers. Each with the other nodes and the data edges that it needs.
WRONG_NODES = [
    (node("wrong", "util.log"), [], []),
    (node("wrong", "no.such_type"), [], []),
    (node("wrong", "flow.call_function", config={"function": "gone"}), [], []),
    (
        node("wrong", "util.log"),
        [node("sum", "math.add", inputs={"b": 2})],
        ["sum.result => wrong.message"],
    ),
]


@pytest.mark.parametrize(("wrong", "more", "data"), WRONG_NODES)
def test_a_run_up_to_a_node_starts_with_problems_of_nodes_it_does_not_reach(
    host: Host, tmp_path: Path, wrong: Message, more: list[Message], data: list[str]
) -> None:
    logic = document(
        graph(
            [
                START,
                node("say", "util.log", inputs={"message": "before"}),
                node("look", "vision.object", config={"components": []}),
                wrong,
                *more,
            ],
            ["start.then -> say", "say.then -> look", "look.then -> wrong", *data],
        )
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    up_to = {**RUN, "until": {"graph": "main", "node": "look"}, "until_before": True}
    host.call("run", up_to)
    assert host.until("paused")["node"] == "look"
    host.call("resume")
    assert host.until("run.finished")["error_code"] == "stop_requested"


@pytest.mark.parametrize(("wrong", "more", "data"), WRONG_NODES)
def test_a_run_up_to_a_node_fails_at_a_node_with_a_problem_that_it_reaches(
    host: Host, tmp_path: Path, wrong: Message, more: list[Message], data: list[str]
) -> None:
    logic = document(
        graph(
            [
                START,
                node("say", "util.log", inputs={"message": "before"}),
                wrong,
                *more,
                node("look", "vision.object", config={"components": []}),
            ],
            ["start.then -> say", "say.then -> wrong", "wrong.then -> look", *data],
        )
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    up_to = {**RUN, "until": {"graph": "main", "node": "look"}, "until_before": True}
    host.call("run", up_to)
    finished = host.until("run.finished")
    assert (finished["exit"], finished["error_code"]) == ("failed", "node_invalid")
    # The sentence names the node with the problem, by the name that an editor shows.
    assert re.match(
        r"The node '[^']*(wrong|sum)' has a problem and cannot run\. \S", finished["error_message"]
    )
    assert "paused" not in names(host.events)
    assert user_logs(host.events) == ["before"]


def test_a_run_up_to_a_node_is_refused_for_a_problem_of_the_test_case_itself(
    host: Host, tmp_path: Path
) -> None:
    logic = document(
        graph(
            [START, node("look", "vision.object", config={"components": []})],
            ["start.then -> look"],
        )
    )
    # Two parameters with one name: no node has this problem.
    logic["parameters"] = [{"name": "user", "type": "string"}, {"name": "user", "type": "string"}]
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    up_to = {**RUN, "until": {"graph": "main", "node": "look"}, "until_before": True}
    code, name, _ = host.refused("run", up_to)
    assert (code, name) == (-32000, "testcase_invalid")


def test_the_inspector_works_in_the_browser_of_a_recording(host: Host, home: str) -> None:
    host.initialize()
    # No browser is open.
    assert host.refused("inspect.start")[1] == "wrong_state"
    host.call("record.start", {"url": home, "headed": False, "screenshots": False})
    recorded(host, 2)
    assert host.call("inspect.start") == {}
    outline = host.call("inspect.outline")
    assert outline["truncated"] is False
    heading = next(row for row in outline["rows"] if row["role"] == "heading")
    assert (heading["name"], heading["attributes"]) == ("Welcome", {"level": "1"})

    by_row = host.call("inspect.pick", {"ref": heading["ref"]})
    best = by_row["candidates"][0]
    assert (best["locator"], best["unique"]) == (
        {"strategy": "role", "role": "heading", "name": "Welcome", "exact": True},
        True,
    )
    assert by_row["properties"]["tag"] == "h1"
    rect = by_row["rect"]
    assert heading["rect"] == rect
    assert host.call("inspect.pick", {"x": rect["x"] + 2, "y": rect["y"] + 2}) == by_row
    assert host.call("inspect.pick", {"ref": "e99999"}) == {"candidates": []}
    assert host.refused("inspect.pick", {"x": 1, "y": 1, "ref": "e1"})[0] == -32602

    assert host.call("inspect.test_locator", {"locator": best["locator"]}) == {
        "count": 1,
        "rects": [rect],
    }
    broken = {"locator": {"strategy": "css", "value": "h1[["}}
    assert host.refused("inspect.test_locator", broken)[1:] == (
        "locator_invalid",
        "The browser cannot read this locator.",
    )
    assert host.call("inspect.stop") == {}
    host.call("record.stop")
    assert host.until("record.finished") == {"reason": "stopped"}
    assert host.refused("inspect.outline")[1] == "wrong_state"


def test_the_inspector_of_a_run_that_waits_never_tells_a_secret(
    host: Host, home: str, tmp_path: Path
) -> None:
    field = {"strategy": "role", "role": "textbox", "name": "Name"}
    logic = document(
        graph(
            [
                START,
                node("open", "web.goto", inputs={"url": home}),
                node(
                    "type",
                    "web.fill",
                    inputs={"locator": {"value": field}, "value": {"param": "password"}},
                ),
            ],
            ["start.then -> open", "open.then -> type"],
        ),
        parameters=[{"name": "password", "type": "secret"}],
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, logic))})
    host.call("run", {**UNTIL_OPEN, "until": {"graph": "main", "node": "type"}})
    host.until("paused")
    outline = host.call("inspect.outline")
    typed = next(row for row in outline["rows"] if row["role"] == "textbox")
    # The page shows what the run typed; the host does not get it.
    assert typed["text"] == "***"
    found = host.call("inspect.pick", {"ref": typed["ref"]})
    assert found["candidates"][0]["locator"] == {**field, "exact": True}
    # A run that waits gives a picture of its page, for a vision node.
    shot = host.call("capture.screenshot")
    assert Path(shot["path"]).is_file()
    assert shot["context"]["viewport"] == {"width": shot["width"], "height": shot["height"]}
    # The run ends while the user can still pick: the rest of it has the page for itself.
    assert host.call("inspect.start") == {}
    host.call("stop")
    host.until("run.finished")
    assert host.refused("inspect.stop")[1] == "wrong_state"
    assert "kept-out-123" not in json.dumps([host.events, outline, found])


def test_a_browser_that_cannot_start_ends_the_recording_with_its_reason(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_browser(_session: web.WebSession) -> None:
        raise web.WebFailure("browser_missing", "The browser is not installed.")

    monkeypatch.setattr(web.WebSession, "start", no_browser)
    host.initialize()
    host.call("record.start", {"headed": False})
    assert host.until("record.finished") == {
        "reason": "failed",
        "error_message": "The browser is not installed.",
    }
    # The session goes on.
    assert host.call("validate", {"testcase": hello()})["problems"] == []


def test_the_session_command_talks_on_the_standard_streams() -> None:
    process = subprocess.Popen(
        [sys.executable, "-m", "alyvix", "session", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    try:
        for request_id, method, params in (
            (1, "initialize", {"protocol_version": 1, "host": HOST}),
            (2, "validate", {"testcase": hello()}),
            (3, "shutdown", {}),
        ):
            protocol.write_message(
                process.stdin,
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
            )
        output, _ = process.communicate(timeout=PATIENCE_S)
    finally:
        process.kill()
    assert process.returncode == 0
    # Only messages of the protocol are on the standard output.
    answers = []
    while output:
        header, _, rest = output.partition(b"\r\n\r\n")
        length = int(header.removeprefix(b"Content-Length: "))
        answers.append(json.loads(rest[:length]))
        output = rest[length:]
    assert [answer["id"] for answer in answers] == [1, 2, 3]
    assert answers[0]["result"]["runtime_version"] == __version__
    assert answers[1]["result"]["problems"] == []
    assert answers[2]["result"] == {}


# Debugging -----------------------------------------------------------------------------------


def say(node_id: str, message: object) -> Message:
    return node(node_id, "util.log", inputs={"message": message})


def debugged() -> Message:
    """`main` says "first", calls the function `f` (which says "inside" and its variable
    `local`), says "grouped" and "more" in a group, then says the variable `word`."""
    main = graph(
        [
            START,
            say("first", "first"),
            node("call", "flow.call_function", config={"function": "f"}, inputs={"value": "in"}),
            say("grouped", "grouped"),
            say("more", "more"),
            say("last", {"var": "word"}),
        ],
        [
            "start.then -> first",
            "first.then -> call",
            "call.then -> grouped",
            "grouped.then -> more",
            "more.then -> last",
        ],
        groups=[{"id": "g", "name": "Group", "nodes": ["grouped", "more"]}],
    )
    called = function(
        [
            node("entry", "flow.function_entry"),
            say("inside", "inside"),
            say("back", {"var": "local"}),
            node("done", "flow.return"),
        ],
        ["entry.then -> inside", "inside.then -> back", "back.then -> done"],
        inputs={"value": "string"},
        variables=[{"name": "local", "type": "string", "default": "mine"}],
    )
    return document(
        main,
        functions={"f": called},
        variables=[
            {"name": "word", "type": "string", "default": "old"},
            {"name": "count", "type": "integer"},
        ],
    )


def breakpoints(*places: str) -> Message:
    nodes = [dict(zip(("graph", "node"), place.split(":"), strict=True)) for place in places]
    return {"nodes": nodes, "code": []}


def step(host: Host, command: str) -> tuple[str, str, str]:
    """Let the run that waits go on with this command; why and where it waits next."""
    host.events.clear()
    host.call(command)
    stop = host.until("paused")
    assert names(host.events)[0] == "resumed"
    return stop["reason"], stop["graph"], stop["node"]


def test_a_debug_run_waits_at_breakpoints_and_goes_on_by_steps(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, debugged()))})
    host.call("set_breakpoints", breakpoints("main:call"))
    for command in ("pause", "resume", "step_over", "get_variables"):
        assert host.refused(command)[1] == "wrong_state"

    # A run that is not a debug run does not wait at a breakpoint.
    host.call("run", RUN)
    assert host.until("run.finished")["exit"] == "ok"
    assert "paused" not in names(host.events)

    host.events.clear()
    host.call("debug", {"options": RUN, "stop_on_entry": True})
    assert host.until("paused") == {
        "reason": "entry",
        "graph": "main",
        "node": "start",
        "call_stack": [],
    }
    assert host.refused("run", RUN)[1] == "wrong_state"
    assert step(host, "resume") == ("breakpoint", "main", "call")
    # The node with the breakpoint did not start yet.
    assert user_logs(host.events) == ["first"]

    # Into the function, over a node of it, and out of it.
    assert step(host, "step_into") == ("step", "f", "entry")
    assert host.until("paused")["call_stack"] == [{"graph": "main", "node": "call"}]
    assert step(host, "step_over") == ("step", "f", "inside")
    assert step(host, "step_out") == ("step", "main", "grouped")
    # Out of the group.
    assert step(host, "step_out") == ("step", "main", "last")
    host.events.clear()
    host.call("resume")
    assert host.until("run.finished")["exit"] == "ok"
    assert user_logs(host.events) == ["old"]

    # A step over stays out of the function that the node calls and of the group that
    # comes next. The breakpoints can change while the run waits.
    host.call("set_breakpoints", breakpoints("main:first"))
    host.events.clear()
    host.call("debug", {"options": RUN})
    assert host.until("paused")["reason"] == "breakpoint"
    assert step(host, "step_over") == ("step", "main", "call")
    host.call("set_breakpoints", breakpoints("f:back"))
    assert step(host, "step_over") == ("breakpoint", "f", "back")
    assert step(host, "step_out") == ("step", "main", "grouped")
    assert step(host, "step_over") == ("step", "main", "more")
    host.call("stop")
    finished = host.until("run.finished")
    assert finished["error_code"] == "stop_requested"
    assert "last" not in user_logs(host.events)


def test_the_steps_over_and_out_of_groups_in_groups(host: Host, tmp_path: Path) -> None:
    order = ["first", "open", "name", "send", "check", "last"]
    main = graph(
        [START, *(say(name, name) for name in order)],
        [f"{one}.then -> {two}" for one, two in itertools.pairwise(["start", *order])],
        groups=[
            {"id": "page", "name": "Page", "nodes": ["open", "check"]},
            {"id": "form", "name": "Form", "parent": "page", "nodes": ["name", "send"]},
        ],
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, document(main)))})

    def steps(start: str, *commands: str) -> list[str]:
        """Where the run waits after each step of a debug run that begins at a node."""
        host.call("set_breakpoints", breakpoints(f"main:{start}"))
        host.events.clear()
        host.call("debug", {"options": RUN})
        assert host.until("paused")["node"] == start
        found = [step(host, command)[2] for command in commands]
        host.call("stop")
        host.until("run.finished")
        return found

    # From a node in no group: the page is one step.
    assert steps("first", "step_over") == ["last"]
    # From the page: the form is one step.
    assert steps("open", "step_over", "step_over") == ["check", "last"]
    assert steps("open", "step_out") == ["last"]
    # From the form: its nodes, then the page around it.
    assert steps("name", "step_over", "step_over") == ["send", "check"]
    assert steps("name", "step_out", "step_out") == ["check", "last"]
    # Out of the graph from a node in no group: the run goes on to its end.
    host.call("set_breakpoints", breakpoints("main:first"))
    host.events.clear()
    host.call("debug", {"options": RUN})
    host.until("paused")
    host.events.clear()
    host.call("step_out")
    assert host.until("run.finished")["exit"] == "ok"
    assert "paused" not in names(host.events)


def test_the_values_of_a_run_that_waits_are_read_and_changed(host: Host, tmp_path: Path) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, debugged()))})
    host.call("set_breakpoints", breakpoints("f:back"))
    host.call("debug", {"options": RUN})
    assert host.until("paused")["node"] == "back"
    assert host.call("get_variables") == {
        "variables": [
            {"name": "word", "type": "string", "value": "old"},
            {"name": "count", "type": "integer", "value": None},
            {"name": "local", "function": "f", "type": "string", "value": "mine"},
        ]
    }
    assert host.call("set_variable", {"name": "word", "value": "new"}) == {}
    assert host.call("set_variable", {"name": "local", "function": "f", "value": "ours"}) == {}
    wrong_type = host.refused("set_variable", {"name": "count", "value": "many"})
    assert wrong_type[0] == protocol.INVALID_PARAMS
    assert host.refused("set_variable", {"name": "nothing", "value": 1})[1] == "not_found"
    elsewhere = {"name": "local", "function": "other", "value": "x"}
    assert host.refused("set_variable", elsewhere)[1] == "not_found"

    # A pin gives the value it has now: an input reads its source, an output what the node
    # gave when it ran.
    pin = {"graph": "f", "node": "back", "pin": "message", "direction": "input"}
    assert host.call("evaluate_pin", pin) == {"type": "string", "value": "ours"}
    given = {"graph": "f", "node": "entry", "pin": "value", "direction": "output"}
    assert host.call("evaluate_pin", given) == {"type": "string", "value": "in"}
    assert host.refused("evaluate_pin", {**pin, "graph": "main", "node": "last"})[1] == "not_found"
    assert host.refused("evaluate_pin", {**given, "pin": "nothing"})[1] == "not_found"

    host.events.clear()
    host.call("resume")
    assert host.until("run.finished")["exit"] == "ok"
    assert user_logs(host.events) == ["ours", "grouped", "more", "new"]


def test_a_pause_waits_before_the_next_node_and_is_in_no_budget(host: Host, tmp_path: Path) -> None:
    main = graph(
        [START, node("wait", "flow.delay", inputs={"duration": 500}), say("after", "after")],
        ["start.then -> wait", "wait.then -> after"],
        groups=[{"id": "g", "name": "Group", "nodes": ["wait", "after"], "budget_ms": 1000}],
    )
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, document(main)))})
    host.call("run", RUN)
    while host.until("node.started")["ref"]["node"] != "wait":
        host.events.clear()
    host.call("pause")
    stop = host.until("paused")
    assert (stop["reason"], stop["node"]) == ("pause", "after")
    # Longer than what is left of the budget of the group: the wait does not use it up.
    time.sleep(0.8)
    host.events.clear()
    host.call("resume")
    assert host.until("run.finished")["exit"] == "ok"
    assert user_logs(host.events) == ["after"]


def test_a_run_that_waits_after_a_node_goes_on_when_the_host_says_so(
    host: Host, tmp_path: Path
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, debugged()))})
    host.call("run", {**RUN, "until": {"graph": "main", "node": "first"}})
    assert host.until("paused")["reason"] == "until"
    assert step(host, "step_over") == ("step", "main", "call")
    host.events.clear()
    host.call("resume")
    assert host.until("run.finished")["exit"] == "ok"


def test_a_picture_of_the_page_is_captured_and_an_object_is_tried_on_it(
    host: Host, home: str, tmp_path: Path
) -> None:
    host.initialize()
    assert host.refused("capture.screenshot")[1] == "wrong_state"
    host.call("record.start", {"url": home, "headed": False, "screenshots": False})
    recorded(host, 2)
    shot = host.call("capture.screenshot")
    picture = Picture.from_png(Path(shot["path"]).read_bytes())
    assert (shot["width"], shot["height"]) == (picture.width, picture.height) == (1280, 720)
    assert shot["context"]["viewport"] == {"width": 1280, "height": 720}
    # Each picture is a file of its own.
    assert host.call("capture.screenshot")["path"] != shot["path"]

    # The heading of the page, drawn on that picture: its template is cut from the picture.
    heading = {"x": 8, "y": 16, "width": 170, "height": 48}
    main = {
        "id": "c1",
        "type": "image",
        "rect": heading,
        "image": {"template": "n2_c1.png", "threshold": 0.9, "colors": True},
    }
    drawn = {"image_path": shot["path"], "definition_path": shot["path"]}
    tried = host.call("vision.test", {**drawn, "config": {"components": [main]}})
    assert tried["found"]
    assert tried["matches"] == [{"component_id": "c1", "found": True, "rect": heading}]
    # The page itself, as it is now.
    live = {"definition_path": shot["path"], "config": {"components": [main]}}
    assert host.call("vision.test", live)["matches"] == tried["matches"]

    # A sub that is not there: the object is not found, and the main still says where it is.
    sides = dict.fromkeys(("left", "up", "right", "down"), False)
    absent = {
        "id": "c2",
        "type": "rectangle",
        "rect": {"x": 300, "y": 300, "width": 300, "height": 300},
        "region": {"rect": {"x": 280, "y": 280, "width": 340, "height": 340}, "unlimited": sides},
        "rectangle": {"width": {"min": 295, "max": 305}, "height": {"min": 295, "max": 305}},
    }
    partly = host.call("vision.test", {**drawn, "config": {"components": [main, absent]}})
    assert not partly["found"]
    assert partly["matches"] == [*tried["matches"], {"component_id": "c2", "found": False}]

    # A component that cannot be used: the refusal names it, and carries its id.
    unset = {
        **{name: value for name, value in absent.items() if name != "rectangle"},
        "type": "text",
        "text": {"mode": "check", "language": "eng"},
    }
    refused = host.answer(
        host.send("vision.test", {**drawn, "config": {"components": [main, unset]}})
    )["error"]
    assert refused["message"] == "The component 'c2': This text needs a pattern to look for."
    assert refused["data"] == {"code": "pattern_missing", "component_id": "c2"}

    # Without the picture it was drawn on, a template must be one of the test case.
    alone = {"image_path": shot["path"], "config": {"components": [main]}}
    assert host.refused("vision.test", alone)[1] == "template_missing"
    assert host.refused("vision.test", {**drawn, "config": {"components": []}})[1] == (
        "components_invalid"
    )
    # Only a picture of the session is read.
    other = tmp_path / "other.png"
    other.write_bytes(Path(shot["path"]).read_bytes())
    assert host.refused("vision.test", {**alone, "image_path": str(other)})[1] == "not_found"
    assert host.refused("vision.suggest", {"image_path": str(other)})[1] == "not_found"

    boxes = host.call("vision.suggest", {"image_path": shot["path"]})["boxes"]
    assert boxes
    assert all(0 <= box["x"] and box["x"] + box["width"] <= 1280 for box in boxes)

    # The pictures stay when the browser is gone: an object can still be tried on them.
    host.call("record.stop")
    host.until("record.finished")
    assert host.refused("vision.test", live)[1] == "wrong_state"
    assert host.call("vision.test", {**drawn, "config": {"components": [main]}})["found"]


def vision_steps(home: str) -> Message:
    """A test case that opens a page, finds its heading and looks for a text that is not
    there, with a picture of every step."""
    logic = document(
        graph(
            [
                START,
                node("open", "web.goto", inputs={"url": home}),
                node("heading", "vision.read_text", inputs={"mode": "check", "pattern": "Welc"}),
                node(
                    "absent",
                    "vision.read_text",
                    inputs={"mode": "check", "pattern": "Goodbye"},
                    timeout_ms=500,
                    on_failure="continue",
                ),
            ],
            ["start.then -> open", "open.then -> heading", "heading.then -> absent"],
        )
    )
    logic["settings"]["screenshots"]["on_success"] = True
    return logic


def span_of(path: Path, node_id: str) -> Message:
    found: Message = next(
        span for span in report.read(path).spans if span["ref"].get("node") == node_id
    )
    return found


def test_a_picture_of_a_step_of_a_report_is_captured_with_the_context_of_the_run(
    host: Host, home: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, vision_steps(home)))})
    host.call("run", {**RUN, "report_dir": str(tmp_path)})
    path = Path(host.until("run.finished")["report_path"])
    found, absent = span_of(path, "heading"), span_of(path, "absent")
    assert (found["status"], absent["status"]) == ("ok", "timed_out")
    assert set(absent["screenshots"]) == {"on_failure"}

    shot = host.call(
        "capture.report", {"path": str(path), "span_id": found["span_id"], "role": "on_success"}
    )
    picture = Picture.from_png(Path(shot["path"]).read_bytes())
    assert (shot["width"], shot["height"]) == (picture.width, picture.height) == (1280, 800)
    assert Path(shot["path"]).parent.name == "captured"
    browser = report.read(path).run["browser"]
    assert shot["context"] == {
        "viewport": {"width": 1280, "height": 800},
        "device_scale_factor": 1,
        "browser_engine": "chromium",
        "browser_version": browser["version"],
        "color_scheme": "light",
        "locale": "en-US",
        "operating_system": report.read(path).run["platform"],
        "font_rendering": {"win32": "directwrite", "darwin": "coretext"}.get(
            sys.platform, "freetype"
        ),
    }
    assert shot["missing"] == []
    # The picture of a step that failed, and the commands of drawing work on both.
    failed = {"path": str(path), "span_id": absent["span_id"], "role": "on_failure"}
    assert host.call("capture.report", failed)["path"] != shot["path"]
    assert host.call("vision.suggest", {"image_path": shot["path"]})["boxes"]
    heading = {"x": 8, "y": 16, "width": 170, "height": 48}
    main = {
        "id": "c1",
        "type": "image",
        "rect": heading,
        "image": {"template": "n2_c1.png", "threshold": 0.9, "colors": True},
    }
    tried = host.call(
        "vision.test",
        {
            "image_path": shot["path"],
            "definition_path": shot["path"],
            "config": {"components": [main]},
        },
    )
    assert tried["matches"] == [{"component_id": "c1", "found": True, "rect": heading}]

    # The refusals: no such step or picture, a file that is not a report, a picture too large.
    wrong_role = {**failed, "role": "on_success"}
    assert host.refused("capture.report", wrong_role)[1] == "not_found"
    assert host.refused("capture.report", {**failed, "span_id": 999})[1] == "not_found"
    assert (
        host.refused("capture.report", {**failed, "path": str(tmp_path / "gone.alyvix")})[1]
        == "file_not_found"
    )
    not_a_report = str(saved(tmp_path, hello(), "case.alyvix"))
    assert host.refused("capture.report", {**failed, "path": not_a_report})[1:] == (
        "archive_invalid",
        "The file cannot be used: this file is a test case, not a report.",
    )
    (tmp_path / "text.alyvix").write_text("no archive", encoding="utf-8")
    assert (
        host.refused("capture.report", {**failed, "path": str(tmp_path / "text.alyvix")})[1]
        == "archive_invalid"
    )
    for wrong in ({**failed, "role": "definition"}, {**failed, "span_id": 0}, {"path": str(path)}):
        assert host.refused("capture.report", wrong)[0] == protocol.INVALID_PARAMS
    monkeypatch.setattr(session_server, "_MAX_CAPTURE_PIXELS", 1280 * 800 - 1)
    assert host.refused("capture.report", failed)[1] == "picture_too_large"


def test_a_report_tells_no_member_of_a_context_that_the_run_may_have_changed(
    host: Host, home: str, tmp_path: Path
) -> None:
    host.initialize()
    host.call("load", {"path": str(saved(tmp_path, vision_steps(home)))})
    host.call("run", {**RUN, "report_dir": str(tmp_path)})
    path = Path(host.until("run.finished")["report_path"])
    found = span_of(path, "heading")
    archive = Archive.read(path.read_bytes())
    # A node that can change the colour scheme and the locale, and a viewport of the end of
    # the run that does not give the size of the picture.
    logic = json.loads(archive.get("testcase/testcase.json") or b"")
    logic["graphs"]["main"]["nodes"].append({"id": "dark", "type": "web.emulate_media"})
    archive.insert("testcase/testcase.json", json.dumps(logic).encode())
    run = json.loads(archive.get(report.RUN_ENTRY) or b"")
    run["browser"]["viewport"] = {"width": 1000, "height": 700}
    archive.insert(report.RUN_ENTRY, json.dumps(run).encode())
    changed = tmp_path / "changed.report.alyvix"
    changed.write_bytes(archive.to_bytes())
    shot = host.call(
        "capture.report", {"path": str(changed), "span_id": found["span_id"], "role": "on_success"}
    )
    assert shot["missing"] == ["viewport", "device_scale_factor", "color_scheme", "locale"]
    assert set(shot["context"]) == {
        "browser_engine",
        "browser_version",
        "operating_system",
        "font_rendering",
    }


def test_a_recording_has_the_browser_that_the_host_names(host: Host, home: str) -> None:
    host.initialize()
    browser = {
        "engine": "chromium",
        "viewport": {"width": 1000, "height": 700},
        "device_scale_factor": 1,
        "locale": "en-US",
    }
    start = {"url": home, "headed": False, "screenshots": False}
    host.call("record.start", {**start, "browser": browser})
    recorded(host, 2)
    shot = host.call("capture.screenshot")
    assert (shot["width"], shot["height"]) == (1000, 700)
    assert shot["context"]["viewport"] == browser["viewport"]
    host.call("record.stop")
    host.until("record.finished")
    # Settings that no test case can have start no browser.
    small = {**browser, "viewport": {"width": 0, "height": 700}}
    assert host.refused("record.start", {**start, "browser": small})[0] == protocol.INVALID_PARAMS
