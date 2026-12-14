# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A TypeScript or JavaScript script of the browser library as a test case.

The script is parsed (`alyvix._native.parse_script`), never run. What it says is written again
as the syntax tree of the Python script that does the same with the synchronous interface of
the library: `await` goes, `getByRole` becomes `get_by_role`, an options object becomes
keyword arguments, a test of the test runner becomes a test function, a `step` becomes a
named step. `alyvix.convert.python` then makes the nodes, with the same mapping table and the
same checks as for a Python script.

What the mapping table has no node for cannot be kept as code, because a code node runs
Python: its lines are kept as a comment in a node that fails until somebody writes them in
Python, and the conversion says so for each of them.

Three shapes of script are read: a file of the test runner of the library (`test(...)`,
`test.describe`, the hooks, `test.step`, `test.use`), a journey of Elastic Synthetics
(`journey`, `step`, `before`, `after`, `params`), and a plain script that starts a browser
itself.
"""

import ast
import functools
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Literal

from playwright import sync_api

from alyvix._native import parse_script
from alyvix.convert.python import (
    EXIT,
    STEP,
    TOO_DEEP,
    USE,
    Conversion,
    ConversionError,
    Script,
)

if TYPE_CHECKING:
    # Only the type stub of the native module has this name.
    from alyvix._native import SyntaxNode

_LIBRARIES: Final = frozenset(
    {"playwright", "playwright-core", "playwright/test", "@playwright/test", "@elastic/synthetics"}
)
_ENGINES: Final = ("chromium", "firefox", "webkit")
# What the test runners give a script, by the name the script imports it with.
_RUNNER: Final = (
    "test",
    "expect",
    "journey",
    "step",
    "before",
    "after",
    "beforeAll",
    "afterAll",
    "monitor",
)
_HUMPS: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# Methods of the JavaScript interface that are properties of the Python one.
_PROPERTIES: Final = frozenset(
    {
        "first",
        "last",
        "url",
        "context",
        "pages",
        "contexts",
        "frames",
        "main_frame",
        "content_frame",
        "viewport_size",
        "video",
        "status",
        "suggested_filename",
    }
)
# Methods whose object argument is one value, not a set of options.
_OBJECT_ARGUMENT: Final = frozenset(
    {
        "set_viewport_size",
        "set_geolocation",
        "set_extra_http_headers",
        "set_http_credentials",
        "evaluate",
        "evaluate_handle",
        "add_cookies",
        "fulfill",
    }
)
_WAITED: Final = {"popup": "expect_popup", "page": "expect_page", "download": "expect_download"}
_OPERATORS: Final[dict[str, type[ast.operator]]] = {
    "+": ast.Add,
    "-": ast.Sub,
    "*": ast.Mult,
    "/": ast.Div,
    "%": ast.Mod,
    "**": ast.Pow,
}
_COMPARISONS: Final[dict[str, type[ast.cmpop]]] = {
    "===": ast.Eq,
    "==": ast.Eq,
    "!==": ast.NotEq,
    "!=": ast.NotEq,
    "<": ast.Lt,
    "<=": ast.LtE,
    ">": ast.Gt,
    ">=": ast.GtE,
}
_CONVERSIONS: Final = {"String": "str", "Number": "float", "parseInt": "int", "parseFloat": "float"}
# Methods of a text or of a list that Python has under another name.
_IDIOMS: Final = {
    "startsWith": "startswith",
    "endsWith": "endswith",
    "trim": "strip",
    "toLowerCase": "lower",
    "toUpperCase": "upper",
    "push": "append",
}
# `expect(value).toBe(other)` of a test runner, on a value that is not of the page.
_CHECKS: Final[dict[str, type[ast.cmpop]]] = {
    "toBe": ast.Eq,
    "toEqual": ast.Eq,
    "toStrictEqual": ast.Eq,
    "toBeGreaterThan": ast.Gt,
    "toBeGreaterThanOrEqual": ast.GtE,
    "toBeLessThan": ast.Lt,
    "toBeLessThanOrEqual": ast.LtE,
}
# Methods that take a function of the script and call it in Python.
_CALLBACKS: Final = ("on", "once", "route")
# Methods that take a function to run in the page: the library takes its text.
_IN_PAGE: Final = ("evaluate", "evaluate_handle", "evaluate_all", "wait_for_function")
_TYPED: Final = (
    "type_annotation",
    "type_arguments",
    "type_parameters",
    "as_expression",
    "satisfies_expression",
    "non_null_expression",
)
_ESCAPES: Final = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_FUNCTIONS: Final = ("arrow_function", "function_expression", "function")
_WRAPPERS: Final = (
    "parenthesized_expression",
    "await_expression",
    "non_null_expression",
    "as_expression",
    "satisfies_expression",
)
# A statement that cannot be written in Python: the names it sets and the names it reads are
# kept, so that the node of its lines gets the right inputs and outputs.
_PLACEHOLDER: Final = "<script>"
_LIBRARY: Final = "playwright"
# What JavaScript and Node.js give every script, and Python does not have under that name.
_GLOBALS: Final = frozenset(
    {
        "Array",
        "Boolean",
        "Buffer",
        "Date",
        "Error",
        "JSON",
        "Map",
        "Math",
        "Object",
        "Promise",
        "RegExp",
        "Set",
        "Symbol",
        "document",
        "fetch",
        "globalThis",
        "localStorage",
        "navigator",
        "process",
        "require",
        "setInterval",
        "setTimeout",
        "window",
    }
)
# What a kept line needs from Python, by the name it uses.
_IMPORTS: Final = {
    "os": "import os",
    "re": "import re",
    "expect": "from playwright.sync_api import expect",
}


class _Foreign(Exception):
    """A piece of the script has no Python form."""


@dataclass(frozen=True, slots=True)
class _Syntax:
    """A node of the syntax tree."""

    kind: str
    name: str | None
    named: bool
    start: int
    end: int
    line: int
    children: tuple["_Syntax", ...]

    @property
    def parts(self) -> list["_Syntax"]:
        """The children that the grammar names, without the comments."""
        return [child for child in self.children if child.named and child.kind != "comment"]

    def get(self, name: str) -> "_Syntax | None":
        return next((child for child in self.children if child.name == name), None)

    def need(self, name: str) -> "_Syntax":
        found = self.get(name)
        if found is None:
            raise _Foreign
        return found

    def walk(self) -> Iterator["_Syntax"]:
        yield self
        for child in self.children:
            yield from child.walk()


def _syntax(raw: "SyntaxNode") -> _Syntax:
    kind, name, named, start, end, line, children = raw
    return _Syntax(kind, name, named, start, end, line, tuple(_syntax(child) for child in children))


@functools.cache
def _library_names() -> frozenset[str]:
    """Every method and property of the Python interface of the library. A call of the script
    that is none of them is not a call of the library, and has no Python form."""
    return frozenset(
        name
        for owner in vars(sync_api).values()
        if isinstance(owner, type) and owner.__module__.startswith("playwright.sync_api")
        for name in dir(owner)
        if not name.startswith("_")
    )


def snake(name: str) -> str:
    """The name of the Python interface for a name of the JavaScript one: `getByRole` is
    `get_by_role`, `toHaveURL` is `to_have_url`."""
    return _HUMPS.sub("_", name).lower()


@dataclass
class _Hook:
    fixtures: list[str]
    body: list[_Syntax]


@dataclass
class _Scope:
    """A file, or a `describe` of it, with its hooks."""

    title: str = ""
    parent: "_Scope | None" = None
    before_all: list[_Hook] = field(default_factory=list)
    before_each: list[_Hook] = field(default_factory=list)
    after_each: list[_Hook] = field(default_factory=list)

    def chain(self) -> list["_Scope"]:
        """The scopes from the file down to this one."""
        return [*([] if self.parent is None else self.parent.chain()), self]


@dataclass
class _Test:
    title: str
    line: int
    scope: _Scope
    hook: _Hook


class _Reader:
    """Writes a script again as a Python syntax tree."""

    def __init__(self, source: str) -> None:
        self._bytes = source.encode("utf-8")
        # The names of the script for the library, for its browsers and for what a test
        # runner gives. A script without imports (an inline journey) has the usual ones.
        self._library: set[str] = set()
        self._engines: dict[str, str] = {}
        self._runner: dict[str, str] = {name: name for name in _RUNNER}
        self._params: set[str] = {"params"}
        self._tests: list[_Test] = []
        self._after_all: list[_Hook] = []
        self._use: list[ast.stmt] = []
        self._imported = False
        # Names that other modules give the script: Python does not have them.
        self._outside: set[str] = set()
        # Names of the script for an object it writes: `user.name` reads a member of it.
        self._records: set[str] = set()
        # The functions of the script, which a call of the script may name.
        self._declared: set[str] = set()
        self.notes: list[tuple[Literal["attention", "info"], int, str]] = []
        self.titles: dict[str, str] = {}

    # Places and texts ------------------------------------------------------------------------

    def _text(self, node: _Syntax) -> str:
        return self._bytes[node.start : node.end].decode("utf-8")

    def _at[T: ast.AST](self, made: T, node: _Syntax) -> T:
        """Give a Python node the lines of the piece of the script it stands for."""
        last = node.line + self._bytes.count(b"\n", node.start, node.end)
        for inner in ast.walk(made):
            if not hasattr(inner, "lineno") and "lineno" in inner._attributes:
                inner.lineno, inner.end_lineno = node.line, last  # type: ignore[attr-defined]
                inner.col_offset = inner.end_col_offset = 0  # type: ignore[attr-defined]
        return made

    # The script as a whole -------------------------------------------------------------------

    def module(self, root: _Syntax) -> ast.Module:
        declared = {
            self._text(statement.need("name")): statement
            for statement in root.parts
            if statement.kind == "function_declaration" and statement.get("name") is not None
        }
        self._declared = set(declared)
        loose: list[_Syntax] = []
        entry: list[_Syntax] | None = None
        started: str | None = None
        scope = _Scope()
        for statement in root.parts:
            if self._brings(statement) or statement.kind == "function_declaration":
                continue
            call = self._bare_call(statement)
            if call is not None and self._runner_call(call, scope, loose):
                continue
            body, name = (None, None) if call is None else self._started(call, declared)
            if body is not None and entry is None:
                entry, started = body, name
                continue
            loose.append(statement)
        helpers = [
            self._function(statement) for name, statement in declared.items() if name != started
        ]
        steps = [node for node in loose if self._step(node) is not None]
        if steps and not self._tests:
            # The steps of an inline journey: the file is the journey.
            self._tests.append(_Test("journey", steps[0].line, scope, _Hook(["page"], loose)))
            loose = []
        if not (self._imported or self._tests):
            raise ConversionError(
                "The file does not look like a script of the browser library: it does not "
                "import 'playwright', '@playwright/test' or '@elastic/synthetics', and it has no "
                "test and no step. Choose a script that the code generator of the library "
                "wrote, or one made like those."
            )
        body_: list[ast.stmt] = [*self._block(loose), *helpers]
        if self._tests:
            body_ += self._test_functions()
        else:
            driving = self._block(entry if entry is not None else [])
            start = ast.Call(
                func=ast.Name(id="sync_playwright", ctx=ast.Load()), args=[], keywords=[]
            )
            item = ast.withitem(
                context_expr=start, optional_vars=ast.Name(id=_LIBRARY, ctx=ast.Store())
            )
            if entry is None:
                # The script waits at its top level: all of it drives the browser.
                driving, body_ = body_, []
            body_.append(self._at(ast.With(items=[item], body=driving or [ast.Pass()]), root))
        used = {inner.id for one in body_ for inner in ast.walk(one) if isinstance(inner, ast.Name)}
        needed = [line for name, line in _IMPORTS.items() if name in used]
        return ast.Module(body=[*ast.parse("\n".join(needed)).body, *body_], type_ignores=[])

    def _brings(self, statement: _Syntax) -> bool:
        """True for an import or a `require`, which has no step: the names it gives for the
        library are noted."""
        if statement.kind == "import_statement":
            source = statement.get("source")
            module = "" if source is None else self._string(source)
            if module in _LIBRARIES:
                self._imported = True
                for node in statement.walk():
                    if node.kind == "import_specifier":
                        name = node.need("name")
                        self._bind(self._text(name), self._text(node.get("alias") or name))
                    elif node.kind == "namespace_import":
                        self._library.update(self._text(part) for part in node.parts)
                    elif node.kind == "import_clause":
                        self._library.update(
                            self._text(part) for part in node.parts if part.kind == "identifier"
                        )
            else:
                self._outside.update(
                    self._text(node) for node in statement.walk() if node.kind == "identifier"
                )
            return True
        if statement.kind not in ("lexical_declaration", "variable_declaration"):
            return False
        declarators = [part for part in statement.parts if part.kind == "variable_declarator"]
        if len(declarators) != 1:
            return False
        target, value = declarators[0].get("name"), declarators[0].get("value")
        if target is None or value is None or value.kind != "call_expression":
            return False
        function, arguments = value.get("function"), value.get("arguments")
        if function is None or arguments is None or self._text(function) != "require":
            return False
        required = arguments.parts
        module = self._string(required[0]) if required and required[0].kind == "string" else ""
        if module in _LIBRARIES:
            self._imported = True
            if target.kind == "identifier":
                self._library.add(self._text(target))
            for node in target.walk():
                if node.kind == "shorthand_property_identifier_pattern":
                    self._bind(self._text(node), self._text(node))
                elif node.kind == "pair_pattern":
                    self._bind(self._text(node.need("key")), self._text(node.need("value")))
        else:
            self._outside.update(
                self._text(node)
                for node in target.walk()
                if node.kind in ("identifier", "shorthand_property_identifier_pattern")
            )
        return True

    def _bind(self, imported: str, local: str) -> None:
        if imported in _ENGINES:
            self._engines[local] = imported
        elif imported in _RUNNER:
            self._runner[local] = imported

    def _bare_call(self, statement: _Syntax) -> _Syntax | None:
        """The call that a statement is, without `await` and without what follows a promise
        (`.catch(...)`)."""
        if statement.kind != "expression_statement" or not statement.parts:
            return None
        node = self._unwrapped(statement.parts[0])
        while node.kind == "call_expression":
            function = node.get("function")
            if function is None or function.kind != "member_expression":
                break
            waited, how = function.get("object"), function.get("property")
            if waited is None or how is None or waited.kind != "call_expression":
                break
            if self._text(how) not in ("catch", "then", "finally"):
                break
            node = waited
        return node if node.kind == "call_expression" else None

    def _unwrapped(self, node: _Syntax) -> _Syntax:
        while node.kind in _WRAPPERS and node.parts:
            node = node.parts[0]
        return node

    def _started(
        self, call: _Syntax, declared: dict[str, _Syntax]
    ) -> tuple[list[_Syntax] | None, str | None]:
        """The statements of the function that a script calls to do its work: `(async () =>
        {...})()`, or `main()` for a function of the script. None for another call."""
        function, arguments = call.get("function"), call.get("arguments")
        if function is None or arguments is None or arguments.parts:
            return None, None
        inner = self._unwrapped(function)
        if inner.kind in _FUNCTIONS:
            return self._callback_body(inner), None
        name = self._text(inner)
        if inner.kind == "identifier" and name in declared:
            body = declared[name].get("body")
            return ([] if body is None else body.parts), name
        return None, None

    def _callback_body(self, function: _Syntax) -> list[_Syntax]:
        body = function.need("body")
        return body.parts if body.kind == "statement_block" else [body]

    def _fixtures(self, function: _Syntax) -> list[str]:
        """The names a callback of a test runner takes out of its first argument:
        `async ({ page, context }) => ...`."""
        names: list[str] = []
        parameters = function.get("parameters")
        for node in [] if parameters is None else parameters.walk():
            if node.kind == "shorthand_property_identifier_pattern":
                names.append(self._text(node))
            elif node.kind == "pair_pattern":
                self.notes.append(
                    (
                        "attention",
                        node.line,
                        f"'{self._text(node)}' gives another name to what the test runner "
                        "provides: the steps that use it are not converted.",
                    )
                )
        return names

    def _dotted(self, function: _Syntax) -> list[str]:
        """`test.describe.serial` as its names, the first one as the test runner names it;
        empty for another expression."""
        names: list[str] = []
        node = function
        while node.kind == "member_expression":
            names.insert(0, self._text(node.need("property")))
            node = node.need("object")
        if node.kind != "identifier":
            return []
        return [self._runner.get(self._text(node), ""), *names]

    def _runner_call(self, call: _Syntax, scope: _Scope, loose: list[_Syntax]) -> bool:
        """Take a call of a test runner at the top of a file or of a `describe`: a test, a
        group of tests, a hook, options. False for another call."""
        path = self._dotted(call.need("function"))
        arguments = call.need("arguments").parts
        callback = arguments[-1] if arguments and arguments[-1].kind in _FUNCTIONS else None
        match path:
            case ["test" | "journey"] | ["test" | "journey", "only"] if callback is not None:
                title = self._title(arguments[0]) or f"test {len(self._tests) + 1}"
                hook = _Hook(self._fixtures(callback), self._journey_body(callback))
                self._tests.append(_Test(title, call.line, scope, hook))
            case ["test", "skip" | "fixme"] | ["test", "describe", "skip" | "fixme"] if (
                callback is not None
            ):
                title = self._title(arguments[0]) or "without a name"
                self.notes.append(
                    ("info", call.line, f"The script skips the test '{title}': it is left out.")
                )
            case ["test", "describe", *_] if callback is not None:
                title = self._title(arguments[0]) or ""
                inner = _Scope(title, scope)
                for statement in self._callback_body(callback):
                    nested = self._bare_call(statement)
                    if self._brings(statement):
                        continue
                    if nested is None or not self._runner_call(nested, inner, loose):
                        loose.append(statement)
            case ["test", "beforeEach"] if callback is not None:
                scope.before_each.append(self._hook(callback))
            case ["test", "afterEach"] if callback is not None:
                scope.after_each.append(self._hook(callback))
            case ["test", "beforeAll"] | ["before"] | ["beforeAll"] if callback is not None:
                scope.before_all.append(self._hook(callback))
            case ["test", "afterAll"] | ["after"] | ["afterAll"] if callback is not None:
                self._after_all.append(self._hook(callback))
            case ["test", "use"] if len(arguments) == 1 and arguments[0].kind == "object":
                try:
                    _, options = self._arguments("", arguments)
                except _Foreign:
                    return False
                use = ast.Call(func=ast.Name(id=USE, ctx=ast.Load()), args=[], keywords=options)
                self._use.append(self._at(ast.Expr(value=use), call))
            case ["monitor", "use"]:
                self._monitor(call)
            case _:
                return False
        return True

    def _monitor(self, call: _Syntax) -> None:
        self.notes.append(
            (
                "info",
                call.line,
                "The settings of the monitor (its schedule, its locations) are not part of a "
                "test case: the server that runs the test case has them.",
            )
        )

    def _journey_body(self, callback: _Syntax) -> list[_Syntax]:
        """The statements of a test or of a journey. A journey has its hooks and the settings
        of its monitor inside: what `before` does comes first, what `after` does is for the
        Exit graph."""
        first: list[_Syntax] = []
        body: list[_Syntax] = []
        for statement in self._callback_body(callback):
            call = self._bare_call(statement)
            path = [] if call is None else self._dotted(call.need("function"))
            given = [] if call is None else call.need("arguments").parts
            hook = given[-1] if given and given[-1].kind in _FUNCTIONS else None
            if call is not None and path == ["monitor", "use"]:
                self._monitor(call)
            elif path == ["before"] and hook is not None:
                first += self._callback_body(hook)
            elif path == ["after"] and hook is not None:
                self._after_all.append(self._hook(hook))
            else:
                body.append(statement)
        return [*first, *body]

    def _hook(self, callback: _Syntax) -> _Hook:
        return _Hook(self._fixtures(callback), self._callback_body(callback))

    def _title(self, node: _Syntax) -> str | None:
        """A name written in the script: a text, or the `name` of the options of a journey."""
        if node.kind == "object":
            for pair in node.parts:
                key = pair.get("key")
                if pair.kind == "pair" and key is not None and self._text(key) == "name":
                    return self._title(pair.need("value"))
            return None
        try:
            made = self._expression(node)
        except _Foreign:
            return None
        return (
            made.value if isinstance(made, ast.Constant) and isinstance(made.value, str) else None
        )

    def _test_functions(self) -> list[ast.stmt]:
        """Each test as a test function, with what its hooks do before and after it; what
        runs after all the tests is the function of the Exit graph."""
        functions: list[ast.stmt] = []
        prepared: list[int] = []
        closing = list(self._after_all)
        for index, test in enumerate(self._tests):
            chain = test.scope.chain()
            hooks: list[_Hook] = []
            for scope in chain:
                if id(scope) not in prepared:
                    prepared.append(id(scope))
                    hooks += scope.before_all
            hooks += [hook for scope in chain for hook in scope.before_each]
            hooks.append(test.hook)
            after = [hook for scope in reversed(chain) for hook in scope.after_each]
            if len(self._tests) == 1:
                # After its only test, what a hook does runs whatever happened: the Exit graph.
                closing = [*after, *closing]
            else:
                hooks += after
                if after:
                    self.notes.append(
                        (
                            "info",
                            test.line,
                            f"What the script does after each test is at the end of '{test.title}'"
                            ": it does not run when the test fails. Put what must always run in "
                            "the Exit graph.",
                        )
                    )
            names = dict.fromkeys(name for hook in hooks for name in hook.fixtures)
            self._params.update(name for name in names if name == "params")
            body = [*(self._use if index == 0 else []), *self._blocks(hooks)]
            name = f"test_{index + 1}"
            titles = [scope.title for scope in chain if scope.title]
            self.titles[name] = " > ".join([*titles, test.title])
            functions.append(self._def(name, [n for n in names if n != "params"], body, test.line))
        if closing:
            functions.append(self._def(EXIT, [], self._blocks(closing), closing[0].body[0].line))
        return functions

    def _blocks(self, hooks: Sequence[_Hook]) -> list[ast.stmt]:
        return [statement for hook in hooks for statement in self._block(hook.body)]

    def _def(self, name: str, parameters: list[str], body: list[ast.stmt], line: int) -> ast.stmt:
        arguments = ast.arguments(
            posonlyargs=[],
            args=[ast.arg(arg=parameter) for parameter in parameters],
            kwonlyargs=[],
            kw_defaults=[],
            defaults=[],
        )
        made = ast.FunctionDef(
            name=name, args=arguments, body=body or [ast.Pass()], decorator_list=[], type_params=[]
        )
        made.lineno = made.end_lineno = line
        made.col_offset = made.end_col_offset = 0
        return made

    def _function(self, declaration: _Syntax) -> ast.stmt:
        """A function of the script, which a call of it can be replaced with."""
        parameters = declaration.get("parameters")
        names = [
            self._text(node)
            for node in ([] if parameters is None else parameters.parts)
            for node in [node.get("pattern") or node]
            if node.kind == "identifier"
        ]
        body = declaration.get("body")
        statements = self._block([] if body is None else body.parts)
        return self._def(self._text(declaration.need("name")), names, statements, declaration.line)

    # Statements ------------------------------------------------------------------------------

    def _block(self, nodes: Sequence[_Syntax]) -> list[ast.stmt]:
        made: list[ast.stmt] = []
        index = 0
        while index < len(nodes):
            waited = self._waited(nodes, index)
            if waited is None:
                made += self._statement(nodes[index])
                index += 1
            else:
                statements, index = waited
                made += statements
        return made

    def _statement(self, node: _Syntax) -> list[ast.stmt]:
        if self._brings(node):
            return []
        try:
            made = self._translated(node)
        except _Foreign:
            made = [self._placeholder(node)]
        return [self._at(statement, node) for statement in made]

    def _placeholder(self, node: _Syntax) -> ast.stmt:
        """A statement without a Python form, as the names it sets and the names it reads."""
        stored: dict[str, None] = {}
        if node.kind in ("lexical_declaration", "variable_declaration"):
            for declarator in node.parts:
                target = declarator.get("name")
                for inner in [] if target is None else target.walk():
                    if inner.kind in ("identifier", "shorthand_property_identifier_pattern"):
                        stored[self._text(inner)] = None
        read = dict.fromkeys(
            self._text(inner)
            for inner in node.walk()
            if inner.kind in ("identifier", "shorthand_property_identifier")
        )
        call = ast.Call(
            func=ast.Name(id=_PLACEHOLDER, ctx=ast.Load()),
            args=[ast.Name(id=name, ctx=ast.Load()) for name in read if name not in stored],
            keywords=[],
        )
        if not stored:
            return ast.Expr(value=call)
        # A tuple of names is never taken for the value of one variable.
        names: list[ast.expr] = [ast.Name(id=name, ctx=ast.Store()) for name in stored]
        return ast.Assign(targets=[ast.Tuple(elts=names, ctx=ast.Store())], value=call)

    def _translated(self, node: _Syntax) -> list[ast.stmt]:
        match node.kind:
            case "empty_statement":
                return []
            case "expression_statement" if node.parts:
                return self._expression_statement(self._unwrapped(node.parts[0]))
            case "lexical_declaration" | "variable_declaration":
                made: list[ast.stmt] = []
                for declarator in node.parts:
                    target, value = declarator.need("name"), declarator.get("value")
                    if target.kind != "identifier":
                        raise _Foreign
                    if value is not None:
                        store = ast.Name(id=self._text(target), ctx=ast.Store())
                        made.append(ast.Assign(targets=[store], value=self._expression(value)))
                        if self._unwrapped(value).kind == "object":
                            self._records.add(self._text(target))
                return made
            case "if_statement":
                otherwise = node.get("alternative")
                return [
                    ast.If(
                        test=self._expression(node.need("condition")),
                        body=self._body(node.need("consequence")),
                        orelse=[] if otherwise is None else self._body(otherwise.parts[0]),
                    )
                ]
            case "for_in_statement":
                return [self._for_of(node)]
            case "for_statement":
                return [self._for_count(node)]
            case "while_statement":
                test = self._expression(node.need("condition"))
                return [ast.While(test=test, body=self._body(node.need("body")), orelse=[])]
            case "break_statement" if not node.parts:
                return [ast.Break()]
            case "continue_statement" if not node.parts:
                return [ast.Continue()]
            case "return_statement" if not node.parts:
                return [ast.Return(value=None)]
            case "statement_block":
                return self._block(node.parts)
            case "try_statement":
                return [self._try(node)]
        raise _Foreign

    def _try(self, node: _Syntax) -> ast.stmt:
        caught, final = node.get("handler"), node.get("finalizer")
        handlers: list[ast.ExceptHandler] = []
        if caught is not None:
            error = caught.get("parameter")
            if error is not None and error.kind != "identifier":
                raise _Foreign
            handlers.append(
                ast.ExceptHandler(
                    type=ast.Name(id="Exception", ctx=ast.Load()),
                    name=None if error is None else self._text(error),
                    body=self._body(caught.need("body")),
                )
            )
        return ast.Try(
            body=self._body(node.need("body")),
            handlers=handlers,
            orelse=[],
            finalbody=[] if final is None else self._body(final.need("body")),
        )

    def _body(self, node: _Syntax) -> list[ast.stmt]:
        made = self._block(node.parts) if node.kind == "statement_block" else self._statement(node)
        return made or [self._at(ast.Pass(), node)]

    def _expression_statement(self, node: _Syntax) -> list[ast.stmt]:
        match node.kind:
            case "string":
                return []
            case "assignment_expression":
                target = node.need("left")
                if target.kind != "identifier":
                    raise _Foreign
                store = ast.Name(id=self._text(target), ctx=ast.Store())
                return [ast.Assign(targets=[store], value=self._expression(node.need("right")))]
            case "augmented_assignment_expression":
                target = node.need("left")
                operator = _OPERATORS.get(self._text(node.need("operator")).removesuffix("="))
                if target.kind != "identifier" or operator is None:
                    raise _Foreign
                store = ast.Name(id=self._text(target), ctx=ast.Store())
                value = self._expression(node.need("right"))
                return [ast.AugAssign(target=store, op=operator(), value=value)]
            case "update_expression":
                target = node.need("argument")
                sign = {"++": ast.Add, "--": ast.Sub}.get(self._text(node.need("operator")))
                if target.kind != "identifier" or sign is None:
                    raise _Foreign
                store = ast.Name(id=self._text(target), ctx=ast.Store())
                return [ast.AugAssign(target=store, op=sign(), value=ast.Constant(value=1))]
            case "call_expression":
                step = self._step(node)
                if step is not None:
                    title, callback = step
                    name = ast.Name(id=STEP, ctx=ast.Load())
                    item = ast.withitem(
                        context_expr=ast.Call(
                            func=name, args=[ast.Constant(value=title)], keywords=[]
                        )
                    )
                    body = self._block(self._callback_body(callback))
                    return [ast.With(items=[item], body=body or [ast.Pass()])]
                check = self._check(node)
                if check is not None:
                    return [ast.Assert(test=check, msg=None)]
        return [ast.Expr(value=self._expression(node))]

    def _check(self, node: _Syntax) -> ast.expr | None:
        """What `expect(value).toBe(other)` checks, for a value that is not of the page: the
        test runner compares two values, as `assert` does. None for another call."""
        function, given = node.get("function"), node.get("arguments")
        if function is None or given is None or function.kind != "member_expression":
            return None
        how, owner = self._text(function.need("property")), function.need("object")
        negated = owner.kind == "member_expression" and self._text(owner.need("property")) == "not"
        if negated:
            owner = owner.need("object")
        called, values = owner.get("function"), owner.get("arguments")
        if owner.kind != "call_expression" or called is None or values is None:
            return None
        if self._runner.get(self._text(called)) != "expect" or len(values.parts) != 1:
            return None
        others = given.parts
        test: ast.expr
        if how in _CHECKS and len(others) == 1:
            test = ast.Compare(
                left=self._expression(values.parts[0]),
                ops=[_CHECKS[how]()],
                comparators=[self._expression(others[0])],
            )
        elif how == "toContain" and len(others) == 1:
            test = ast.Compare(
                left=self._expression(others[0]),
                ops=[ast.In()],
                comparators=[self._expression(values.parts[0])],
            )
        elif how == "toBeTruthy" and not others:
            test = self._expression(values.parts[0])
        elif how == "toBeFalsy" and not others:
            test = ast.UnaryOp(op=ast.Not(), operand=self._expression(values.parts[0]))
        else:
            return None
        return ast.UnaryOp(op=ast.Not(), operand=test) if negated else test

    def _step(self, node: _Syntax) -> tuple[str, _Syntax] | None:
        """The name and the function of `step('name', async () => {...})` and of
        `test.step(...)`; None for anything else."""
        if node.kind == "expression_statement" and node.parts:
            node = self._unwrapped(node.parts[0])
        function, arguments = node.get("function"), node.get("arguments")
        if node.kind != "call_expression" or function is None or arguments is None:
            return None
        if self._dotted(function) not in (["step"], ["test", "step"]):
            return None
        given = arguments.parts
        if len(given) != 2 or given[1].kind not in _FUNCTIONS:
            return None
        title = self._title(given[0])
        return None if title is None else (title, given[1])

    def _for_of(self, node: _Syntax) -> ast.stmt:
        target = node.need("left")
        if self._text(node.need("operator")) != "of" or target.kind != "identifier":
            raise _Foreign
        if any(child.kind == "await" for child in node.children):
            raise _Foreign
        return ast.For(
            target=ast.Name(id=self._text(target), ctx=ast.Store()),
            iter=self._expression(node.need("right")),
            body=self._body(node.need("body")),
            orelse=[],
        )

    def _for_count(self, node: _Syntax) -> ast.stmt:
        """`for (let i = a; i < b; i++)` is a loop over the numbers from a to b."""
        start = node.need("initializer")
        declarators = [part for part in start.parts if part.kind == "variable_declarator"]
        if start.kind != "lexical_declaration" or len(declarators) != 1:
            raise _Foreign
        name = self._text(declarators[0].need("name"))
        condition = self._unwrapped(node.need("condition"))
        if condition.kind == "expression_statement" and condition.parts:
            condition = self._unwrapped(condition.parts[0])
        step = self._unwrapped(node.need("increment"))
        counted = (
            condition.kind == "binary_expression"
            and self._text(condition.need("left")) == name
            and self._text(condition.need("operator")) in ("<", "<=")
            and self._text(step).replace(" ", "") in (f"{name}++", f"++{name}", f"{name}+=1")
        )
        if not counted:
            raise _Foreign
        end = self._expression(condition.need("right"))
        if self._text(condition.need("operator")) == "<=":
            end = ast.BinOp(left=end, op=ast.Add(), right=ast.Constant(value=1))
        first = self._expression(declarators[0].need("value"))
        numbers = ast.Call(
            func=ast.Name(id="range", ctx=ast.Load()), args=[first, end], keywords=[]
        )
        return ast.For(
            target=ast.Name(id=name, ctx=ast.Store()),
            iter=numbers,
            body=self._body(node.need("body")),
            orelse=[],
        )

    def _waited(self, nodes: Sequence[_Syntax], index: int) -> tuple[list[ast.stmt], int] | None:
        """A script waits for a new page or a download with a promise that it makes before
        the click and waits for after it:

            const popupPromise = page.waitForEvent('popup');
            await page.getByText('Open').click();
            const popup = await popupPromise;

        That is `with page.expect_popup() as popup_promise:` around the click, then
        `popup = popup_promise.value`. Gives those statements and the place after them."""
        first = nodes[index]
        if first.kind != "lexical_declaration" or len(first.parts) != 1:
            return None
        promise, made = first.parts[0].get("name"), first.parts[0].get("value")
        if promise is None or made is None or promise.kind != "identifier":
            return None
        if made.kind != "call_expression":
            return None
        function, arguments = made.get("function"), made.get("arguments")
        if function is None or arguments is None or function.kind != "member_expression":
            return None
        given = arguments.parts
        if self._text(function.need("property")) != "waitForEvent" or len(given) != 1:
            return None
        waited = _WAITED.get(self._string(given[0]) if given[0].kind == "string" else "")
        if waited is None:
            return None
        name = self._text(promise)
        for end in range(index + 1, len(nodes)):
            last = nodes[end]
            if last.kind != "lexical_declaration" or len(last.parts) != 1:
                continue
            target, value = last.parts[0].get("name"), last.parts[0].get("value")
            if target is None or value is None or target.kind != "identifier":
                continue
            if value.kind == "await_expression" and self._text(self._unwrapped(value)) == name:
                break
        else:
            return None
        try:
            owner = self._expression(function.need("object"))
        except _Foreign:
            return None
        opened = ast.Call(
            func=ast.Attribute(value=owner, attr=waited, ctx=ast.Load()), args=[], keywords=[]
        )
        item = ast.withitem(context_expr=opened, optional_vars=ast.Name(id=name, ctx=ast.Store()))
        body = self._block(nodes[index + 1 : end]) or [ast.Pass()]
        result = ast.Attribute(
            value=ast.Name(id=name, ctx=ast.Load()), attr="value", ctx=ast.Load()
        )
        store = ast.Name(id=self._text(target), ctx=ast.Store())
        return [
            self._at(ast.With(items=[item], body=body), first),
            self._at(ast.Assign(targets=[store], value=result), last),
        ], end + 1

    # Expressions -----------------------------------------------------------------------------

    def _expression(self, node: _Syntax) -> ast.expr:
        return self._at(self._expressed(node), node)

    def _expressed(self, node: _Syntax) -> ast.expr:
        match node.kind:
            case kind if kind in _WRAPPERS and node.parts:
                return self._expression(node.parts[0])
            case "identifier" | "shorthand_property_identifier":
                name = self._text(node)
                if name in self._engines:
                    library = ast.Name(id=_LIBRARY, ctx=ast.Load())
                    return ast.Attribute(value=library, attr=self._engines[name], ctx=ast.Load())
                if name == "undefined":
                    return ast.Constant(value=None)
                if name in _GLOBALS or name in self._outside:
                    raise _Foreign
                return ast.Name(id=_LIBRARY if name in self._library else name, ctx=ast.Load())
            case "true" | "false":
                return ast.Constant(value=node.kind == "true")
            case "null" | "undefined":
                return ast.Constant(value=None)
            case "number":
                return ast.Constant(value=self._number(node))
            case "string":
                return ast.Constant(value=self._string(node))
            case "template_string":
                return self._template(node)
            case "regex":
                flags = node.get("flags")
                pattern = ast.Constant(value=self._text(node.need("pattern")))
                return self._pattern(pattern, "" if flags is None else self._text(flags))
            case "array":
                if any(part.kind == "spread_element" for part in node.parts):
                    raise _Foreign
                items = [self._expression(part) for part in node.parts]
                return ast.List(elts=items, ctx=ast.Load())
            case "object":
                keys, values = self._members(node)
                constants: list[ast.expr | None] = [
                    None if key is None else ast.Constant(value=key) for key in keys
                ]
                return ast.Dict(keys=constants, values=values)
            case "unary_expression":
                operand = self._expression(node.need("argument"))
                sign = {"!": ast.Not, "-": ast.USub, "+": ast.UAdd}.get(
                    self._text(node.need("operator"))
                )
                if sign is None:
                    raise _Foreign
                return ast.UnaryOp(op=sign(), operand=operand)
            case "binary_expression":
                return self._binary(node)
            case "ternary_expression":
                return ast.IfExp(
                    test=self._expression(node.need("condition")),
                    body=self._expression(node.need("consequence")),
                    orelse=self._expression(node.need("alternative")),
                )
            case "member_expression":
                return self._member(node)
            case "subscript_expression":
                variable = self._environment(node.need("object"), node.need("index"))
                if variable is not None:
                    return variable
                return ast.Subscript(
                    value=self._expression(node.need("object")),
                    slice=self._expression(node.need("index")),
                    ctx=ast.Load(),
                )
            case "call_expression":
                return self._call(node)
            case "new_expression":
                given = node.get("arguments")
                arguments = [] if given is None else given.parts
                if self._text(node.need("constructor")) != "RegExp" or not 1 <= len(arguments) <= 2:
                    raise _Foreign
                flags_ = self._string(arguments[1]) if len(arguments) == 2 else ""
                return self._pattern(self._expression(arguments[0]), flags_)
            case kind if kind in _FUNCTIONS:
                return self._lambda(node)
        raise _Foreign

    def _number(self, node: _Syntax) -> int | float:
        text = self._text(node).replace("_", "")
        try:
            return int(text, 0)
        except ValueError:
            pass
        try:
            return float(text)
        except ValueError:
            raise _Foreign from None

    def _string(self, node: _Syntax) -> str:
        """The text of a string of the script, with what its escapes stand for."""
        parts: list[str] = []
        for child in node.children:
            text = self._text(child)
            if child.kind == "string_fragment":
                parts.append(text)
            elif child.kind == "escape_sequence":
                parts.append(self._escape(text))
            elif child.named:
                raise _Foreign
        return "".join(parts)

    @staticmethod
    def _escape(text: str) -> str:
        code = text[1:]
        if code[:1] in ("u", "x") and len(code) > 1:
            try:
                return chr(int(code[1:].strip("{}"), 16))
            except (ValueError, OverflowError):
                raise _Foreign from None
        # A line that goes on after a backslash is no character.
        return "" if code in ("\n", "\r\n") else _ESCAPES.get(code, code)

    def _template(self, node: _Syntax) -> ast.expr:
        values: list[ast.expr] = []
        for child in node.children:
            text = self._text(child)
            if child.kind == "string_fragment":
                values.append(ast.Constant(value=text))
            elif child.kind == "escape_sequence":
                values.append(ast.Constant(value=self._escape(text)))
            elif child.kind == "template_substitution":
                inner = self._expression(child.parts[0])
                values.append(ast.FormattedValue(value=inner, conversion=-1))
        if all(isinstance(value, ast.Constant) for value in values):
            return ast.Constant(value="".join(str(ast.literal_eval(value)) for value in values))
        return ast.JoinedStr(values=values)

    def _pattern(self, pattern: ast.expr, flags: str) -> ast.expr:
        """A regular expression of the script as `re.compile(...)`."""
        if flags not in ("", "i"):
            raise _Foreign
        module = ast.Name(id="re", ctx=ast.Load())
        arguments = [pattern]
        if flags:
            arguments.append(ast.Attribute(value=module, attr="IGNORECASE", ctx=ast.Load()))
        function = ast.Attribute(value=module, attr="compile", ctx=ast.Load())
        return ast.Call(func=function, args=arguments, keywords=[])

    def _members(self, node: _Syntax) -> tuple[list[str | None], list[ast.expr]]:
        """The names and the values of an object written in the script. `...other` has no
        name: Python writes it `**other`."""
        keys: list[str | None] = []
        values: list[ast.expr] = []
        for member in node.parts:
            if member.kind == "shorthand_property_identifier":
                keys.append(self._text(member))
                values.append(self._expression(member))
                continue
            if member.kind == "spread_element" and len(member.parts) == 1:
                keys.append(None)
                values.append(self._expression(member.parts[0]))
                continue
            key = member.get("key")
            if member.kind != "pair" or key is None:
                raise _Foreign
            if key.kind == "property_identifier":
                keys.append(self._text(key))
            elif key.kind == "string":
                keys.append(self._string(key))
            else:
                raise _Foreign
            values.append(self._expression(member.need("value")))
        return keys, values

    def _binary(self, node: _Syntax) -> ast.expr:
        operator = self._text(node.need("operator"))
        left, right = node.need("left"), node.need("right")
        if operator in ("||", "??"):
            variable = self._unwrapped(left)
            given = None
            if variable.kind == "member_expression":
                given = self._environment(variable.need("object"), variable.need("property"))
            elif variable.kind == "subscript_expression":
                given = self._environment(variable.need("object"), variable.need("index"))
            if isinstance(given, ast.Subscript):
                # What the machine gives, or the value written in the script.
                read = ast.Attribute(value=given.value, attr="get", ctx=ast.Load())
                return ast.Call(func=read, args=[given.slice, self._expression(right)], keywords=[])
        if operator in ("&&", "||"):
            joined = ast.And() if operator == "&&" else ast.Or()
            return ast.BoolOp(op=joined, values=[self._expression(left), self._expression(right)])
        if operator in _COMPARISONS:
            return ast.Compare(
                left=self._expression(left),
                ops=[_COMPARISONS[operator]()],
                comparators=[self._expression(right)],
            )
        if operator in _OPERATORS:
            return ast.BinOp(
                left=self._expression(left),
                op=_OPERATORS[operator](),
                right=self._expression(right),
            )
        raise _Foreign

    def _environment(self, owner: _Syntax, name: _Syntax) -> ast.expr | None:
        """`process.env.NAME` and `params.name` are what the machine or the monitor gives the
        script: `os.environ["NAME"]`, which becomes a parameter of the test case."""
        if self._text(owner).replace(" ", "") != "process.env" and not (
            owner.kind == "identifier" and self._text(owner) in self._params
        ):
            return None
        if name.kind == "property_identifier":
            variable = self._text(name)
        elif name.kind == "string":
            variable = self._string(name)
        else:
            raise _Foreign
        environment = ast.Attribute(
            value=ast.Name(id="os", ctx=ast.Load()), attr="environ", ctx=ast.Load()
        )
        return ast.Subscript(value=environment, slice=ast.Constant(value=variable), ctx=ast.Load())

    def _member(self, node: _Syntax) -> ast.expr:
        owner, name = node.need("object"), node.need("property")
        if name.kind != "property_identifier" or any(
            child.kind == "optional_chain" for child in node.children
        ):
            raise _Foreign
        variable = self._environment(owner, name)
        if variable is not None:
            return variable
        if self._text(name) == "length":
            return ast.Call(
                func=ast.Name(id="len", ctx=ast.Load()), args=[self._expression(owner)], keywords=[]
            )
        if owner.kind == "identifier" and self._text(owner) in self._records:
            key = ast.Constant(value=self._text(name))
            return ast.Subscript(value=self._expression(owner), slice=key, ctx=ast.Load())
        return ast.Attribute(
            value=self._expression(owner), attr=self._known(self._text(name)), ctx=ast.Load()
        )

    @staticmethod
    def _known(written: str) -> str:
        """The Python name of a method or of a property of the library."""
        name = snake(written)
        if name.removeprefix("not_") not in _library_names():
            raise _Foreign
        return name

    def _call(self, node: _Syntax) -> ast.expr:
        function, given = node.need("function"), node.need("arguments")
        if given.kind != "arguments":
            raise _Foreign
        if function.kind == "identifier":
            name = self._text(function)
            if name not in (*_CONVERSIONS, *self._declared) and self._runner.get(name) != "expect":
                raise _Foreign
            arguments, options = self._arguments(name, given.parts)
            called = ast.Name(id=_CONVERSIONS.get(name, name), ctx=ast.Load())
            return ast.Call(func=called, args=arguments, keywords=options)
        if function.kind != "member_expression":
            raise _Foreign
        owner, written = function.need("object"), self._text(function.need("property"))
        if written == "includes" and len(given.parts) == 1:
            # True for a text in a text and for a value in a list, as `in` is.
            return ast.Compare(
                left=self._expression(given.parts[0]),
                ops=[ast.In()],
                comparators=[self._expression(owner)],
            )
        if written in _IDIOMS:
            arguments, _ = self._arguments(written, given.parts)
            read = ast.Attribute(
                value=self._expression(owner), attr=_IDIOMS[written], ctx=ast.Load()
            )
            return ast.Call(func=read, args=arguments, keywords=[])
        method = snake(written)
        if self._text(owner) == "console":
            arguments, _ = self._arguments("print", given.parts)
            return ast.Call(func=ast.Name(id="print", ctx=ast.Load()), args=arguments, keywords=[])
        if written == "toString" and not given.parts:
            return ast.Call(
                func=ast.Name(id="str", ctx=ast.Load()), args=[self._expression(owner)], keywords=[]
            )
        if owner.kind == "member_expression" and self._text(owner.need("property")) == "not":
            # `expect(x).not.toBeVisible()` is `expect(x).not_to_be_visible()`.
            owner, method = owner.need("object"), f"not_{method}"
        method = self._known(method)
        if not given.parts and method in _PROPERTIES:
            return ast.Attribute(value=self._expression(owner), attr=method, ctx=ast.Load())
        arguments, options = self._arguments(method, given.parts)
        if method in ("once", "on") and len(given.parts) == 2:
            arguments[1] = self._answer(given.parts[1]) or arguments[1]
        called_ = ast.Attribute(value=self._expression(owner), attr=method, ctx=ast.Load())
        return ast.Call(func=called_, args=arguments, keywords=options)

    def _arguments(
        self, method: str, nodes: Sequence[_Syntax]
    ) -> tuple[list[ast.expr], list[ast.keyword]]:
        """The arguments of a call. An object written as the last one is the options of the
        call, which Python takes as keyword arguments."""
        options: list[ast.keyword] = []
        if nodes and nodes[-1].kind == "object" and method not in _OBJECT_ARGUMENT:
            keys, values = self._members(nodes[-1])
            if any(key is not None and not snake(key).isidentifier() for key in keys):
                # A key that is no name would be written into the code as it is.
                raise _Foreign
            options = [
                ast.keyword(arg=None if key is None else snake(key), value=value)
                for key, value in zip(keys, values, strict=True)
            ]
            nodes = nodes[:-1]
        if any(node.kind == "spread_element" for node in nodes):
            raise _Foreign
        return [self._argument(method, node) for node in nodes], options

    def _argument(self, method: str, node: _Syntax) -> ast.expr:
        if node.kind not in _FUNCTIONS:
            return self._expression(node)
        if method in _IN_PAGE:
            if any(inner.kind in _TYPED for inner in node.walk()):
                # The page runs JavaScript: it cannot read the types of TypeScript.
                raise _Foreign
            return self._at(ast.Constant(value=self._text(node)), node)
        if method not in _CALLBACKS:
            raise _Foreign
        try:
            return self._expression(node)
        except _Foreign:
            # A function with statements: only `_answer` knows one. The call is not
            # converted unless it does.
            return self._at(ast.Name(id=_PLACEHOLDER, ctx=ast.Load()), node)

    def _lambda(self, node: _Syntax) -> ast.expr:
        """A function of one expression: `dialog => dialog.dismiss()`."""
        body = node.need("body")
        if body.kind == "statement_block":
            raise _Foreign
        return ast.Lambda(args=self._parameters(node), body=self._expression(body))

    def _parameters(self, function: _Syntax) -> ast.arguments:
        single = function.get("parameter")
        listed = function.get("parameters")
        nodes = [single] if single is not None else ([] if listed is None else listed.parts)
        names: list[str] = []
        for node in nodes:
            pattern = node.get("pattern") or node
            if pattern.kind != "identifier":
                raise _Foreign
            names.append(self._text(pattern))
        return ast.arguments(
            posonlyargs=[],
            args=[ast.arg(arg=name) for name in names],
            kwonlyargs=[],
            kw_defaults=[],
            defaults=[],
        )

    def _answer(self, function: _Syntax) -> ast.expr | None:
        """The answer to a dialog that the code generator writes with statements:

            page.once('dialog', dialog => {
              console.log(`Dialog message: ${dialog.message()}`);
              dialog.dismiss().catch(() => {});
            });

        as `lambda dialog: dialog.dismiss()`. None for another function."""
        if function.kind not in _FUNCTIONS:
            return None
        body = function.get("body")
        if body is None or body.kind != "statement_block":
            return None
        try:
            parameters = self._parameters(function)
        except _Foreign:
            return None
        if len(parameters.args) != 1:
            return None
        dialog = parameters.args[0].arg
        answers: list[ast.expr] = []
        for statement in body.parts:
            call = self._bare_call(statement)
            if call is None:
                return None
            called = call.need("function")
            if called.kind != "member_expression":
                return None
            owner, method = self._text(called.need("object")), self._text(called.need("property"))
            if owner == dialog and method in ("accept", "dismiss"):
                try:
                    answers.append(self._expression(call))
                except _Foreign:
                    return None
            elif owner != "console":
                return None
        if len(answers) != 1:
            return None
        return self._at(ast.Lambda(args=parameters, body=answers[0]), function)


def convert(source: str, *, tsx: bool = False) -> Conversion:
    """Convert the text of a TypeScript or JavaScript script of the browser library, of a file
    of its test runner, or of a journey of Elastic Synthetics. `tsx` reads the tags of JSX."""
    deep = ConversionError(TOO_DEEP)
    try:
        root = _syntax(parse_script(source, tsx))
    except (ValueError, RecursionError):
        raise deep from None
    broken = next((node for node in root.walk() if node.kind in ("ERROR", "MISSING")), None)
    if broken is not None:
        raise ConversionError(
            f"Line {broken.line} of the script is not valid TypeScript or JavaScript. Correct "
            "the script and convert it again."
        )
    reader = _Reader(source)
    try:
        tree = ast.fix_missing_locations(reader.module(root))
        script = Script(tree, titles=reader.titles, source=source.splitlines())
        for kind, line, message in reader.notes:
            script.note(kind, line, message)
        return script.convert()
    except RecursionError:
        raise deep from None
