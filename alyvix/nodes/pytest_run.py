# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A test file for pytest as the script of a `code.script` node.

pytest itself collects and runs the tests, in this process, with the official plug-in of the
browser library: the fixtures (`page`, `context`, those of the file and of the module
`conftest` of `code/lib/`) behave as the user expects. A small plug-in of ours connects the
tests to the run. Each test is one detail span under the node, named by its test id, with
the spans of its actions inside; a failed test is a failed span with its message, a test that
a mark skips is not executed. A failed test does not stop the next ones, and the node fails
when a test failed.

The file is written into a folder of its own for the time of the tests, with `conftest.py`
next to it; the other modules of `code/lib/` are imported from memory, as for every code
node. This module needs pytest: it is imported only when the extra `alyvix-alpha[pytest]` is
installed.
"""

import contextlib
import io
import logging
import sys
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Final

import pytest

from alyvix.flow import NodeContext, NodeFailure
from alyvix.flow.code import Declared
from alyvix.perf import SpanRecorder
from alyvix.web import WebSession, library_hook

_LOG: Final = logging.getLogger(__name__)
# The longest message of a failed test in its span: the first lines say what was expected.
_MESSAGE_CHARACTERS: Final = 500


def _name(item: pytest.Item) -> str:
    """The id of a test without its file: `test_search[chromium]`, `TestOrders::test_one`."""
    return item.nodeid.partition("::")[2] or item.nodeid


def _short(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _MESSAGE_CHARACTERS else text[: _MESSAGE_CHARACTERS - 3] + "..."


class _Tests:
    """The plug-in that connects the tests of one pytest session to the run."""

    def __init__(self, ctx: NodeContext, session: WebSession) -> None:
        self._ctx = ctx
        self._session = session
        self._recorder = ctx.service(SpanRecorder)
        self.collected: list[str] = []
        self.failed: list[str] = []
        # Why pytest could not read the file; None when it could.
        self.unreadable: str | None = None
        # The picture of the page at the first failure.
        self.picture: bytes | None = None
        self._ended: set[str] = set()
        # Of the test that runs now: its span is open, why it failed, why it skipped itself.
        self._begun = False
        self._message: str | None = None
        self._skipped: str | None = None

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed and self.unreadable is None:
            # The last line names the error; the lines before it are the trace.
            lines = [line for line in report.longreprtext.splitlines() if line.strip()]
            self.unreadable = _short(lines[-1].removeprefix("E").strip()) if lines else ""

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.collected = [_name(item) for item in session.items]

    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        # pytest has looked at the skip marks by now and makes the fixtures next: what they
        # do in the browser is inside the span of the test.
        self._begun = self._recorder.begin_detail(self._ctx.position, _name(item))

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[None]
    ) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        report = yield
        reason = "" if call.excinfo is None else str(call.excinfo.value)
        if report.failed and self._message is None and call.excinfo is not None:
            self._message = _short(call.excinfo.exconly())
            self._keep_picture(item)
        elif report.skipped and self._begun:
            self._skipped = reason
        elif report.skipped:
            name = _name(item)
            self._recorder.not_reached(self._ctx.position, [Declared(name, None)])
            self._ctx.log("info", f"The test {name} was skipped: {reason}")
        return report

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(
        self, item: pytest.Item, nextitem: pytest.Item | None
    ) -> Generator[None, object, object]:
        self._begun, self._message, self._skipped = False, None, None
        try:
            return (yield)
        finally:
            self._end(_name(item))

    def _end(self, name: str) -> None:
        self._ended.add(name)
        if self._message is not None:
            self.failed.append(name)
        if not self._begun:
            return
        position = self._ctx.position
        if self._message is not None:
            self._recorder.end_detail(position, failure=NodeFailure("test_failed", self._message))
        elif self._skipped is not None:
            # The test had begun: its span says what it did until it skipped itself.
            self._recorder.end_detail(position, attributes={"skipped": self._skipped})
            self._ctx.log("info", f"The test {name} skipped itself: {self._skipped}")
        else:
            self._recorder.end_detail(position)

    def _keep_picture(self, item: pytest.Item) -> None:
        """Keep the picture of the page of a test that failed, before pytest closes the page.
        The call hook took it when a call of the library failed; after another error it is
        taken here."""
        if self.picture is not None:
            return
        kept = self._session.code_picture
        page = getattr(item, "funcargs", {}).get("page")
        if kept is None and page is not None:
            kept = library_hook.picture(page, self._session.private_texts)
        self.picture = kept

    def not_run(self) -> list[Declared]:
        """The tests that pytest found and did not come to."""
        return [Declared(name, None) for name in self.collected if name not in self._ended]


def run_tests(ctx: NodeContext, source: str, conftest: str | None) -> None:
    """Run the tests of a test file with pytest; `conftest` is the text of the module
    `conftest` of the test case, when it has one. Raises `NodeFailure` when a test failed or
    pytest could not run the tests."""
    session = ctx.service(WebSession)
    tests = _Tests(ctx, session)
    said = io.StringIO()
    known = set(sys.modules)
    with tempfile.TemporaryDirectory(prefix="alyvix-tests-") as folder:
        root = Path(folder)
        file = root / f"{ctx.node_id}.py"
        file.write_text(source, encoding="utf-8", newline="\n")
        if conftest is not None:
            (root / "conftest.py").write_text(conftest, encoding="utf-8", newline="\n")
        # An empty file of settings: pytest then looks for no other one above the folder.
        settings = root / "pytest.ini"
        settings.write_text("[pytest]\n", encoding="utf-8")
        arguments = [
            str(file),
            f"--rootdir={root}",
            f"--config-file={settings}",
            # No module of the tests stays under a short name that the next run would find.
            "--import-mode=importlib",
            # Only the two text streams of Python: the events of the run go on to its host.
            "--capture=sys",
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            # The spans of a run need one clock and one parent: the tests run in this process.
            "-p",
            "no:xdist",
            # What the run settings own.
            f"--browser={session.settings.engine}",
            "--video=off",
            "--tracing=off",
            "--screenshot=off",
            f"--output={root / 'results'}",
        ]
        try:
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                code = pytest.main(arguments, plugins=[tests])
        finally:
            for name in set(sys.modules) - known:
                if str(getattr(sys.modules[name], "__file__", None) or "").startswith(folder):
                    del sys.modules[name]
    _LOG.debug("pytest ended with %s and said:\n%s", code, said.getvalue())
    ctx.service(SpanRecorder).not_reached(ctx.position, tests.not_run())
    session.code_picture = tests.picture
    if tests.unreadable is not None:
        raise NodeFailure(
            "tests_invalid", f"pytest could not read the test file: {tests.unreadable}"
        )
    if tests.failed:
        raise NodeFailure(
            "tests_failed",
            f"{len(tests.failed)} of {len(tests.collected)} tests failed: "
            f"{', '.join(tests.failed)}.",
        )
    if code == pytest.ExitCode.NO_TESTS_COLLECTED:
        raise NodeFailure("tests_missing", "pytest found no test in the file.")
    if code != pytest.ExitCode.OK:
        _LOG.warning("pytest ended with %s and said:\n%s", code, said.getvalue())
        raise NodeFailure(
            "tests_not_run",
            "pytest could not run the tests. The log of the program has what it said.",
        )
