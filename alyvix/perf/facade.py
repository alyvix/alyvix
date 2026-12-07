# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Measures in the code of a code node (`from alyvix import perf`).

The code needs nothing to be measured: the node and every call of `alyvix.web` are spans
already. `measure` only gives a name and limits to a piece of the code, as a group does in a
graph; `mark` keeps a point in time.
"""

import math
from collections.abc import Iterator
from contextlib import contextmanager

from alyvix.flow import NodeFailure
from alyvix.flow.code import running
from alyvix.perf.recorder import SpanRecorder


@contextmanager
def measure(
    name: str,
    *,
    warning_ms: float | None = None,
    critical_ms: float | None = None,
    key: int | str | None = None,
) -> Iterator[None]:
    """A named measure around the lines of a `with` block, with its own limits; over a limit
    it is `warning` or `critical`. It is also a decorator: `@perf.measure("name")` measures
    each call of a function. A measure that runs again under the same span gets an iteration
    key by itself; `key` gives it one."""
    _named(name)
    for limit in (warning_ms, critical_ms):
        if limit is not None and (
            isinstance(limit, bool)
            or not isinstance(limit, int | float)
            or not math.isfinite(limit)
            or limit < 0
        ):
            raise NodeFailure(
                "limit_invalid", "A limit of a measure must be a number of milliseconds, 0 or more."
            )
    if key is not None and (isinstance(key, bool) or not isinstance(key, int | str)):
        raise NodeFailure("key_invalid", "The key of a measure must be a whole number or a text.")
    ctx = running()
    recorder = ctx.service(SpanRecorder)
    begun = recorder.begin_detail(
        ctx.position, name, warning_ms=warning_ms, critical_ms=critical_ms, key=key
    )
    try:
        yield
    except BaseException:
        if begun:
            recorder.end_detail(ctx.position, failed=True)
        raise
    if begun:
        recorder.end_detail(ctx.position)


# `@perf.measured("name")` reads better on a function; it is the same measure.
measured = measure


def mark(name: str) -> None:
    """Keep a point in time of the code, under its name."""
    _named(name)
    ctx = running()
    ctx.service(SpanRecorder).mark(ctx.position, name)


def _named(name: object) -> None:
    if not isinstance(name, str) or not name:
        raise NodeFailure("measure_name_invalid", "A measure of the code needs a name.")
