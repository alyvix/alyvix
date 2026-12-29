# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A Python script of the browser library as a test case.

The script is read, never run. Each statement becomes nodes when the mapping table and the
rules below know it; a statement they do not know is kept as it is, in a code node that
works on the page of the run. After every statement the test case is checked as `alyvix
validate` checks it: nodes that would not pass are taken back and the statement is kept as
code, so the converter never writes a graph that cannot run.
"""

import ast
import copy
import itertools
import re
import textwrap
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from alyvix.convert import mapping
from alyvix.convert.draft import Draft, Json, Value, literal
from alyvix.convert.mapping import Call
from alyvix.flow import validation
from alyvix.flow.values import TEMPLATE_NAME

_ENGINES: Final = ("chromium", "firefox", "webkit")
_STARTERS: Final = ("sync_playwright", "async_playwright")
_IDENTIFIER: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
# A parameter with such a name is a secret: its value is in no file and in no report.
_SECRET_NAME: Final = re.compile(r"pass(word|wd)?|pwd|secret|token", re.IGNORECASE)
# Parameters of the library that change nothing in a graph.
_IGNORED: Final = frozenset({"no_wait_after"})
_LAUNCH_IGNORED: Final = frozenset({"headless", "slow_mo"})
# Options of a browser context -> settings of the browser of a test case.
_CONTEXT_SETTINGS: Final = {
    "viewport": "viewport",
    "locale": "locale",
    "timezone_id": "timezone",
    "color_scheme": "color_scheme",
    "user_agent": "user_agent",
    "device_scale_factor": "device_scale_factor",
    "ignore_https_errors": "ignore_certificate_errors",
}
# Fixtures of the pytest plug-in of the library that a test case does not need.
_FIXTURES: Final[Mapping[str, Literal["context", "browser", "playwright", "object"]]] = {
    "context": "context",
    "browser": "browser",
    "playwright": "playwright",
    "browser_name": "object",
    "browser_type": "object",
}
_TEXT_STRATEGIES: Final = {
    "get_by_text": "text",
    "get_by_label": "label",
    "get_by_placeholder": "placeholder",
    "get_by_alt_text": "alt",
    "get_by_title": "title",
}
_ROLE_OPTIONS: Final = frozenset(
    {"checked", "disabled", "expanded", "include_hidden", "level", "pressed", "selected"}
)
_FILTERS: Final = frozenset({"has_text", "has_not_text", "has", "has_not", "visible"})
_COMPARISONS: Final[Mapping[type[ast.cmpop], str]] = {
    ast.Eq: "compare.eq",
    ast.NotEq: "compare.ne",
    ast.Lt: "compare.lt",
    ast.LtE: "compare.le",
    ast.Gt: "compare.gt",
    ast.GtE: "compare.ge",
}
_ARITHMETIC: Final[Mapping[type[ast.operator], str]] = {
    ast.Add: "math.add",
    ast.Sub: "math.sub",
    ast.Mult: "math.mul",
}
_CONVERSIONS: Final = {
    "str": ("convert.to_string", "text", "string"),
    "int": ("convert.to_integer", "result", "integer"),
    "float": ("convert.to_float", "result", "float"),
}
_ANNOTATIONS: Final = {"string": "str", "integer": "int", "float": "float", "boolean": "bool"}
_NUMBERS: Final = ("integer", "float")
_PRINT: Final = 'print = lambda *values, sep=" ", **_: ctx.log(sep.join(map(str, values)))'
# The function of a code node; a script is unlikely to have one with this name.
_NODE_FUNCTION: Final = "kept_code"
# Names that a script cannot have, for what a reader of another language found in it:
# `with <step>("name"):` is a named step, `<use>(option=...)` gives options of the
# browser context to every test, and the function `<exit>` is what runs after the tests.
# A locator that names a field for a password.
_PASSWORD_FIELD: Final = re.compile(r"passw|passcode|pwd", re.IGNORECASE)
STEP: Final = "<step>"
USE: Final = "<use>"
EXIT: Final = "<exit>"
TOO_DEEP: Final = (
    "The script is nested too deeply to be read: brackets or blocks are inside each other "
    "hundreds of times. Choose the script as it was written, not a packed one."
)


class ConversionError(Exception):
    """The file cannot become a test case. The message is for the user."""


@dataclass(frozen=True)
class Note:
    """Something the user should know about the conversion. `code`: statements that are
    kept as code; `attention`: something to look at before the test case is used; `info`:
    something of the script that the test case does in another way."""

    kind: Literal["code", "attention", "info"]
    # The line of the script; 0 for the script as a whole.
    line: int
    message: str
    node: str | None = None


@dataclass(frozen=True)
class Conversion:
    """A converted script: `testcase.json`, the code files by their path in the archive, and
    what the user should know."""

    testcase: Json
    code: Mapping[str, str]
    notes: tuple[Note, ...]


class _Unmapped(Exception):
    """A statement has no nodes: it is kept as code."""


@dataclass(frozen=True)
class _Symbol:
    """What a name of the script stands for."""

    kind: Literal[
        "playwright",
        "browser",
        "context",
        "page",
        "locator",
        "popup",
        "download",
        "variable",
        "object",
    ]
    # A locator: its page, its steps (parent first), and the expression that made it.
    page: str = ""
    steps: tuple[Json, ...] = ()
    made: ast.expr | None = None


class _Sync(ast.NodeTransformer):
    """The same program with the synchronous interface of the library: a code node works on
    the page of the run, which is a synchronous one."""

    def visit_Await(self, node: ast.Await) -> ast.AST:
        self.generic_visit(node)
        return node.value

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        self.generic_visit(node)
        return ast.copy_location(
            ast.FunctionDef(
                name=node.name,
                args=node.args,
                body=node.body,
                decorator_list=node.decorator_list,
                returns=node.returns,
                type_params=node.type_params,
            ),
            node,
        )

    def visit_AsyncWith(self, node: ast.AsyncWith) -> ast.AST:
        self.generic_visit(node)
        return ast.copy_location(ast.With(items=node.items, body=node.body), node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> ast.AST:
        self.generic_visit(node)
        return ast.copy_location(
            ast.For(target=node.target, iter=node.iter, body=node.body, orelse=node.orelse), node
        )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST:
        if node.module == "playwright.async_api":
            node.module = "playwright.sync_api"
            for alias in node.names:
                if alias.name == "async_playwright":
                    alias.name = "sync_playwright"
        return node


def convert(source: str) -> Conversion:
    """Convert the text of a Python script or of a pytest file of the browser library."""
    try:
        try:
            tree = ast.parse(source)
        except SyntaxError as error:
            raise ConversionError(
                f"Line {error.lineno} of the script is not valid Python: {error.msg}. "
                "Correct the script and convert it again."
            ) from None
        asynchronous = any(isinstance(node, ast.Await) for node in ast.walk(tree))
        _Sync().visit(tree)
        script = Script(ast.fix_missing_locations(tree))
        if asynchronous:
            script.note(
                "info",
                0,
                "The script waited for each call with 'await'. A test case runs one step after "
                "the other, so the code that is kept calls the same functions without it.",
            )
        return script.convert()
    except RecursionError:
        # Thousands of operators in a row: Python may parse them, but not walk the tree.
        raise ConversionError(TOO_DEEP) from None


def _is_main_guard(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.If)
        and isinstance(statement.test, ast.Compare)
        and isinstance(statement.test.left, ast.Name)
        and statement.test.left.id == "__name__"
    )


def _starts_library(expression: ast.expr) -> bool:
    """`sync_playwright()` or `sync_playwright().start()`."""
    if isinstance(expression, ast.Call) and isinstance(expression.func, ast.Attribute):
        if expression.func.attr == "start":
            return _starts_library(expression.func.value)
        return expression.func.attr in _STARTERS
    return (
        isinstance(expression, ast.Call)
        and isinstance(expression.func, ast.Name)
        and expression.func.id in _STARTERS
    )


def _loaded(nodes: Iterable[ast.AST]) -> Iterator[ast.Name]:
    for node in nodes:
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Load):
                yield inner


def _stored(nodes: Iterable[ast.AST]) -> list[str]:
    """The names that the statements give a value to, in their order, each once."""
    found: dict[str, None] = {}
    for node in nodes:
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Store):
                found[inner.id] = None
    return list(found)


def _has(nodes: Iterable[ast.AST], kinds: tuple[type[ast.stmt], ...]) -> bool:
    """True when one of the statements, or a statement inside them but not inside a function
    of theirs, is of one of the kinds."""
    for node in nodes:
        if isinstance(node, kinds):
            return True
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if _has(ast.iter_child_nodes(node), kinds):
            return True
    return False


def _literal_type(value: object) -> str:
    """The type of a value written in the script; `any` for one that only its input can
    judge (a position, a list of mixed values)."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list) and value:
        kinds = {_literal_type(item) for item in value}
        if len(kinds) == 1 and (kind := kinds.pop()) in (*_ANNOTATIONS, "any"):
            return f"list<{kind}>" if kind != "any" else "any"
    return "any"


def _annotation(kind: str, *, output: bool) -> str:
    """The annotation of a parameter or of an output of a code node for a type."""
    if kind == "any":
        return "Any" if output else ""
    if kind in _ANNOTATIONS:
        return _ANNOTATIONS[kind]
    for holder, written in (("list<", "list[{}]"), ("map<string,", "dict[str, {}]")):
        element = kind.removeprefix(holder).removesuffix(">")
        if kind.startswith(holder) and element in _ANNOTATIONS:
            return written.format(_ANNOTATIONS[element])
    return repr(kind)


class Script:
    """A script as a syntax tree of Python, on its way to a test case. `titles` are the
    names of the groups of its test functions, for a script that names its tests with a
    sentence. `source` are the lines of a script in another language: what has no node
    cannot be kept as Python code then, and is kept as a comment in a node that fails
    until somebody writes its code."""

    def __init__(
        self,
        tree: ast.Module,
        *,
        titles: Mapping[str, str] | None = None,
        source: Sequence[str] | None = None,
    ) -> None:
        self._tree = tree
        self._titles = titles or {}
        self._source = source
        self._draft = Draft()
        self._symbols: dict[str, _Symbol] = {}
        # The names of the open pages, in the order the pages opened, and the current one.
        self._open: list[str] = []
        self._current: str | None = None
        self._opened_one = False
        # The time budget that the script gave to every action.
        self._timeout: int | None = None
        self._notes: list[Note] = []
        self._inlined: list[str] = []
        self._loops = 0
        self._functions = {
            statement.name: statement
            for statement in tree.body
            if isinstance(statement, ast.FunctionDef)
        }
        self._imports = [s for s in tree.body if isinstance(s, (ast.Import, ast.ImportFrom))]
        # What the module defines beside its constants: a code node gets what it uses.
        self._globals: dict[str, ast.stmt] = {}
        self._constants: dict[str, ast.stmt] = {}
        self._loads: dict[str, list[int]] = {}
        for name in _loaded([tree]):
            self._loads.setdefault(name.id, []).append(name.lineno)

    def note(
        self,
        kind: Literal["code", "attention", "info"],
        line: int,
        message: str,
        node: str | None = None,
    ) -> None:
        self._notes.append(Note(kind, line, message, node))

    # The script as a whole -------------------------------------------------------------------

    def convert(self) -> Conversion:
        tests = [f for name, f in self._functions.items() if name.startswith("test_")]
        entry = [] if tests else self._entry()
        self._module_level(entry)
        if tests:
            self._fixture_settings()
        self._body(entry)
        for index, test in enumerate(tests):
            self._test(test, first=index == 0)
        if (after := self._functions.get(EXIT)) is not None:
            self._draft.switch()
            self._body(after.body)
            self._draft.switch()
        document = self._draft.document()
        for issue in validation.check(document, code=self._draft.code):
            self._notes.append(Note("attention", 0, issue.message, issue.node))
        return Conversion(document, dict(self._draft.code), tuple(self._notes))

    def _entry(self) -> list[ast.stmt]:
        """The statements that drive the browser: the body of `with sync_playwright() as p`,
        or what follows `p = sync_playwright().start()`."""
        bodies = [self._tree.body]
        bodies += [s.body for s in self._tree.body if isinstance(s, ast.If) and _is_main_guard(s)]
        bodies += [function.body for function in self._functions.values()]
        for body in bodies:
            for index, statement in enumerate(body):
                if isinstance(statement, ast.With):
                    for item in statement.items:
                        if _starts_library(item.context_expr):
                            if isinstance(item.optional_vars, ast.Name):
                                self._symbols[item.optional_vars.id] = _Symbol("playwright")
                            return statement.body
                elif (
                    isinstance(statement, ast.Assign)
                    and _starts_library(statement.value)
                    and isinstance(statement.targets[0], ast.Name)
                ):
                    self._symbols[statement.targets[0].id] = _Symbol("playwright")
                    return body[index + 1 :]
        raise ConversionError(
            "The file does not look like a script of the browser library: it has no "
            "'with sync_playwright() as ...' block and no test function (def test_...). "
            "Choose a script that the code generator of the library wrote, or one made "
            "like those."
        )

    def _module_level(self, entry: list[ast.stmt]) -> None:
        """The constants of the module become variables with a default; the rest of what the
        module defines is given to the code nodes that use it. What the module does besides
        is not in the test case, and the notes say so."""
        for statement in self._tree.body:
            if any(statement is driving for driving in entry) or self._starts(statement):
                continue
            if isinstance(statement, (ast.FunctionDef, ast.ClassDef)):
                self._globals[statement.name] = statement
            elif isinstance(statement, ast.Assign):
                self._module_value(statement, statement.targets, statement.value)
            elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
                self._module_value(statement, [statement.target], statement.value)
            else:
                where = "is outside the steps that drive the browser"
                if _is_foreign(statement):
                    where = "was not converted"
                self.note(
                    "attention",
                    statement.lineno,
                    f"Line {statement.lineno} of the script {where}: the test case does not do it.",
                )

    def _module_value(self, statement: ast.stmt, targets: list[ast.expr], value: ast.expr) -> None:
        """`NAME = value` at the top of the module: a variable with a default when the value
        is written in the script, else a definition for the code nodes that use it."""
        names = _stored(targets)
        target = targets[0]
        single = target.id if len(targets) == 1 and isinstance(target, ast.Name) else None
        written = self._constant(value)
        kind = _literal_type(written)
        if single is not None and kind != "any":
            self._draft.variables.append({"name": single, "type": kind, "default": written})
            self._symbols[single] = _Symbol("variable")
            self._constants[single] = statement
        elif (
            single is not None
            and "os" in {name.id for name in _loaded([value])}
            and self._converts(statement)
        ):
            # `SITE = os.getenv("SITE", ...)`: a parameter, given to a variable before the steps.
            pass
        else:
            self._globals.update(dict.fromkeys(names, statement))
        if _is_foreign(statement):
            self.note(
                "attention",
                statement.lineno,
                f"Line {statement.lineno} of the script was not converted, so the code that "
                f"uses {', '.join(names)} does not have it. Write it in Python in the nodes "
                "that need it.",
            )

    def _fixture_settings(self) -> None:
        """The fixture `browser_context_args` of a pytest file gives the browser context of
        every test its options: they are settings of the browser of the test case."""
        fixture = self._functions.get("browser_context_args")
        if fixture is None:
            return
        match fixture.body:
            case [ast.Return(value=ast.Dict(keys=keys, values=values)) as returned]:
                pass
            case _:
                self._not_converted(fixture, "The fixture 'browser_context_args'")
                return
        own = {argument.arg for argument in fixture.args.args}
        options: list[ast.keyword] = []
        for key, value in zip(keys, values, strict=True):
            if key is None and isinstance(value, ast.Name) and value.id in own:
                # `**browser_context_args`: the options that the plug-in has by itself.
                continue
            name = None if key is None else ast.unparse(key)
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                name = key.value
            options.append(ast.keyword(arg=name, value=value))
        call = ast.Call(func=ast.Name(id=USE, ctx=ast.Load()), args=[], keywords=options)
        self._context_settings(ast.copy_location(call, returned))

    def _starts(self, statement: ast.stmt) -> bool:
        """True for a statement of the module that only brings what the script needs or
        starts its steps: an import, a text, `with sync_playwright()`, `main()`,
        `asyncio.run(main())`, `if __name__ == "__main__":`."""
        match statement:
            case ast.Import() | ast.ImportFrom() | ast.Pass() | ast.Expr(value=ast.Constant()):
                return True
            case ast.With(items=items):
                return any(_starts_library(item.context_expr) for item in items)
            case ast.Assign(value=value):
                return _starts_library(value)
            case ast.Expr(
                value=ast.Call(func=ast.Name(id=name))
                | ast.Call(
                    func=ast.Attribute(value=ast.Name(id="asyncio"), attr="run"),
                    args=[ast.Call(func=ast.Name(id=name))],
                )
            ):
                return name in self._functions
        return _is_main_guard(statement)

    @staticmethod
    def _constant(expression: ast.expr) -> object:
        """The value of an expression that is a value written in the script; None for any
        other expression."""
        try:
            return ast.literal_eval(expression)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return None

    def _test(self, test: ast.FunctionDef, *, first: bool) -> None:
        """One test of a pytest file: a group of the main graph, with a group inside it for
        each named step. Each test of the plug-in of the library gets a new browser context,
        so the browser is closed between two."""
        if not first and self._draft.ends:
            self._draft.step("web.close_browser")
        self._open, self._current, self._opened_one = [], None, False
        for argument in test.args.args:
            if argument.arg == "page":
                self._symbols["page"] = _Symbol("page")
                self._open, self._current, self._opened_one = ["page"], "page", True
            elif argument.arg in _FIXTURES:
                self._symbols[argument.arg] = _Symbol(_FIXTURES[argument.arg])
            else:
                self.note(
                    "attention",
                    test.lineno,
                    f"The test '{test.name}' uses the fixture '{argument.arg}', which a test "
                    "case does not have: the steps that need it are kept as code and will "
                    "not find it.",
                )
        if test.decorator_list:
            self.note(
                "attention",
                test.lineno,
                f"The test '{test.name}' has a decorator (a parameter table, a skip, a mark): "
                "the test case runs it once, as it is written.",
            )
        before, groups = len(self._draft.nodes), len(self._draft.groups)
        self._body(test.body)
        self._group(self._titles.get(test.name, test.name), before, groups, measured=False)

    def _group(self, name: str, before: int, groups: int, *, measured: bool) -> None:
        """A group of what the main graph got since it had `before` nodes and `groups`
        groups. The groups made since then, the named steps, lie in it."""
        if len(self._draft.nodes) == before or self._draft.in_exit:
            return
        inside = self._draft.groups[groups:]
        held = {node_id for group in inside for node_id in group["nodes"]}
        made = [node["id"] for node in self._draft.nodes[before:] if node["id"] not in held]
        group: Json = {"id": f"g{len(self._draft.groups) + 1}", "name": name[:200], "nodes": made}
        if measured:
            group["measure"] = {"enabled": True}
        for step in inside:
            # A step of a step has its parent already.
            step.setdefault("parent", group["id"])
        self._draft.groups.append(group)

    # Statements ------------------------------------------------------------------------------

    def _body(self, statements: Sequence[ast.stmt]) -> None:
        """Convert statements one after the other. Those that have no nodes are kept
        together, in one code node for each run of them."""
        kept: list[ast.stmt] = []
        for statement in statements:
            if not self._draft.ends:
                self.note(
                    "info",
                    statement.lineno,
                    "The script never reaches this line and what follows it in the same "
                    "block: it is left out.",
                )
                break
            if not kept:
                if not self._converts(statement):
                    kept.append(statement)
                continue
            # The code before the statement comes first, and it is taken back when the
            # statement stays code too. Each statement is converted once: converting it twice
            # doubles the work at every level of nested blocks.
            state = self._state()
            self._code_node(kept)
            if self._converts(statement):
                kept = []
            else:
                self._restore(state)
                kept.append(statement)
        if kept:
            self._code_node(kept)

    def _converts(self, statement: ast.stmt) -> bool:
        """Convert a statement into nodes; False, with nothing changed, when it stays code."""
        state = self._state()
        try:
            self._statement(statement)
        except _Unmapped:
            self._restore(state)
            return False
        valid = not validation.check(self._draft.document(), code=self._draft.code)
        if not valid:
            self._restore(state)
        return valid

    def _state(self) -> tuple[object, ...]:
        return (
            self._draft.snapshot(),
            dict(self._symbols),
            list(self._open),
            self._current,
            self._opened_one,
            self._timeout,
            list(self._notes),
            list(self._inlined),
        )

    def _restore(self, state: tuple[object, ...]) -> None:
        (
            self._draft,
            self._symbols,
            self._open,
            self._current,
            self._opened_one,
            self._timeout,
            self._notes,
            self._inlined,
        ) = state  # type: ignore[assignment]

    def _statement(self, statement: ast.stmt) -> None:
        match statement:
            case ast.Pass() | ast.Expr(value=ast.Constant()) | ast.Import() | ast.ImportFrom():
                pass
            case ast.Expr(value=ast.Call(func=ast.Name(id=name)) as call) if name == USE:
                self._context_settings(call)
            case ast.Expr(value=ast.Call() as call):
                self._call(call, None)
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                self._assign(name, value)
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
                self._assign(name, value)
            case ast.AugAssign(target=ast.Name(id=name), op=operator, value=value):
                read = ast.Name(id=name, ctx=ast.Load())
                self._assign(name, ast.BinOp(left=read, op=operator, right=value))
            case ast.If(test=test, body=body, orelse=orelse):
                self._if(test, body, orelse)
            case ast.For(target=ast.Name(id=name), iter=items, body=body, orelse=[]):
                self._for(name, items, body)
            case ast.While(test=test, body=body, orelse=[]):
                self._while(test, body)
            case ast.Break() if self._loops:
                self._draft.step("flow.break_loop")
                self._draft.ends = []
            case ast.Return(value=None) if not self._loops:
                self._draft.ends = []
            case ast.With(items=[item], body=body):
                self._with(item, body)
            case _:
                raise _Unmapped

    def _assign(self, name: str, value: ast.expr) -> None:
        match value:
            case ast.Call():
                self._call(value, name)
                return
            case ast.Attribute(value=ast.Name(id=info), attr="value"):
                if self._kind(info) == "popup":
                    # The pop-up is open, and the page that opened it is still the current one.
                    self._symbols[name] = _Symbol("page")
                    self._open.append(name)
                    return
                if self._kind(info) == "download":
                    # The node that downloads keeps the file: the object of the library is not
                    # in the test case, and code that uses it says so.
                    self._symbols[name] = _Symbol("object")
                    return
            case ast.Name(id=other) if self._kind(other) == "locator":
                self._symbols[name] = self._symbols[other]
                return
            case ast.Attribute(attr="first" | "last" | "content_frame"):
                page, steps = self._locator(value)
                self._symbols[name] = _Symbol("locator", page, tuple(steps), value)
                return
        self._set(name, self._value(value))

    def _set(self, name: str, value: Value) -> None:
        """Give a variable of the test case a value; the first time makes the variable."""
        if not _IDENTIFIER.fullmatch(name) or self._kind(name) not in (None, "variable"):
            raise _Unmapped
        if self._draft.variable_type(name) is None:
            if value.type == "secret":
                raise _Unmapped
            self._draft.variables.append({"name": name, "type": value.type})
            self._symbols[name] = _Symbol("variable")
        node = self._draft.step("data.set_variable", {"variable": name})
        self._draft.feed(node, "value", value)

    def _if(self, test: ast.expr, body: list[ast.stmt], orelse: list[ast.stmt]) -> None:
        # What the condition reads from the page is read before the branch.
        condition = self._condition(test)
        node = self._draft.step("flow.if")
        self._draft.feed(node, "condition", condition)
        self._draft.ends = [(node["id"], "true")]
        self._body(body)
        after = self._draft.ends
        self._draft.ends = [(node["id"], "false")]
        self._body(orelse)
        self._draft.ends = after + self._draft.ends

    def _for(self, name: str, items: ast.expr, body: list[ast.stmt]) -> None:
        self._loopable(body)
        match items:
            case ast.Call(func=ast.Name(id="range"), args=args, keywords=[]) if 1 <= len(args) <= 3:
                node = self._draft.step("flow.for_range")
                pins = ("end",) if len(args) == 1 else ("start", "end", "step")
                for pin, argument in zip(pins, args, strict=False):
                    self._draft.feed(node, pin, self._value(argument, pure=True))
                item = Value("integer", pin=(node["id"], "index"))
            case _:
                listed = self._value(items)
                if not listed.type.startswith("list<"):
                    raise _Unmapped
                node = self._draft.step("flow.for_each")
                self._draft.feed(node, "items", listed)
                kind = listed.type.removeprefix("list<").removesuffix(">")
                item = Value(kind, pin=(node["id"], "item"))
        self._loop(node, lambda: self._set(name, item), body)

    def _while(self, test: ast.expr, body: list[ast.stmt]) -> None:
        self._loopable(body)
        node = self._draft.step("flow.while")
        # The condition is read again before every turn: only pure nodes can give it.
        self._draft.feed(node, "condition", self._condition(test, pure=True))
        self._loop(node, None, body)

    @staticmethod
    def _loopable(body: list[ast.stmt]) -> None:
        # No node skips to the next turn of a loop, and none ends the test from inside one.
        if _has(body, (ast.Continue, ast.Return)):
            raise _Unmapped

    def _loop(self, node: Json, first: Callable[[], None] | None, body: list[ast.stmt]) -> None:
        self._draft.ends = [(node["id"], "body")]
        self._loops += 1
        try:
            if first is not None:
                first()
            self._body(body)
        finally:
            self._loops -= 1
        # The end of the body is the next turn of the loop.
        self._draft.ends = [(node["id"], "completed")]

    def _with(self, item: ast.withitem, body: list[ast.stmt]) -> None:
        match item.context_expr:
            case ast.Call(func=ast.Name(id=name), args=[ast.Constant(value=str() as title)]) if (
                name == STEP
            ):
                # A named step of the script: a group with a measure of its own.
                before, groups = len(self._draft.nodes), len(self._draft.groups)
                self._body(body)
                self._group(title or "step", before, groups, measured=True)
                return
            case ast.Call(func=ast.Attribute(value=ast.Name(id=owner), attr=waited), args=[]):
                pass
            case _:
                raise _Unmapped
        info = item.optional_vars.id if isinstance(item.optional_vars, ast.Name) else None
        if waited in ("expect_popup", "expect_page") and self._kind(owner) in ("page", "context"):
            if info is not None:
                self._symbols[info] = _Symbol("popup")
            self._body(body)
        elif waited == "expect_navigation" and self._kind(owner) == "page":
            self._body(body)
        elif waited == "expect_download" and self._kind(owner) == "page":
            self._download(body)
            if info is not None:
                self._symbols[info] = _Symbol("download")
        else:
            raise _Unmapped

    def _download(self, body: list[ast.stmt]) -> None:
        """`with page.expect_download(): <one click>` is the node that clicks and waits for
        the file."""
        match body:
            case [
                ast.Expr(value=ast.Call(func=ast.Attribute(value=target, attr="click"), args=[]))
            ]:
                page, steps = self._locator(target)
            case _:
                raise _Unmapped
        self._use_page(page)
        node = self._draft.step("web.download")
        self._draft.feed(node, "locator", literal(_joined(steps), "locator"))

    # Calls -----------------------------------------------------------------------------------

    def _call(self, call: ast.Call, target: str | None) -> None:
        """A call that is a statement, or the value of `target = ...`."""
        function = call.func
        if isinstance(function, ast.Name):
            self._named_call(function.id, call, target)
            return
        if not isinstance(function, ast.Attribute):
            raise _Unmapped
        owner, method = function.value, function.attr
        if (
            isinstance(owner, ast.Call)
            and isinstance(owner.func, ast.Name)
            and owner.func.id == "expect"
        ):
            self._needs_no_result(target)
            self._assertion(owner, method, call)
            return
        if isinstance(owner, ast.Attribute) and isinstance(owner.value, ast.Name):
            if self._inner_object(owner.value.id, owner.attr, method, call, target):
                return
        if isinstance(owner, ast.Name) and self._owner_call(owner.id, method, call, target):
            return
        if method in mapping.LOCATOR_CALLS and not self._is_page(owner):
            page, steps = self._locator(owner)
            self._action(mapping.LOCATOR_CALLS[method], call, target, page, _joined(steps))
            return
        if target is None:
            raise _Unmapped
        try:
            page, steps = self._locator(call)
        except _Unmapped:
            # Not an element: a value, as a parameter of the machine is.
            self._set(target, self._value(call, pure=True))
        else:
            self._symbols[target] = _Symbol("locator", page, tuple(steps), call)

    def _named_call(self, name: str, call: ast.Call, target: str | None) -> None:
        if name == "print" and target is None and len(call.args) == 1 and not call.keywords:
            message = self._text(self._value(call.args[0]))
            self._draft.feed(self._draft.step("util.log"), "message", message)
        elif name in self._functions and target is None and name not in self._inlined:
            self._inline(self._functions[name], call)
        else:
            if target is None:
                raise _Unmapped
            self._set(target, self._value(call))

    def _inline(self, function: ast.FunctionDef, call: ast.Call) -> None:
        """A function of the script that gets the browser or the page: its statements run
        where it is called, as the code generator of the library writes `run(playwright)`."""
        parameters = [argument.arg for argument in function.args.args]
        if call.keywords or len(call.args) != len(parameters) or _has(function.body, (ast.Return,)):
            raise _Unmapped
        for parameter, argument in zip(parameters, call.args, strict=True):
            if not isinstance(argument, ast.Name) or self._kind(argument.id) not in (
                "playwright",
                "browser",
                "context",
                "page",
            ):
                raise _Unmapped
            self._symbols[parameter] = self._symbols[argument.id]
            if self._kind(argument.id) == "page" and parameter != argument.id:
                # Two names of one page: the code keeps the function as it is.
                raise _Unmapped
        self._inlined.append(function.name)
        self._body(function.body)
        self._inlined.pop()

    def _inner_object(
        self, owner: str, part: str, method: str, call: ast.Call, target: str | None
    ) -> bool:
        """`playwright.chromium.launch()`, `page.keyboard.press()`, `page.mouse.click()`."""
        kind = self._kind(owner)
        if kind == "playwright" and part in _ENGINES and method == "launch":
            self._draft.settings["browser"]["engine"] = part
            for keyword in call.keywords:
                if keyword.arg not in _LAUNCH_IGNORED:
                    self._not_converted(call, f"The option '{keyword.arg}' of the browser")
            self._bind(target, "browser")
            return True
        if kind != "page":
            return False
        if part == "keyboard" and method in mapping.KEYBOARD_CALLS:
            self._action(mapping.KEYBOARD_CALLS[method], call, target, owner, None)
            return True
        if part == "mouse" and method in ("click", "move", "down", "up", "wheel"):
            self._needs_no_result(target)
            self._mouse(owner, method, call)
            return True
        return False

    def _mouse(self, page: str, method: str, call: ast.Call) -> None:
        numbers: list[float] = []
        for argument in call.args:
            number = self._constant(argument)
            if isinstance(number, bool) or not isinstance(number, (int, float)):
                raise _Unmapped
            numbers.append(number)
        if call.keywords:
            raise _Unmapped
        self._use_page(page)
        if method == "wheel" and len(numbers) == 2:
            node = self._draft.step("web.scroll")
            for pin, number in zip(("delta_x", "delta_y"), numbers, strict=True):
                self._draft.feed(node, pin, literal(round(number), "integer"))
            return
        node = self._draft.step("web.mouse")
        self._draft.feed(node, "action", literal(method, "string"))
        if method in ("click", "move") and len(numbers) == 2:
            self._draft.feed(node, "position", literal({"x": numbers[0], "y": numbers[1]}, "point"))
        elif numbers:
            raise _Unmapped

    def _owner_call(self, owner: str, method: str, call: ast.Call, target: str | None) -> bool:
        """A call on a name of the script: the browser, the context, a page."""
        kind = self._kind(owner)
        if kind == "browser" and method == "new_context":
            self._context_settings(call)
            self._bind(target, "context")
        elif kind == "browser" and method == "new_page":
            self._context_settings(call)
            self._new_page(target)
        elif kind == "context" and method == "new_page":
            self._no_arguments(call)
            self._new_page(target)
        elif kind in ("browser", "context", "playwright") and method in ("close", "stop"):
            self._no_arguments(call)
        elif kind in ("context", "page") and method in (
            "set_default_timeout",
            "set_default_navigation_timeout",
        ):
            self._timeout = self._milliseconds(call.args[0] if len(call.args) == 1 else None)
        elif kind == "page" and method == "once":
            self._dialog(owner, call)
        elif kind == "page" and method == "set_viewport_size":
            self._viewport(owner, call)
        elif kind == "page" and method == "bring_to_front":
            self._no_arguments(call)
            self._use_page(owner)
        elif kind == "page" and method == "close":
            self._no_arguments(call)
            self._use_page(owner)
            self._draft.step("web.close_page")
            self._open.remove(owner)
            self._current = self._open[-1] if self._open else None
        elif kind == "page" and method in mapping.PAGE_CALLS:
            self._action(mapping.PAGE_CALLS[method], call, target, owner, None)
        elif kind == "page" and method in mapping.LOCATOR_CALLS and call.args:
            # The old form with the selector first: page.click("#save").
            selector = self._constant(call.args[0])
            if not isinstance(selector, str) or not selector:
                raise _Unmapped
            rest = replace_arguments(call, call.args[1:])
            self._action(mapping.LOCATOR_CALLS[method], rest, target, owner, _selector(selector))
        else:
            return False
        if target is not None and method in ("close", "stop", "once", "bring_to_front"):
            raise _Unmapped
        return True

    def _bind(self, target: str | None, kind: Literal["browser", "context"]) -> None:
        if target is not None:
            self._symbols[target] = _Symbol(kind)

    def _needs_no_result(self, target: str | None) -> None:
        if target is not None:
            raise _Unmapped

    @staticmethod
    def _no_arguments(call: ast.Call) -> None:
        if call.args or call.keywords:
            raise _Unmapped

    def _not_converted(self, where: ast.AST, what: str) -> None:
        self.note(
            "attention",
            getattr(where, "lineno", 0),
            f"{what} was not converted: set it in the settings of the test case, if the "
            "test needs it.",
        )

    def _context_settings(self, call: ast.Call) -> None:
        """The options of a browser context that a test case has as settings of its
        browser."""
        if call.args:
            raise _Unmapped
        browser = self._draft.settings["browser"]
        for keyword in call.keywords:
            value = self._constant(keyword.value)
            setting = _CONTEXT_SETTINGS.get(keyword.arg or "")
            if setting is None or value is None:
                name = keyword.arg or ast.unparse(keyword.value)
                self._not_converted(call, f"The option '{name}' of the browser context")
            else:
                browser[setting] = value

    def _new_page(self, target: str | None) -> None:
        if target is None:
            raise _Unmapped
        # A run opens its first page by itself.
        if self._opened_one:
            self._draft.step("web.new_page")
        self._opened_one = True
        self._symbols[target] = _Symbol("page")
        self._open.append(target)
        self._current = target

    def _use_page(self, page: str) -> None:
        """Make a page the current one before a step that works on it."""
        if page not in self._open:
            raise _Unmapped
        if page != self._current:
            node = self._draft.step("web.switch_page")
            self._draft.feed(node, "page_index", literal(self._open.index(page), "integer"))
            self._current = page

    def _dialog(self, page: str, call: ast.Call) -> None:
        """`page.once("dialog", lambda dialog: dialog.dismiss())` says what the next dialog
        gets."""
        match call.args:
            case [
                ast.Constant(value="dialog"),
                ast.Lambda(
                    body=ast.Call(
                        func=ast.Attribute(attr="accept" | "dismiss" as answer), args=args
                    )
                ),
            ] if not call.keywords and len(args) <= 1:
                pass
            case _:
                raise _Unmapped
        self._use_page(page)
        node = self._draft.step("web.dialog")
        self._draft.feed(node, "action", literal(answer, "string"))
        if args:
            self._draft.feed(node, "prompt_text", self._value(args[0], pure=True))

    def _viewport(self, page: str, call: ast.Call) -> None:
        size = self._constant(call.args[0]) if len(call.args) == 1 and not call.keywords else None
        if not isinstance(size, dict) or set(size) != {"width", "height"}:
            raise _Unmapped
        self._use_page(page)
        node = self._draft.step("web.set_viewport")
        for pin in ("width", "height"):
            self._draft.feed(node, pin, literal(size[pin], "integer"))

    def _assertion(self, expected: ast.Call, method: str, call: ast.Call) -> None:
        """`expect(element).to_...()` and `expect(page).to_...()`."""
        if len(expected.args) != 1 or expected.keywords:
            raise _Unmapped
        denied = method.startswith("not_to_")
        name = method.removeprefix("not_to_").removeprefix("to_")
        subject = expected.args[0]
        if self._is_page(subject):
            page, locator, table = self._page_name(subject), None, mapping.PAGE_ASSERTIONS
        else:
            page, steps = self._locator(subject)
            locator, table = _joined(steps), mapping.ELEMENT_ASSERTIONS
        if name not in table or name == method:
            raise _Unmapped
        node = self._action(table[name], call, None, page, locator)
        if not denied:
            return
        flag = mapping.DENIED.get(node["type"], "negate")
        now = node.get("inputs", {}).get(flag, {"value": flag != "negate"})
        if not isinstance(now.get("value"), bool):
            raise _Unmapped
        self._draft.feed(node, flag, literal(not now["value"], "boolean"))

    def _action(
        self, spec: Call, call: ast.Call, target: str | None, page: str, locator: Json | None
    ) -> Json:
        """The node of a call of the mapping table, after the nodes that its values need."""
        if target is not None and spec.output is None:
            raise _Unmapped
        inputs, timeout = self._arguments(spec, call)
        self._use_page(page)
        node = self._draft.step(spec.node)
        if locator is not None:
            self._draft.feed(node, "locator", literal(locator, "locator"))
        for pin, value in inputs.items():
            self._draft.feed(node, pin, value)
        if (
            spec.node in ("web.fill", "web.type")
            and locator is not None
            and _PASSWORD_FIELD.search(str(locator)) is not None
            and any(value.literal for value in inputs.values() if value.type == "string")
        ):
            self.note(
                "attention",
                call.lineno,
                f"Line {call.lineno} of the script types a text into a field that looks like a "
                "password field. The text is in the test case as it is written: put it into "
                "a secret parameter, so that no log, picture or report shows it.",
                node["id"],
            )
        timeout = timeout if timeout is not None else self._timeout
        if timeout is not None and spec.node.startswith("web."):
            node["timeout_ms"] = timeout
        if target is not None and spec.output is not None and spec.result is not None:
            self._set(target, Value(spec.result, pin=(node["id"], spec.output)))
        return node

    def _arguments(self, spec: Call, call: ast.Call) -> tuple[dict[str, Value], int | None]:
        """The inputs that the arguments of a call give to its node, and its time budget."""
        if len(call.args) > len(spec.positional):
            raise _Unmapped
        given = dict(zip(spec.positional, call.args, strict=False))
        for keyword in call.keywords:
            if keyword.arg is None or keyword.arg in given:
                raise _Unmapped
            given[keyword.arg] = keyword.value
        inputs = {pin: literal(value, _literal_type(value)) for pin, value in spec.fixed.items()}
        timeout: int | None = None
        for name, argument in given.items():
            if isinstance(argument, ast.Starred):
                raise _Unmapped
            pin = spec.inputs.get(name)
            if name == "timeout" and pin is None:
                timeout = self._milliseconds(argument)
            elif name in _IGNORED:
                continue
            elif pin is None:
                raise _Unmapped
            elif pin == "target":
                inputs[pin] = literal(self._nested(argument), "locator")
            elif (pattern := _pattern(argument)) is not None:
                inputs |= self._pattern_inputs(spec, pin, pattern)
            else:
                inputs[pin] = self._argument(spec, pin, argument)
        return inputs, timeout

    @staticmethod
    def _pattern_inputs(spec: Call, pin: str, pattern: Json) -> dict[str, Value]:
        """A regular expression is the expected text of the nodes that can match one."""
        if pin != "expected" or spec.node not in ("web.assert_text", "web.assert_page"):
            raise _Unmapped
        flags = pattern.get("flags", "")
        inputs = {
            "expected": literal(pattern["pattern"], "string"),
            "match": literal(mapping.PATTERN_MATCH, "string"),
        }
        if flags == "i" and spec.node == "web.assert_text":
            inputs["ignore_case"] = literal(True, "boolean")
        elif flags:
            raise _Unmapped
        return inputs

    def _argument(self, spec: Call, pin: str, argument: ast.expr) -> Value:
        value = self._value(argument)
        if pin in spec.lists and value.type == "string":
            if not value.literal or value.source is None:
                raise _Unmapped
            return literal([value.source["value"]], "list<string>")
        if pin == "delay_ms" and value.literal and value.source is not None:
            return literal(round(value.source["value"]), "integer")
        return value

    def _milliseconds(self, argument: ast.expr | None) -> int:
        number = None if argument is None else self._constant(argument)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or number < 0:
            raise _Unmapped
        return round(number)

    # Elements --------------------------------------------------------------------------------

    def _kind(self, name: str) -> str | None:
        symbol = self._symbols.get(name)
        return None if symbol is None else symbol.kind

    def _is_page(self, expression: ast.expr) -> bool:
        return isinstance(expression, ast.Name) and self._kind(expression.id) == "page"

    def _page_name(self, expression: ast.expr) -> str:
        if not isinstance(expression, ast.Name) or self._kind(expression.id) != "page":
            raise _Unmapped
        return expression.id

    def _locator(self, expression: ast.expr) -> tuple[str, list[Json]]:
        """The page and the steps of an expression that names an element, as locators of a
        test case; the first step is searched in the page, each other in the one before."""
        match expression:
            case ast.Name(id=name) if self._kind(name) == "locator":
                symbol = self._symbols[name]
                return symbol.page, copy.deepcopy(list(symbol.steps))
            case ast.Attribute(value=owner, attr="first" | "last" | "content_frame" as attr):
                page, steps = self._locator(owner)
                if attr == "content_frame":
                    _refine(steps, "frame", True)
                else:
                    _refine(steps, "nth", 0 if attr == "first" else -1)
                return page, steps
            case ast.Call(func=ast.Attribute(value=owner, attr=method)):
                if self._is_page(owner):
                    page, steps = self._page_name(owner), []
                else:
                    page, steps = self._locator(owner)
                self._locator_step(steps, method, expression)
                return page, steps
        raise _Unmapped

    def _locator_step(self, steps: list[Json], method: str, call: ast.Call) -> None:
        """Add what one call of the library says about an element."""
        options = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}
        if len(options) != len(call.keywords):
            raise _Unmapped
        first = call.args[0] if call.args else None
        if method in ("nth", "and_", "or_", "filter") and not steps:
            raise _Unmapped
        if method == "nth" and len(call.args) == 1 and not options:
            index = self._constant(call.args[0])
            if isinstance(index, bool) or not isinstance(index, int):
                raise _Unmapped
            _refine(steps, "nth", index)
        elif (
            method in ("and_", "or_") and first is not None and len(call.args) == 1 and not options
        ):
            _refine(steps, method.rstrip("_"), self._nested(first))
        elif method == "filter" and not call.args:
            self._filters(steps, options)
        elif len(call.args) != 1 or first is None:
            raise _Unmapped
        elif method == "get_by_role":
            role = self._constant(first)
            if not isinstance(role, str) or not role:
                raise _Unmapped
            step: Json = {"strategy": "role", "role": role}
            for name, option in options.items():
                if name == "name":
                    step["name"] = self._text_match(option)
                elif name == "exact" or name in _ROLE_OPTIONS:
                    step[name] = self._constant(option)
                else:
                    raise _Unmapped
            steps.append(step)
        elif method in _TEXT_STRATEGIES:
            step = {"strategy": _TEXT_STRATEGIES[method], "name": self._text_match(first)}
            if set(options) - {"exact"}:
                raise _Unmapped
            if "exact" in options:
                step["exact"] = self._constant(options["exact"])
            steps.append(step)
        elif method == "get_by_test_id" and not options:
            steps.append({"strategy": "test_id", "value": self._selector_text(first)})
        elif method == "frame_locator" and not options:
            steps.append({"strategy": "frame", "value": self._selector_text(first)})
        elif method == "locator":
            steps.append(_selector(self._selector_text(first)))
            self._filters(steps, options)
        else:
            raise _Unmapped

    def _filters(self, steps: list[Json], options: Mapping[str, ast.expr]) -> None:
        for name, option in options.items():
            if name not in _FILTERS:
                raise _Unmapped
            if name in ("has", "has_not"):
                _refine(steps, name, self._nested(option))
            elif name == "visible":
                _refine(steps, name, self._constant(option))
            else:
                _refine(steps, name, self._text_match(option))

    def _nested(self, expression: ast.expr) -> Json:
        return _joined(self._locator(expression)[1])

    def _selector_text(self, expression: ast.expr) -> str:
        text = self._constant(expression)
        if not isinstance(text, str) or not text:
            raise _Unmapped
        return text

    def _text_match(self, expression: ast.expr) -> str | Json:
        """A text of a locator: a text written in the script, or `re.compile(...)`."""
        pattern = _pattern(expression)
        if pattern is not None:
            return pattern
        return self._selector_text(expression)

    # Values ----------------------------------------------------------------------------------

    def _condition(self, test: ast.expr, *, pure: bool = False) -> Value:
        value = self._value(test, pure=pure)
        if value.type != "boolean":
            raise _Unmapped
        return value

    def _text(self, value: Value) -> Value:
        if value.type == "string":
            return value
        if value.type == "secret":
            raise _Unmapped
        return self._pure("convert.to_string", "text", "string", value=value)

    def _pure(self, node_type: str, output: str, kind: str, **inputs: Value) -> Value:
        node = self._draft.node(node_type)
        for pin, value in inputs.items():
            self._draft.feed(node, pin, value)
        return Value(kind, pin=(node["id"], output))

    def _value(self, expression: ast.expr, *, pure: bool = False) -> Value:
        """What an expression of the script gives, as a source of an input: a value written
        there, a variable, a parameter, a text template, or the output of nodes that work it
        out. With `pure`, only of nodes that do nothing in the page."""
        constant = self._constant(expression)
        if constant is not None and not isinstance(expression, (ast.Name, ast.Attribute)):
            return literal(constant, _literal_type(constant))
        template = self._template(expression)
        if template is not None:
            return self._templated(template)
        match expression:
            case ast.Name(id=name) if self._kind(name) == "variable":
                return Value(self._draft.variable_type(name) or "any", {"var": name})
            case ast.BinOp(left=left, op=operator, right=right):
                return self._arithmetic(
                    operator, self._value(left, pure=pure), self._value(right, pure=pure)
                )
            case ast.Compare(left=left, ops=[operator], comparators=[right]):
                node_type = _COMPARISONS.get(type(operator))
                if node_type is None:
                    raise _Unmapped
                a, b = _alike(self._value(left, pure=pure), self._value(right, pure=pure))
                return self._pure(node_type, "result", "boolean", a=a, b=b)
            case ast.BoolOp(op=operator, values=values):
                node_type = "logic.and" if isinstance(operator, ast.And) else "logic.or"
                result = self._condition(values[0], pure=pure)
                for other in values[1:]:
                    result = self._pure(
                        node_type,
                        "result",
                        "boolean",
                        a=result,
                        b=self._condition(other, pure=pure),
                    )
                return result
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return self._pure(
                    "logic.not", "result", "boolean", value=self._condition(operand, pure=pure)
                )
            case ast.Subscript(value=listed, slice=index):
                items = self._value(listed, pure=pure)
                at = self._value(index, pure=pure)
                if not items.type.startswith("list<") or at.type != "integer":
                    raise _Unmapped
                kind = items.type.removeprefix("list<").removesuffix(">")
                return self._pure("list.get", "item", kind, list=items, index=at)
            case ast.Call(func=ast.Name(id=name), args=[argument], keywords=[]):
                return self._builtin(name, self._value(argument, pure=pure))
            case ast.Call() | ast.Attribute() if not pure:
                return self._read(expression)
        raise _Unmapped

    def _builtin(self, name: str, value: Value) -> Value:
        if name == "len" and value.type == "string":
            return self._pure("string.length", "length", "integer", text=value)
        if name == "len" and value.type.startswith("list<"):
            return self._pure("list.length", "length", "integer", list=value)
        if name in _CONVERSIONS and value.type in (*_ANNOTATIONS, "any"):
            node_type, output, kind = _CONVERSIONS[name]
            return self._pure(node_type, output, kind, value=value)
        raise _Unmapped

    def _arithmetic(self, operator: ast.operator, left: Value, right: Value) -> Value:
        left, right = _alike(left, right)
        if left.type not in _NUMBERS:
            raise _Unmapped
        node_type = _ARITHMETIC.get(type(operator))
        if node_type is not None:
            return self._pure(node_type, "result", left.type, a=left, b=right)
        if isinstance(operator, ast.Div) and left.type == "float":
            return self._pure("math.div", "result", "float", a=left, b=right)
        if isinstance(operator, ast.Mod) and left.type == "integer":
            return self._pure("math.mod", "result", "integer", a=left, b=right)
        raise _Unmapped

    def _read(self, expression: ast.expr) -> Value:
        """A call that reads something from the page: its node runs before the statement
        that uses the value."""
        match expression:
            case ast.Attribute(value=ast.Name(id=page), attr="url") if self._kind(page) == "page":
                self._use_page(page)
                node = self._draft.step("web.get_page")
                return Value("string", pin=(node["id"], "url"))
            case ast.Call(func=ast.Attribute(value=owner, attr=method)):
                if self._is_page(owner) and method in mapping.PAGE_CALLS:
                    spec, page, locator = mapping.PAGE_CALLS[method], self._page_name(owner), None
                elif method in mapping.LOCATOR_CALLS:
                    spec = mapping.LOCATOR_CALLS[method]
                    page, steps = self._locator(owner)
                    locator = _joined(steps)
                else:
                    raise _Unmapped
                if spec.output is None or spec.result is None:
                    raise _Unmapped
                node = self._action(spec, expression, None, page, locator)
                return Value(spec.result, pin=(node["id"], spec.output))
        raise _Unmapped

    def _environment(self, expression: ast.expr) -> str | None:
        """The parameter of `os.environ["NAME"]`, `os.environ.get("NAME", ...)` and
        `os.getenv("NAME", ...)`: what the machine gave the script, the run gives the test
        case. None for any other expression."""
        match expression:
            case ast.Subscript(
                value=ast.Attribute(value=ast.Name(id="os"), attr="environ"),
                slice=ast.Constant(value=str() as variable),
            ):
                default: ast.expr | None = None
            case ast.Call(
                func=ast.Attribute(value=ast.Name(id="os"), attr="getenv")
                | ast.Attribute(
                    value=ast.Attribute(value=ast.Name(id="os"), attr="environ"), attr="get"
                ),
                args=[ast.Constant(value=str() as variable), *rest],
                keywords=[],
            ) if len(rest) <= 1:
                default = rest[0] if rest else None
            case _:
                return None
        name = variable.lower()
        fallback = None if default is None else self._constant(default)
        if not _IDENTIFIER.fullmatch(name) or (
            default is not None and not isinstance(fallback, str)
        ):
            raise _Unmapped
        if self._kind(name) is not None:
            raise _Unmapped
        if all(parameter["name"] != name for parameter in self._draft.parameters):
            secret = _SECRET_NAME.search(name) is not None
            parameter: Json = {"name": name, "type": "secret" if secret else "string"}
            if isinstance(fallback, str) and not secret:
                parameter["default"] = fallback
            self._draft.parameters.append(parameter)
        return name

    def _template(self, expression: ast.expr) -> str | None:
        """An expression that only joins texts written in the script with variables and
        parameters, as a text template (`${name}`); None for any other expression."""
        parameter = self._environment(expression)
        if parameter is not None:
            return f"${{{parameter}}}"
        match expression:
            case ast.Constant(value=str() as text):
                return None if "${" in text else text
            case ast.Name(id=name) if self._kind(name) == "variable":
                return f"${{{name}}}" if self._draft.variable_type(name) == "string" else None
            case ast.FormattedValue(value=ast.Name(id=name), conversion=-1, format_spec=None):
                kinds = ("string", "integer")
                known = self._kind(name) == "variable" and self._draft.variable_type(name) in kinds
                return f"${{{name}}}" if known else None
            case ast.FormattedValue(value=inner, conversion=-1, format_spec=None):
                return self._template(inner)
            case ast.JoinedStr(values=parts):
                texts = [self._template(part) for part in parts]
            case ast.BinOp(left=left, op=ast.Add(), right=right):
                texts = [self._template(left), self._template(right)]
            case _:
                return None
        return None if None in texts else "".join(text for text in texts if text is not None)

    def _templated(self, template: str) -> Value:
        names = [found[1] for found in TEMPLATE_NAME.finditer(template)]
        kinds = {p["name"]: p["type"] for p in self._draft.parameters}
        kind = "secret" if any(kinds.get(name) == "secret" for name in names) else "string"
        if not names:
            return literal(template, "string")
        if template == f"${{{names[0]}}}":
            source = {"param": names[0]} if names[0] in kinds else {"var": names[0]}
            return Value(kind, source)
        return Value(kind, {"expr": template})

    # Code that stays code --------------------------------------------------------------------

    def _code_node(self, statements: list[ast.stmt]) -> None:
        """Keep statements as the code of one node. The node reads the variables they use
        and gives back the ones they set; a page of the script is the page of the run."""
        runs = [list(run) for _, run in itertools.groupby(statements, key=_is_foreign)]
        if len(runs) > 1:
            # What could be written in Python stays code that runs.
            for run in runs:
                self._code_node(run)
            return
        first, last = statements[0].lineno, statements[-1].end_lineno or statements[-1].lineno
        loaded = list(dict.fromkeys(name.id for name in _loaded(statements)))
        needed = self._needed(loaded)
        foreign = any(_is_foreign(statement) for statement in (*statements, *needed))
        if foreign:
            needed = []
        setup, lost = ([], []) if foreign else self._bindings(loaded)
        if "print" in loaded:
            # What the script printed is a line of the run log, as it is for a Log node.
            setup.insert(0, _PRINT)
        inputs = [name for name in loaded if self._kind(name) == "variable"]
        outputs = [
            name
            for name in _stored(statements)
            if self._kind(name) == "variable"
            or (self._kind(name) is None and self._read_outside(name, first, last))
        ]
        outputs = [name for name in outputs if _IDENTIFIER.fullmatch(name)]
        for name in outputs:
            if self._draft.variable_type(name) is None:
                self._draft.variables.append({"name": name, "type": "any"})
                self._symbols[name] = _Symbol("variable")
        kinds = {name: self._draft.variable_type(name) or "any" for name in (*inputs, *outputs)}
        node = self._draft.step(
            "code.python",
            {
                "inputs": [{"id": name, "type": kinds[name]} for name in inputs],
                "outputs": [{"id": name, "type": kinds[name]} for name in outputs],
            },
        )
        for name in inputs:
            self._draft.feed(node, name, Value(kinds[name], {"var": name}))
        self._draft.code[f"code/{node['id']}.py"] = self._code_file(
            statements, needed, setup, inputs, outputs, kinds
        )
        for name in outputs:
            setter = self._draft.step("data.set_variable", {"variable": name})
            self._draft.feed(setter, "value", Value(kinds[name], pin=(node["id"], name)))
        if foreign:
            self._stub(node, first, last, outputs)
            return
        lines = f"Line {first}" if first == last else f"Lines {first} to {last}"
        verb = "has" if first == last else "have"
        kept = "kept as code."
        if self._source is not None:
            kept = "written again in Python as code. Check that the code does the same."
        self._notes.append(
            Note("code", first, f"{lines} of the script {verb} no node: {kept}", node["id"])
        )
        if _has(statements, (ast.Return,)):
            self._attention(first, node, "has a 'return': it ends this code, not the test")
        for name in lost:
            self._attention(
                first, node, f"uses '{name}', which the test case does not have at this point"
            )

    def _stub(self, node: Json, first: int, last: int, outputs: list[str]) -> None:
        """What a script in another language has no node for: its lines as a comment, in a
        node that says so and fails until somebody writes the code."""
        assert self._source is not None  # noqa: S101 - the caller checked it
        lines = f"Line {first}" if first == last else f"Lines {first} to {last}"
        verb = "was" if first == last else "were"
        path = f"code/{node['id']}.py"
        kept = textwrap.dedent("\n".join(self._source[first - 1 : last])).splitlines()
        one = first == last
        comment = [f"# {lines} of the script, as {'it was' if one else 'they were'}:", "#"]
        comment += [f"#     {line}".rstrip() for line in kept]
        message = (
            f"{lines} of the script {verb} not converted: write {'it' if one else 'them'} in "
            "Python in this node."
        )
        head, _, function = self._draft.code[path].rpartition("@node\n")
        signature = function.split("\n", 1)[0]
        body = [f"ctx.log({message!r})", "raise NotImplementedError"]
        self._draft.code[path] = (
            f"{head}{chr(10).join(comment)}\n@node\n{signature}\n"
            + textwrap.indent("\n".join(body), "    ")
            + "\n"
        )
        what = "the variable " if len(outputs) == 1 else "the variables "
        gives = f" The code must give {what}{', '.join(outputs)}." if outputs else ""
        self._notes.append(
            Note(
                "attention",
                first,
                f"{lines} of the script {verb} not converted: the node fails until its code "
                f"is written in Python. The lines are a comment in the node.{gives}",
                node["id"],
            )
        )

    def _attention(self, line: int, node: Json, what: str) -> None:
        message = f"The code kept from line {line} {what}. Look at it before the test case is used."
        self._notes.append(Note("attention", line, message, node["id"]))

    def _read_outside(self, name: str, first: int, last: int) -> bool:
        return any(not first <= line <= last for line in self._loads.get(name, []))

    def _needed(self, names: Iterable[str]) -> list[ast.stmt]:
        """What the module defines and the code uses, with what those definitions use, in
        the order of the script."""
        found: list[ast.stmt] = []
        # A name, and whether a definition uses it: the code itself gets a constant of the
        # module as an input, a function of the module reads it where the module had it.
        waiting = [(name, False) for name in names]
        while waiting:
            name, inside = waiting.pop()
            statement = self._globals.get(name)
            if statement is None and inside:
                statement = self._constants.get(name)
            if (
                statement is None
                or statement in found
                or self._kind(name) not in (None, "variable")
            ):
                continue
            found.append(statement)
            waiting += [(inner.id, True) for inner in _loaded([statement])]
        return sorted(found, key=lambda statement: statement.lineno)

    def _bindings(self, names: Iterable[str]) -> tuple[list[str], list[str]]:
        """The lines that give the code the objects of the script it uses: its pages, its
        context, its elements. And the names that cannot be given."""
        pages: list[str] = []
        others: dict[str, str] = {}
        lost: list[str] = []

        def bind(name: str) -> None:
            symbol = self._symbols.get(name)
            if symbol is None or symbol.kind == "variable" or name in (*pages, *others, *lost):
                return
            if symbol.kind == "page" and name in self._open:
                pages.append(name)
            elif symbol.kind == "locator" and symbol.made is not None:
                # What the element is found in comes first.
                for inner in _loaded([symbol.made]):
                    bind(inner.id)
                others[name] = f"{name} = {ast.unparse(symbol.made)}"
            elif symbol.kind in ("context", "browser"):
                owner = ".context.browser" if symbol.kind == "browser" else ".context"
                others[name] = f"{name} = web.raw_page(){owner}"
            else:
                lost.append(name)

        for name in names:
            bind(name)
        lines: list[str] = []
        if pages:
            self._use_page(pages[0])
            lines.append(f"{pages[0]} = web.raw_page()")
            lines += [
                f"{other} = {pages[0]}.context.pages[{self._open.index(other)}]"
                for other in pages[1:]
            ]
        return [*lines, *others.values()], lost

    def _code_file(
        self,
        statements: list[ast.stmt],
        needed: list[ast.stmt],
        setup: list[str],
        inputs: list[str],
        outputs: list[str],
        kinds: Mapping[str, str],
    ) -> str:
        parameters = ["ctx"]
        for name in inputs:
            annotation = _annotation(kinds[name], output=False)
            parameters.append(f"{name}: {annotation}" if annotation else name)
        returned = ", ".join(
            f'"{name}": {_annotation(kinds[name], output=True)}' for name in outputs
        )
        body = [*setup, *(ast.unparse(statement) for statement in statements)]
        if outputs:
            body.append("return {" + ", ".join(f'"{name}": {name}' for name in outputs) + "}")
        uses_web = any("web.raw_page()" in line for line in setup)
        imports = self._imports
        if self._source is not None:
            # The imports are not of the script: only what these lines use.
            used = {
                inner.id
                for statement in (*statements, *needed)
                for inner in ast.walk(statement)
                if isinstance(inner, ast.Name)
            }
            imports = [
                statement
                for statement in imports
                if any((alias.asname or alias.name) in used for alias in statement.names)
            ]
        head = [ast.unparse(statement) for statement in imports]
        if any(kinds[name] == "any" for name in outputs):
            head.append("from typing import Any")
        head.append("from alyvix import node, web" if uses_web else "from alyvix import node")
        parts = ["\n".join(head)]
        parts += [ast.unparse(statement) for statement in needed]
        signature = f"def {_NODE_FUNCTION}({', '.join(parameters)})"
        signature += f" -> {{{returned}}}:" if outputs else ":"
        parts.append("@node\n" + signature + "\n" + textwrap.indent("\n".join(body), "    "))
        return "\n\n\n".join(parts) + "\n"


def _is_foreign(statement: ast.stmt) -> bool:
    """True for what a script in another language said and Python cannot say: a name that
    begins with "<" stands for it."""
    return any(
        isinstance(inner, ast.Name) and inner.id.startswith("<") for inner in ast.walk(statement)
    )


def replace_arguments(call: ast.Call, arguments: list[ast.expr]) -> ast.Call:
    """The same call with other positional arguments."""
    return ast.copy_location(ast.Call(func=call.func, args=arguments, keywords=call.keywords), call)


def _selector(selector: str) -> Json:
    """A selector of the library as a locator; the library reads it as it is."""
    xpath = selector.startswith(("xpath=", "//", "(//", ".."))
    return {"strategy": "xpath" if xpath else "css", "value": selector}


def _refine(steps: list[Json], name: str, value: object) -> None:
    """Narrow the last step of a locator. The order of two filters of one kind, or of a
    filter after an index, is not kept by a locator of a test case; and what follows a frame
    is a step of its own."""
    if not steps or value is None:
        raise _Unmapped
    last = steps[-1]
    if last["strategy"] == "frame" or "frame" in last:
        raise _Unmapped
    if name in last or ("nth" in last and name != "frame"):
        raise _Unmapped
    last[name] = value


def _joined(steps: list[Json]) -> Json:
    """The steps of a locator as one locator, each step the child of the one before."""
    if not steps or steps[-1]["strategy"] == "frame" or "frame" in steps[-1]:
        raise _Unmapped
    joined = copy.deepcopy(steps)
    for parent, child in itertools.pairwise(joined):
        parent["locator"] = child
    return joined[0]


def _pattern(expression: ast.expr) -> Json | None:
    """`re.compile("...")`, with `re.IGNORECASE` or not, as the pattern of a text match;
    None for any other expression."""
    match expression:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id="re"), attr="compile"),
            args=[ast.Constant(value=str() as pattern), *flags],
            keywords=[],
        ) if len(flags) <= 1:
            pass
        case _:
            return None
    if not flags:
        return {"pattern": pattern}
    match flags[0]:
        case ast.Attribute(value=ast.Name(id="re"), attr="IGNORECASE" | "I"):
            return {"pattern": pattern, "flags": "i"}
    raise _Unmapped


def _alike(left: Value, right: Value) -> tuple[Value, Value]:
    """Two values that one node compares or reckons with must have one type; a whole number
    written in the script goes with a float."""
    if left.type == right.type and left.type != "any":
        return left, right
    if left.type == "float" and right.type == "integer" and right.literal:
        return left, replace(right, type="float")
    if right.type == "float" and left.type == "integer" and left.literal:
        return replace(left, type="float"), right
    raise _Unmapped
