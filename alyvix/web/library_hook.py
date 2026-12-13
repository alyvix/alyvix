# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measures the calls that the code of a test case makes on the browser library itself.

The code of a code node, or a whole script that a test case runs as it is, works with the real
objects of the library: nothing is wrapped and no import is replaced. `install` puts one
function around `ChannelOwner._wrap_api_call`, the place where the client of the library
begins every public call, of its synchronous and of its asynchronous interface. A call that
the mapping table of the converter knows as an action, a navigation, an assertion or a wait
becomes a detail span under the code node, named like the node that does the same and measured
in the page like a step of `alyvix.web`. The other calls (reading a text, counting elements)
are part of the time of what is around them.

A call that gives an element a private text of the run (a secret) is treated as a step of
`alyvix.web` treats it: the element is covered in the pictures of its page and, while the
browser of the run records a video or a trace, shows dots in place of its text. When the
dots cannot be set, the video and the trace of the run are not stored.

Code that starts the library itself works with a browser of its own, which is gone when
the code ends. When a call of such code fails, the hook takes the picture of its page at
that moment, with the private texts of the run covered, and the run uses it as the
picture of the failed node.

This uses names inside the library, so it is right only for the version of the library that
the package pins; `tests/test_library_hook.py` fails when an upgrade moves them.
"""

import asyncio
import logging
import os
import re
import types
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Final

import playwright
from playwright._impl import browser_type, connection
from playwright._impl.channel_owner import ApiCallOptions, ChannelOwner
from playwright._impl.client_instrumentation import ClientInstrumentation
from playwright._impl.client_stack_trace import capture_library_stack_trace
from playwright._impl.utils.zones import current_zone
from playwright.sync_api import Error
from playwright.sync_api import TimeoutError as LibraryTimeout

from alyvix.convert import mapping
from alyvix.flow import MIN_MASKED_CHARACTERS, NodeContext, NodeFailure
from alyvix.flow.code import apart, code_context, detail_level
from alyvix.perf.recorder import SpanRecorder
from alyvix.web import details
from alyvix.web.browsers import use_browsers_dir
from alyvix.web.errors import WebTimeout
from alyvix.web.session import DOTS, WebSession

_LOG: Final = logging.getLogger(__name__)

_START: Final = "window.__alyvix_timing.start()"
_END: Final = "([origin, until, level]) => window.__alyvix_timing.end(origin, until, level)"
# How long the page may take to answer a question of the timing: a page that shows a dialog
# does not answer, and the call is then measured on the clock of the program.
_ASK_S: Final = 2.0
# How long the picture of a page at a failure may take.
_PICTURE_MS: Final = 5000

# The tables of the converter, by the class of the library that a call belongs to. A page
# has the calls of an element too, with a selector (`page.click("#go")`).
_TABLES: Final[Mapping[str, tuple[Mapping[str, mapping.Call], ...]]] = {
    "Page": (mapping.PAGE_CALLS, mapping.LOCATOR_CALLS),
    "Frame": (mapping.PAGE_CALLS, mapping.LOCATOR_CALLS),
    "Locator": (mapping.LOCATOR_CALLS,),
    "Keyboard": (mapping.KEYBOARD_CALLS,),
    "LocatorAssertions": (mapping.ELEMENT_ASSERTIONS,),
    "PageAssertions": (mapping.PAGE_ASSERTIONS,),
}
_ASSERTIONS: Final = ("LocatorAssertions", "PageAssertions")
# Calls that end in a new document, which is measured until the event the call waits for.
_NAVIGATIONS: Final = frozenset({"goto", "reload", "go_back", "go_forward", "set_content"})
# The text that names an element in a selector of the library: `internal:role=button
# [name="Sign in"i]`, `internal:label="User"i`, `internal:testid=[data-testid="total"s]`.
_QUOTED: Final = re.compile(r'"((?:[^"\\]|\\.)*)"[is]?\]?$')

# The folder of this package: a call of the library made from a file of it is a step of
# `alyvix.web`, which measures it itself.
_PACKAGE: Final = str(Path(__file__).parents[1]) + os.sep
# The code nodes that have a call with a span open now. Two calls of one node that run at
# the same time (`asyncio.gather`) cannot both be the innermost span: the second has none.
_OPEN: Final[set[tuple[object, str]]] = set()

_Wrap = Callable[[Any, Callable[..., Awaitable[Any]], ApiCallOptions | None], Awaitable[Any]]
_original: _Wrap | None = None

# A frame of this function must look like a frame of the library: the library names a call
# after the innermost function of its own folder that code of another folder called.
_WRAPPER: Final = """
def _wrap_api_call(self, func, options=None):
    if not watching() or current_zone().data("apiZone") or (options and options.internal):
        return original(self, func, options)
    call = begin(self, capture_library_stack_trace(), func)
    if call is None:
        return original(self, func, options)

    async def timed():
        await call.before()
        try:
            result = await original(self, func, options)
        except BaseException as error:
            await call.after(error)
            raise
        await call.after(None)
        return result

    return timed()
"""


def _watching() -> bool:
    return code_context() is not None


def _cells(function: object, depth: int = 2) -> dict[str, object]:
    """What a function of the library keeps from where it was made: the parameters of the
    call are there. A function made inside another one is looked into as well."""
    found: dict[str, object] = {}
    code = getattr(function, "__code__", None)
    closure = getattr(function, "__closure__", None)
    if not isinstance(code, types.CodeType) or closure is None:
        return found
    for name, cell in zip(code.co_freevars, closure, strict=True):
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if isinstance(value, types.FunctionType) and depth > 1:
            found = {**_cells(value, depth - 1), **found}
        else:
            found[name] = value
    return found


def _target(kept: Mapping[str, object]) -> str:
    """The element, the address or the key of a call, for the name of its span, written as
    the functions of `alyvix.web` write it; empty when the call has none."""
    params = kept.get("params")
    given = params if isinstance(params, Mapping) else {}
    selector = given.get("selector", kept.get("selector"))
    if isinstance(selector, str) and selector:
        last = selector.rsplit(" >> ", 1)[-1]
        named = _QUOTED.search(last)
        text = named.group(1) if named is not None else last
        return f' "{text}"'
    url = given.get("url")
    if isinstance(url, str) and url:
        return f" {url.partition('://')[2] or url}"
    key = given.get("key")
    return f" {key}" if isinstance(key, str) else ""


def _page_of(owner: object) -> Any:
    """The page that a call belongs to, as the client of the library holds it."""
    kind = type(owner).__name__
    if kind == "Page":
        return owner
    return getattr(owner, "_page", None) if kind == "Frame" else None


@dataclass
class _Call:
    """One call of the library that has a span."""

    ctx: NodeContext
    name: str
    page: Any
    until: str
    level: str
    # The frame and the selector of the element that the call gives a private text of the
    # run; `private` alone: the text goes to the page without an element (the keyboard).
    private: bool = False
    frame: Any = None
    selector: str | None = None
    origin: object = None
    begun: bool = False

    @property
    def _session(self) -> WebSession | None:
        """The browser of the run, which knows the private texts and keeps the picture of a
        failure; None in a run without one."""
        try:
            return self.ctx.service(WebSession)
        except NodeFailure:
            return None

    @property
    def _key(self) -> tuple[object, str]:
        position = self.ctx.position
        return (position.call_stack, position.node)

    async def _hide(self, session: WebSession) -> None:
        """Before a private text goes to the page: cover its element in the pictures and, on
        a browser that is filmed, make it show dots."""
        if self.page is not None and self.selector is not None:
            session.raw_covered.setdefault(self.page, set()).add(self.selector)
        if apart() or not session.films:
            # The browser that the code started itself is not recorded.
            return
        frame, selector = self.frame, self.selector
        dotted = False
        if frame is not None and selector is not None and _original is not None:
            asked = _original(
                frame,
                lambda _zone: frame.eval_on_selector(selector, DOTS, None, None),
                ApiCallOptions(internal=True),
            )
            try:
                await asyncio.wait_for(asked, _ASK_S)
                dotted = True
            except (Error, TimeoutError):
                _LOG.info("an element that gets a private text could not be made to show dots")
        if not dotted:
            session.reveal()

    async def before(self) -> None:
        session = self._session
        if self.private and session is not None:
            await self._hide(session)
        if self._key in _OPEN:
            _LOG.debug("%s runs while another call is measured: it has no span", self.name)
            return
        # Taken before the page is asked: the other call can begin while this one waits.
        _OPEN.add(self._key)
        if session is not None and apart():
            # The code went on after a call that failed: its picture is of no failure.
            session.code_picture = None
        try:
            if self.page is not None:
                self.origin = await _ask(self.page, _START, None)
            recorder = self.ctx.service(SpanRecorder)
            self.begun = recorder.begin_detail(self.ctx.position, self.name, node_limits=True)
        finally:
            if not self.begun:
                _OPEN.discard(self._key)

    async def after(self, error: BaseException | None) -> None:
        if not self.begun:
            return
        measure = None
        if self.origin is not None and error is None:
            measure = await _ask(self.page, _END, [self.origin, self.until, self.level])
        _OPEN.discard(self._key)
        recorder = self.ctx.service(SpanRecorder)
        position = self.ctx.position
        if isinstance(error, LibraryTimeout):
            # The span says so; the code gets the error of the library, as it was written for.
            timeout = WebTimeout("web_timeout", "The browser did not finish this step in its time.")
            recorder.end_detail(position, failure=timeout)
        elif error is not None:
            recorder.end_detail(position, failed=True)
        elif (
            isinstance(measure, dict)
            and (duration := details.number(measure.get("duration_ms"))) is not None
        ):
            navigated = measure.get("navigated") is True
            found = details.page(self.level, navigated, measure.get("details"))
            recorder.end_detail(position, browser_ms=duration, attributes=found)
        else:
            recorder.end_detail(position)
        session = self._session
        if error is not None and self.page is not None and session is not None and apart():
            # After the span has ended: the picture is in no measure.
            session.code_picture = await _picture(self.page, session)


async def _ask(page: Any, expression: str, argument: object) -> object:
    """What the page answers to a question of the timing; None when it cannot answer in a
    short time (closed, a dialog on it, or a page without the timing script)."""
    if _original is None:
        return None
    frame = page._main_frame
    asked = _original(
        frame, lambda _zone: frame.evaluate(expression, argument), ApiCallOptions(internal=True)
    )
    try:
        return await asyncio.wait_for(asked, _ASK_S)
    except (Error, TimeoutError):
        return None


async def _picture(page: Any, session: WebSession) -> bytes | None:
    """A PNG picture of a page of the code, with what must not be seen covered; None when the
    page cannot give one."""
    if _original is None:
        return None
    covered = [
        page.locator(selector, None, None, None, None)
        for selector in sorted(session.raw_covered.get(page, ()))
    ]
    covered += [
        page.get_by_text(text, None)
        for text in sorted(session.private_texts)
        if len(text) >= MIN_MASKED_CHARACTERS
    ]
    options: dict[str, Any] = dict.fromkeys(
        (
            "type",
            "path",
            "quality",
            "omit_background",
            "full_page",
            "clip",
            "animations",
            "caret",
            "scale",
            "mask_color",
            "style",
        )
    )
    asked = _original(
        page,
        lambda _zone: page.screenshot(timeout=_PICTURE_MS, mask=covered, **options),
        ApiCallOptions(internal=True),
    )
    try:
        found: bytes = await asyncio.wait_for(asked, _PICTURE_MS / 1000 + _ASK_S)
    except (Error, TimeoutError):
        return None
    return found


def picture(page: object, session: WebSession) -> bytes | None:
    """A PNG picture of a page that code holds as an object of the synchronous interface of
    the library, with what must not be seen covered; None when it cannot be taken."""
    inner = getattr(page, "_impl_obj", None)
    wait = getattr(page, "_sync", None)
    if type(inner).__name__ != "Page" or not callable(wait):
        return None
    try:
        found = wait(_picture(inner, session))
    except Error:
        return None
    return found if isinstance(found, bytes) else None


def _begin(owner: object, trace: Mapping[str, Any], function: object) -> _Call | None:
    """The span of a call that begins, or None for a call that has none. `trace` is what the
    library found on the stack: the name of the call and the frames outside the library, the
    innermost first."""
    ctx = code_context()
    if ctx is None:
        return None
    frames = trace["frames"]
    if frames and str(frames[0]["file"]).startswith(_PACKAGE):
        return None
    api_name = str(trace["apiName"])
    kind, _, method = api_name.rpartition(".")
    key = method
    if kind in _ASSERTIONS:
        key = method.removeprefix("not_").removeprefix("to_")
    known = next((table[key] for table in _TABLES.get(kind, ()) if key in table), None)
    if known is None or known.output is not None:
        _LOG.debug("%s has no span", api_name)
        return None
    kept = _cells(function)
    verb = known.node.partition(".")[2].replace("_", " ")
    params = kept.get("params")
    given = params if isinstance(params, Mapping) else {}
    wait = given.get("waitUntil")
    until = (wait if isinstance(wait, str) else "load") if method in _NAVIGATIONS else ""
    call = _Call(ctx, f"{verb}{_target(kept)}", _page_of(owner), until, detail_level())
    try:
        private = ctx.service(WebSession).private_texts
    except NodeFailure:
        return call
    if any(isinstance(value, str) and value in private for value in given.values()):
        selector = given.get("selector")
        call.private = True
        call.frame = owner if type(owner).__name__ == "Frame" else None
        call.selector = selector if isinstance(selector, str) else None
    return call


class _Contexts:
    """Gives the timing script to the pages of a browser that the code started itself."""

    async def run_after_create_browser_context(self, context: Any) -> None:
        if not _watching() or _original is None:
            return
        script = resources.files("alyvix.web").joinpath("timing.js").read_text(encoding="utf-8")
        try:
            await _original(
                context,
                lambda _zone: context.add_init_script(script, None),
                ApiCallOptions(internal=True),
            )
        except Error as error:
            _LOG.info("a browser of the code is measured on the clock of the program: %s", error)
        ctx = code_context()
        try:
            session = None if ctx is None else ctx.service(WebSession)
        except NodeFailure:
            return
        if session is not None and session.films:
            session.tell(
                "info",
                "The video and the diagnostic trace of the run record the browser of the run. "
                "The browser that the code started itself is not recorded.",
            )


def install() -> None:
    """Put the hook into the library, once for the process. Raises `RuntimeError` when the
    library does not have the names that the hook needs."""
    global _original  # set once, when the package is loaded
    if _original is not None:
        return
    wrapped = getattr(ChannelOwner, "_wrap_api_call", None)
    params = getattr(browser_type, "_launch_params", None)
    made = getattr(connection, "create_instrumentation", None)
    if not (callable(wrapped) and callable(params) and callable(made)):
        raise RuntimeError("the browser library does not have the functions of the call hook")
    scope: dict[str, Any] = {
        "watching": _watching,
        "begin": _begin,
        "original": wrapped,
        "current_zone": current_zone,
        "capture_library_stack_trace": capture_library_stack_trace,
    }
    inside = Path(playwright.__file__).parent / "_impl" / "_alyvix_call_hook.py"
    # The text is the constant above; it is compiled here only to give its frames that name.
    exec(compile(_WRAPPER, str(inside), "exec"), scope)  # noqa: S102
    _original = wrapped
    ChannelOwner._wrap_api_call = scope["_wrap_api_call"]  # type: ignore[method-assign]

    def create_instrumentation() -> ClientInstrumentation:
        # A connection is made before the library starts its driver: code that starts
        # a browser itself finds the browsers of this installation.
        use_browsers_dir()
        instrumentation: ClientInstrumentation = made()
        instrumentation.add_listener(_Contexts())
        return instrumentation

    connection.create_instrumentation = create_instrumentation  # type: ignore[attr-defined]

    def launch_params(options: dict[str, Any]) -> dict[str, Any]:
        """The window of a browser that the code starts is the one of the run settings."""
        found: dict[str, Any] = params(options)
        ctx = code_context()
        if ctx is not None and "headless" in found:
            try:
                found["headless"] = ctx.service(WebSession).settings.headless
            except NodeFailure:
                _LOG.debug("a run without browser settings: the code chooses the window")
        return found

    browser_type._launch_params = launch_params
