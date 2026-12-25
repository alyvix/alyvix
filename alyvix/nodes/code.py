# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Code nodes. `code.python` calls the function that `@node` marks in `code/<node id>.py`,
with the inputs of the node as its arguments, and gives what it returns as the outputs;
`code.script` runs a whole file; a file with tests for pytest is run by pytest
(`pytest_run`).

The code runs in this process, on the thread of the run. Code that starts the browser
library itself (`sync_playwright`, `async_playwright`) has a browser of its own and runs on a
thread of its own, while the thread of the run waits for it. While the code runs, `code/lib/`
is on the import path; the modules loaded from there are forgotten when the node ends, so the code
of one run never sees the code of another. A failure of the code is a failure of the node:
the user gets the kind of the error and its line, the technical log the whole trace.
"""

import ast
import importlib.abc
import importlib.machinery
import importlib.util
import logging
import sys
import traceback
import types
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from alyvix.flow import NodeContext, NodeFailure, TypeMismatch, convert
from alyvix.flow.code import (
    CodeInvalid,
    Declared,
    has_tests,
    imported,
    measures_in,
    parse,
    path_of,
    run_apart,
    running_code,
    signature,
    starts_library,
)
from alyvix.nodes.registry import Registry
from alyvix.perf import SpanRecorder
from alyvix.web.session import missing_browser

_LOG: Final = logging.getLogger(__name__)
_LIB: Final = "code/lib/"
_ABSENT: Final = object()

NODES = Registry()


class CodeContext:
    """The `ctx` that the function of a `code.python` node gets: the parameters and the
    variables of the test case, and the log of the run."""

    def __init__(self, node: NodeContext) -> None:
        self._node = node

    @property
    def params(self) -> Mapping[str, object]:
        """The values of the parameters, read only. A secret is a `Secret`."""
        return self._node.parameters

    def variable(self, name: str) -> object:
        return self._node.variable(name)

    def set_variable(self, name: str, value: object) -> None:
        self._node.set_variable(name, value)

    def log(self, message: str, level: str = "info") -> None:
        """A line of the run log: `debug`, `info`, `warning` or `error`."""
        self._node.log(level, message)


@dataclass(frozen=True)
class _Loaded:
    program: types.CodeType
    # The function that `@node` marks; None for a script.
    function: str | None
    declared: list[Declared]
    # The code starts the browser library itself: it runs on a thread of its own.
    apart: bool
    # A script that is a test file: pytest runs it.
    tests: bool


class CodeFiles:
    """The code files of the test case that runs: a service of the run for its code nodes."""

    def __init__(
        self,
        files: Mapping[str, str],
        *,
        declared_from_code: bool,
        folder: Path | None = None,
        packages: Path | None = None,
    ) -> None:
        """`files` are the entries under `code/` by their path; `declared_from_code` is the
        setting of the test case that reads the measures declared in the code. `folder` is
        where a debug run wrote the files: the compiled code then carries the names of those
        files, so that the debugger of an IDE finds them. `packages` is the folder of the
        installed packages that `requirements.txt` asks for."""
        self._files = dict(files)
        self._packages = None if packages is None else str(packages)
        self._declared_from_code = declared_from_code
        self._folder = folder
        self._loaded: dict[str, _Loaded] = {}

    @property
    def folder(self) -> Path | None:
        """Where a debug run wrote the files; None when they are only in memory."""
        return self._folder

    def file_name(self, entry: str) -> str:
        """The file name that the compiled code of an entry carries."""
        return entry if self._folder is None else str(self._folder / entry)

    def entry_of(self, file_name: str | None) -> str | None:
        """The entry (`code/...`) that compiled code with this file name comes from; None
        for code that is not of the test case."""
        if file_name is None:
            return None
        if self._folder is not None:
            try:
                file_name = Path(file_name).relative_to(self._folder).as_posix()
            except ValueError:
                return None
        return file_name if file_name.startswith("code/") else None

    def load(self, node_id: str, *, script: bool) -> _Loaded:
        """The compiled file of a code node, read once for a run."""
        path = path_of(node_id)
        if path not in self._loaded:
            source = self._files.get(path)
            if source is None:
                raise NodeFailure("code_missing", f"The code file {path} is missing.")
            try:
                tree, program = parse(source, self.file_name(path))
                function = None if script else signature(tree).function
                declared = measures_in(tree, script=script) if self._declared_from_code else []
            except CodeInvalid as error:
                raise NodeFailure("code_invalid", error.message) from None
            tests = script and has_tests(tree)
            # The plug-in of pytest for the browser library starts the library.
            apart = tests or self._starts_library(tree)
            self._loaded[path] = _Loaded(program, function, declared, apart, tests)
        return self._loaded[path]

    def _starts_library(self, tree: ast.Module) -> bool:
        """True when the file, or a module of `code/lib/` that it loads, starts the browser
        library itself."""
        waiting: list[ast.Module] = [tree]
        seen: set[str] = set()
        while waiting:
            current = waiting.pop()
            if starts_library(current):
                return True
            for name in imported(current) - seen:
                seen.add(name)
                source = self._files.get(f"{_LIB}{name}.py")
                if source is None:
                    continue
                try:
                    waiting.append(ast.parse(source))
                except SyntaxError:
                    # The import of the module says it when the code runs.
                    continue
        return False

    def text(self, entry: str) -> str | None:
        """The text of an entry under `code/`; None when the test case does not have it."""
        return self._files.get(entry)

    def apart(self, node_id: str) -> bool:
        """True when the script of this node starts the browser library itself. A file that
        cannot be loaded does not: its node says why when it runs."""
        try:
            return self.load(node_id, script=True).apart
        except NodeFailure:
            return False

    @contextmanager
    def importable(self) -> Iterator[None]:
        """`code/lib/` and the packages of the test case on the import path for the time of
        the block. Then the modules loaded from `code/lib/` are forgotten; those of the
        packages stay, as a compiled module cannot be loaded twice."""
        library = _Library(
            {
                path.removeprefix(_LIB).removesuffix(".py"): source
                for path, source in self._files.items()
                if path.startswith(_LIB)
            },
            self.file_name,
        )
        # Last: a module of the program or of an installed package keeps its name.
        sys.meta_path.append(library)
        if self._packages is not None:
            sys.path.append(self._packages)
        try:
            yield
        finally:
            if self._packages is not None:
                sys.path.remove(self._packages)
            sys.meta_path.remove(library)
            for name in library.loaded:
                sys.modules.pop(name, None)


class _Library(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Finds and loads the modules of `code/lib/` from memory: they are never written to a
    disk."""

    def __init__(self, sources: Mapping[str, str], file_name: Callable[[str], str]) -> None:
        self._sources = sources
        self._file_name = file_name
        self.loaded: list[str] = []

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: types.ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        if path is not None or fullname not in self._sources:
            return None
        return importlib.machinery.ModuleSpec(fullname, self, origin=f"{_LIB}{fullname}.py")

    def exec_module(self, module: types.ModuleType) -> None:
        name = module.__name__
        self.loaded.append(name)
        program = compile(self._sources[name], self._file_name(f"{_LIB}{name}.py"), "exec")
        # Running the code of the test case is what a code node is for.
        exec(program, module.__dict__)  # noqa: S102


@NODES.node("code.python")
def python(ctx: NodeContext) -> str:
    loaded = ctx.service(CodeFiles).load(ctx.node_id, script=False)
    arguments: dict[str, object] = {}
    for pin in ctx.setting("inputs", list):
        if pin.get("optional"):
            value = ctx.input(pin["id"], _ABSENT, as_type=pin["type"])
            if value is _ABSENT:
                # The default of the function is used.
                continue
        else:
            value = ctx.input(pin["id"], as_type=pin["type"])
        arguments[pin["id"]] = value
    result = _run(ctx, loaded, arguments)
    outputs = ctx.setting("outputs", list)
    if not outputs:
        return "then"
    if not isinstance(result, dict):
        raise NodeFailure("code_result_invalid", "The function must return a dict of its outputs.")
    for pin in outputs:
        if pin["id"] not in result:
            raise NodeFailure("output_missing", f"The function did not return '{pin['id']}'.")
        try:
            ctx.set_output(pin["id"], convert(result[pin["id"]], pin["type"]))
        except TypeMismatch as error:
            raise NodeFailure("type_mismatch", f"The output '{pin['id']}': {error}.") from None
    return "then"


@NODES.node("code.script")
def script(ctx: NodeContext) -> str:
    _run(ctx, ctx.service(CodeFiles).load(ctx.node_id, script=True), {})
    return "then"


def _run(ctx: NodeContext, loaded: _Loaded, arguments: Mapping[str, object]) -> object:
    """Run the file of the node, then its function. A declared measure that the code did not
    reach before it stopped is reported as not executed."""
    recorder = ctx.service(SpanRecorder)
    # shortcut: the code itself is not stopped when the time of the node ends or when a stop
    # is asked; only its calls of alyvix.web see the time that is left. Check the requests in
    # the functions of alyvix.web and alyvix.perf if long code without web calls is seen.
    # A script is the main module, as when Python runs it; a node file is a module of its own.
    module = types.ModuleType("__main__" if loaded.function is None else f"code_{ctx.node_id}")
    files = ctx.service(CodeFiles)

    def act() -> object:
        if files.folder is None:
            _leave_the_debugger()
        if loaded.tests:
            _tests(ctx, files)
            return None
        # Running the code of the test case is what a code node is for.
        exec(loaded.program, module.__dict__)  # noqa: S102
        if loaded.function is None:
            return None
        return getattr(module, loaded.function)(CodeContext(ctx), **arguments)

    try:
        with files.importable(), running_code(ctx):
            try:
                return run_apart(act) if loaded.apart else act()
            except NodeFailure:
                raise
            except (Exception, SystemExit) as error:
                _LOG.warning("the code of the node %s stopped", ctx.node_id, exc_info=error)
                raise missing_browser(error) or NodeFailure(
                    "code_error",
                    f"The code stopped with {type(error).__name__}{_place(files, error)}.",
                ) from None
    except BaseException:
        recorder.not_reached(ctx.position, loaded.declared)
        raise


def _leave_the_debugger() -> None:
    """Take this thread away from a debugger that stayed attached to the process after a debug
    run. The code of this run is only in memory: the breakpoints of the IDE are those of the
    files of a debug run, and the debugger would take this code for the same code and stop in
    it, on a line that the IDE cannot show."""
    debugger = sys.modules.get("debugpy")
    if debugger is not None and debugger.is_client_connected():
        debugger.trace_this_thread(False)


def _tests(ctx: NodeContext, files: CodeFiles) -> None:
    """Run the file of the node, a test file, with pytest."""
    if any(importlib.util.find_spec(name) is None for name in ("pytest", "pytest_playwright")):
        raise NodeFailure(
            "pytest_missing",
            "This script is a test file for pytest. Install what runs it: "
            "pip install alyvix-alpha[pytest]",
        )
    # It needs pytest, which is not installed with the package itself.
    from alyvix.nodes.pytest_run import run_tests

    run_tests(ctx, files)


def _place(files: CodeFiles, error: BaseException) -> str:
    """The line of the code of the test case where an error happened, for the message."""
    file, line = None, None
    for frame, number in traceback.walk_tb(error.__traceback__):
        entry = files.entry_of(frame.f_code.co_filename)
        if entry is not None:
            file, line = entry, number
    # A module of code/lib/ with a syntax error: the place is in the error, not in a frame.
    if isinstance(error, SyntaxError) and (entry := files.entry_of(error.filename)) is not None:
        file, line = entry, error.lineno
    return "" if line is None else f" at line {line} of {file}"
