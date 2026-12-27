# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Failures of a test case, and the signals that move the flow of execution.

A failure is an `Exception`: the implementation of a node raises it. A signal is a
`BaseException`, so that an `except Exception` in the code of a node cannot swallow it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class StopPoint:
    """Where the flow of a graph was when the graph stopped."""

    # The last node the flow reached; None when it had not reached any.
    node: str | None
    # The loop keys there, and the loops of this graph that those keys of its own belong to.
    iteration: tuple[int | str, ...]
    loops: tuple[str, ...]


class ProgramError(Exception):
    """The test case or the arguments of the run cannot be used: nothing was executed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NodeFailure(Exception):
    """A node failed. `code` is stable; `message` is safe to show to a user."""

    timed_out = False

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Graph id and node id of the node that raised it, also a pure node. Set by the
        # interpreter.
        self.origin: tuple[str, str] | None = None


def component_named(component: Mapping[str, object]) -> str:
    """How a message names a component of a vision object, so that the user finds it
    in the list: by the name they gave it, with its id, or by its id alone."""
    name, ident = component.get("name"), component.get("id")
    return f"'{name}' ({ident})" if name else f"'{ident}'"


class NodeTimeout(NodeFailure):
    """A node used up its time, or the time budget of its group or function call."""

    timed_out = True


class UnhandledFailure(BaseException):
    """A failure that its node did not handle: it stops the graph and goes up to the caller."""

    def __init__(self, failure: NodeFailure, where: StopPoint) -> None:
        super().__init__(failure.message)
        self.failure = failure
        self.where = where


class BreakLoop(BaseException):
    """`flow.break_loop`: leaves the nearest loop."""


class Return(BaseException):
    """`flow.return`: ends a function with the values of its outputs."""

    def __init__(self, outputs: dict[str, object]) -> None:
        super().__init__()
        self.outputs = outputs


class Interrupted(BaseException):
    """The host asked to stop or to break the run."""

    def __init__(self, kind: Literal["stop", "break"], where: StopPoint) -> None:
        super().__init__(kind)
        self.kind = kind
        # Of the graph the request is going through: a function call sets it again for its
        # caller.
        self.where = where
