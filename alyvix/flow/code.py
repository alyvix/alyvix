# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Code nodes (`code.python`, `code.script`): what is read from their files without running
them, and the node whose code runs now.

A file is only parsed with the `ast` module here: the code is never executed to find the pins
of a `code.python` node or the measures that a file declares.
"""

import ast
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, wait
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from threading import Thread
from types import CodeType
from typing import Any, Final

from alyvix.flow.interpreter import NodeContext
from alyvix.flow.pins import SCALAR_TYPES, format_type, parse_type

PYTHON: Final = "code.python"
SCRIPT: Final = "code.script"
# The Python names of an annotation, as types of the type system.
_TYPES: Final = {
    "str": "string",
    "int": "integer",
    "float": "float",
    "bool": "boolean",
    "datetime": "datetime",
    "list": "list<any>",
    "dict": "map<string,any>",
    "Any": "any",
}
_MEASURES: Final = frozenset({"measure", "measured"})

# The detail levels of a web step (`common.schema.json#/$defs/detailLevel`).
DETAIL_LEVELS: Final = ("none", "basic", "web_vitals", "network", "full")

_RUNNING: ContextVar[NodeContext | None] = ContextVar("alyvix_code_node", default=None)
# The detail level that the innermost `perf.measure` block of the running code asks for.
_DETAIL: ContextVar[str | None] = ContextVar("alyvix_code_detail", default=None)
# True in code that runs on a thread of its own (`run_apart`).
_APART: ContextVar[bool] = ContextVar("alyvix_code_apart", default=False)
# The functions that start the browser library, of its two interfaces.
_LIBRARY_STARTS: Final = frozenset({"sync_playwright", "async_playwright"})


def path_of(node_id: str) -> str:
    """The file of a code node in the archive."""
    return f"code/{node_id}.py"


class CodeInvalid(Exception):
    """A code file that cannot be used. `message` is safe to show to a user."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Signature:
    """The function of a `code.python` file, with its pins as the config of the node has
    them."""

    function: str
    inputs: list[dict[str, Any]]
    outputs: list[dict[str, Any]]


@dataclass(frozen=True)
class Declared:
    """A measure that a code file declares: `perf.measure` or `@perf.measured` with a
    literal name, outside of every `if`, loop and exception handler."""

    name: str
    # The declared measure around it; None when it is directly inside the node.
    parent: str | None


# The syntax tree of a text takes many times its size in memory.
MAX_CODE_CHARACTERS: Final = 2 * 1024 * 1024


def parse(source: str, path: str) -> tuple[ast.Module, CodeType]:
    """The syntax tree of a code file and its compiled code. Raises `CodeInvalid`."""
    if len(source) > MAX_CODE_CHARACTERS:
        raise CodeInvalid(
            "The code is larger than 2 MiB. Put a part of it into another node or into a module."
        )
    try:
        tree = ast.parse(source, path)
        return tree, compile(tree, path, "exec")
    except SyntaxError as error:
        where = f" at line {error.lineno}" if error.lineno else ""
        raise CodeInvalid(f"The code has a syntax error{where}.") from None
    except RecursionError:
        # An expression nested thousands of times: the parser of Python gives up.
        raise CodeInvalid("The code is nested too deeply to be read.") from None


def signature(tree: ast.Module) -> Signature:
    """The pins of a `code.python` file: the parameters of its function after `ctx` are the
    inputs (with a default: optional), the names of its return annotation are the outputs.
    Raises `CodeInvalid`."""
    function = _marked(tree)
    arguments = function.args
    if arguments.posonlyargs or arguments.vararg or arguments.kwarg:
        raise CodeInvalid(
            f"The function at line {function.lineno} can have only named parameters: "
            "no *args, **kwargs or /."
        )
    if not arguments.args:
        raise CodeInvalid(
            f"The function at line {function.lineno} needs ctx as its first parameter."
        )
    positional = arguments.args[1:]
    with_default = {item.arg for item in positional[len(positional) - len(arguments.defaults) :]}
    with_default |= {
        item.arg
        for item, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
        if default is not None
    }
    inputs = [
        {"id": item.arg, "type": _type(item.annotation, item.arg, function.lineno)}
        | ({"optional": True} if item.arg in with_default else {})
        for item in (*positional, *arguments.kwonlyargs)
    ]
    return Signature(function.name, inputs, _outputs(function))


def measures_in(tree: ast.Module, *, script: bool) -> list[Declared]:
    """The measures a code file declares, in the order of the file: in the whole file for a
    script, in the function of the node for `code.python`. Raises `CodeInvalid`."""
    statements = tree.body if script else _marked(tree).body
    found: dict[str, Declared] = {}
    for item in _declared(statements, None):
        found.setdefault(item.name, item)
    return list(found.values())


def code_pins(testcase: Mapping[str, Any], code: Mapping[str, str]) -> list[dict[str, Any]]:
    """The pins of the `code.python` nodes of a test case that follows its schema, as their
    files say them and as the config of each node must repeat them: graph, node, inputs,
    outputs. A file that is missing or cannot be read gives nothing (the validation says
    why)."""
    found: list[dict[str, Any]] = []
    for graph, body in (*testcase["graphs"].items(), *testcase["functions"].items()):
        for node in body["nodes"]:
            source = code.get(path_of(node["id"]))
            if node["type"] != PYTHON or source is None:
                continue
            try:
                read = signature(parse(source, path_of(node["id"]))[0])
            except CodeInvalid:
                continue
            found.append(
                {"graph": graph, "node": node["id"], "inputs": read.inputs, "outputs": read.outputs}
            )
    return found


def declared_measures(testcase: Mapping[str, Any], code: Mapping[str, str]) -> list[dict[str, str]]:
    """The measures declared in the code nodes of a test case that follows its schema, as
    `validate` gives them: graph, node, name. Empty when `measures.declared_from_code` is off;
    a file that cannot be read declares nothing (the validation says why)."""
    if not testcase["settings"]["measures"]["declared_from_code"]:
        return []
    found: list[dict[str, str]] = []
    for graph, body in (*testcase["graphs"].items(), *testcase["functions"].items()):
        for node in body["nodes"]:
            source = code.get(path_of(node["id"]))
            if node["type"] not in (PYTHON, SCRIPT) or source is None:
                continue
            try:
                tree, _ = parse(source, path_of(node["id"]))
                declared = measures_in(tree, script=node["type"] == SCRIPT)
            except CodeInvalid:
                continue
            found += [{"graph": graph, "node": node["id"], "name": item.name} for item in declared]
    return found


# The node that runs code -----------------------------------------------------------------------


@contextmanager
def running_code(ctx: NodeContext) -> Iterator[None]:
    """The code that runs inside this block belongs to this node."""
    token = _RUNNING.set(ctx)
    try:
        yield
    finally:
        _RUNNING.reset(token)


@contextmanager
def asking_detail(level: str | None) -> Iterator[None]:
    """The calls of `alyvix.web` inside this block collect this detail level. None changes
    nothing."""
    if level is None:
        yield
        return
    token = _DETAIL.set(level)
    try:
        yield
    finally:
        _DETAIL.reset(token)


def detail_level() -> str:
    """The detail level of a call of `alyvix.web` now: the one of the measure block around
    it, else the one of the code node."""
    return _DETAIL.get() or running().detail_level


def run_apart[T](act: Callable[[], T]) -> T:
    """Run code that starts the browser library itself, on a thread of its own, and wait for
    it. The library starts once on a thread, and the thread of the run is the one of the
    browser of the run; so this code has its own thread, as when Python runs it alone. What
    it raises is raised here."""
    done: Future[T] = Future()

    def work() -> None:
        _APART.set(True)
        try:
            done.set_result(act())
        except BaseException as error:  # handed to the thread of the run, which raises it
            done.set_exception(error)

    # A daemon: a run that is interrupted does not wait for code that nothing can stop.
    Thread(target=copy_context().run, args=(work,), name="alyvix-code", daemon=True).start()
    # In short waits: on Windows a wait without an end does not see an interrupt of the user.
    while not done.done():
        wait([done], timeout=0.2)
    return done.result()


def apart() -> bool:
    """True in code that `run_apart` runs: it has a browser of its own, not the one of the
    run."""
    return _APART.get()


def code_context() -> NodeContext | None:
    """The code node whose code runs now; None outside of one."""
    return _RUNNING.get()


def running() -> NodeContext:
    """The code node whose code runs now. Raises `RuntimeError` outside of one."""
    ctx = _RUNNING.get()
    if ctx is None:
        raise RuntimeError(
            "alyvix.web and alyvix.perf work only in the code of a code node, while a test "
            "case runs."
        )
    return ctx


# Reading ---------------------------------------------------------------------------------------


def starts_library(tree: ast.AST) -> bool:
    """True when the code uses a function that starts the browser library. An import of it
    alone is not a use: the code that the converter keeps from a script has the imports of
    the script."""
    names = set(_LIBRARY_STARTS)
    for item in ast.walk(tree):
        if isinstance(item, ast.alias) and item.name in _LIBRARY_STARTS and item.asname:
            names.add(item.asname)
    return any(
        (isinstance(item, ast.Name) and item.id in names)
        or (isinstance(item, ast.Attribute) and item.attr in _LIBRARY_STARTS)
        for item in ast.walk(tree)
    )


def has_tests(tree: ast.Module) -> bool:
    """True when the file is a test file for pytest: a test function or a test class is at
    its top."""
    return any(
        (isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef) and item.name.startswith("test_"))
        or (isinstance(item, ast.ClassDef) and item.name.startswith("Test"))
        for item in tree.body
    )


def imported(tree: ast.AST) -> set[str]:
    """The modules that the code imports by a name of the first level."""
    found: set[str] = set()
    for item in ast.walk(tree):
        if isinstance(item, ast.Import):
            found.update(name.name.partition(".")[0] for name in item.names)
        elif isinstance(item, ast.ImportFrom) and item.module and item.level == 0:
            found.add(item.module.partition(".")[0])
    return found


def _marked(tree: ast.Module) -> ast.FunctionDef:
    """The function of the file that `@node` marks."""
    marked = [
        statement
        for statement in tree.body
        if isinstance(statement, ast.FunctionDef)
        and any(_named(decorator, "node") for decorator in statement.decorator_list)
    ]
    if len(marked) != 1:
        raise CodeInvalid("The code needs exactly one function marked with @node.")
    return marked[0]


def _named(expression: ast.expr, name: str) -> bool:
    """`name` or `something.name`."""
    if isinstance(expression, ast.Name):
        return expression.id == name
    return isinstance(expression, ast.Attribute) and expression.attr == name


def _type(annotation: ast.expr | None, name: str, line: int) -> str:
    """The type of the type system that an annotation names; `any` without one."""
    if annotation is None:
        return "any"
    if isinstance(annotation, ast.Name) and annotation.id in _TYPES:
        return _TYPES[annotation.id]
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        container, element = parse_type(annotation.value)
        if element in SCALAR_TYPES:
            return format_type(container, element)
    if isinstance(annotation, ast.Subscript) and isinstance(annotation.value, ast.Name):
        inner = annotation.slice
        if annotation.value.id == "list":
            return format_type("list", _scalar(inner, name, line))
        if (
            annotation.value.id == "dict"
            and isinstance(inner, ast.Tuple)
            and len(inner.elts) == 2
            and _named(inner.elts[0], "str")
        ):
            return format_type("map", _scalar(inner.elts[1], name, line))
    raise CodeInvalid(f"The type of '{name}' at line {line} is not a type that Alyvix knows.")


def _scalar(annotation: ast.expr, name: str, line: int) -> str:
    """The type of the items of a list or a map: a list of lists is not a type."""
    found = _type(annotation, name, line)
    if "<" in found:
        raise CodeInvalid(f"The type of '{name}' at line {line} is not a type that Alyvix knows.")
    return found


def _outputs(function: ast.FunctionDef) -> list[dict[str, Any]]:
    returns = function.returns
    if returns is None or (isinstance(returns, ast.Constant) and returns.value is None):
        return []
    if isinstance(returns, ast.Dict):
        names = [
            key.value
            for key in returns.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        ]
        if len(names) == len(returns.keys):
            return [
                {"id": name, "type": _type(value, name, function.lineno)}
                for name, value in zip(names, returns.values, strict=True)
            ]
    raise CodeInvalid(
        f"The function at line {function.lineno} must declare its outputs as a dict of names "
        'and types, for example -> {"total": float}.'
    )


def _declared(statements: Sequence[ast.stmt], parent: str | None) -> Iterator[Declared]:
    """The measures that certainly begin when these statements run to their end."""
    for statement in statements:
        if isinstance(statement, ast.With):
            inner = parent
            for item in statement.items:
                name = _measure_name(item.context_expr)
                if name is not None:
                    yield Declared(name, inner)
                    inner = name
            yield from _declared(statement.body, inner)
        elif isinstance(statement, ast.Try | ast.TryStar):
            # The handlers and `else` may not run; `finally` always does.
            yield from _declared(statement.body, parent)
            yield from _declared(statement.finalbody, parent)
        elif isinstance(statement, ast.FunctionDef):
            for decorator in statement.decorator_list:
                name = _measure_name(decorator)
                if name is not None:
                    yield Declared(name, parent)


def _measure_name(expression: ast.expr) -> str | None:
    """The literal name of `perf.measure(...)`, `perf.measured(...)` or `measure(...)`."""
    if not isinstance(expression, ast.Call):
        return None
    called = expression.func
    if isinstance(called, ast.Name):
        function = called.id
    elif isinstance(called, ast.Attribute) and _named(called.value, "perf"):
        function = called.attr
    else:
        return None
    if function not in _MEASURES:
        return None
    first = expression.args[0] if expression.args else None
    if first is None:
        first = next((item.value for item in expression.keywords if item.arg == "name"), None)
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value:
        return first.value
    return None
