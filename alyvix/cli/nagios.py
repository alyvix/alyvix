# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Nagios output of `alyvix run`: one line in the form of the Nagios plugin guidelines,
`STATE - text | performance data`.

The performance data hold only the stable set, so that every run of a test case gives the
same labels in the same order: first the duration of the run, labelled with the name of the
test case, then each measure that the test case marks `always_reported`. A value is in
milliseconds, with the warning and the critical limit of the measure when it has them. A
stable measure without a value (it did not run, or it failed) has the value `U`. When a
measure ran more than once (in a loop, or a function called twice), its last span counts.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from alyvix.perf import Stable
from alyvix.session import Outcome

_STATES: Final = ("OK", "WARNING", "CRITICAL", "UNKNOWN")
_CRITICAL: Final = 2
_UNKNOWN: Final = 3
# The statuses of a span whose duration is a measure of what it measures.
_MEASURED: Final = ("ok", "warning", "critical")
# A label with other characters goes between single quotes.
_PLAIN_LABEL: Final = re.compile(r"[A-Za-z0-9_.\-]+")
# What would break the line: a line end, another control character, and `|`, which begins the
# performance data.
_BREAKS_THE_LINE: Final = re.compile(r"[\x00-\x1f\x7f|]")


def state(outcome: Outcome) -> int:
    """The state of a run that ended, which is also the exit code of the check. A run that
    failed is critical: what the test case watches does not work. Unknown is kept for a
    check that could not be made."""
    return _CRITICAL if outcome.exit == "failed" else outcome.state


def unknown(message: str) -> str:
    """The line of a run that could not start."""
    return f"{_STATES[_UNKNOWN]} - {_one_line(message)}"


def line(
    name: str,
    outcome: Outcome,
    spans: Iterable[Mapping[str, Any]],
    stable: Sequence[Stable],
    problem: str | None = None,
) -> str:
    """The line of a run that ended. `spans` are its finished spans, in the order they ended;
    `problem` is what went wrong after the run, which makes the state unknown."""
    finished = list(spans)
    text = _text(name, outcome, finished)
    shown = state(outcome)
    if problem is not None:
        text, shown = f"{text}. {problem}", _UNKNOWN
    last = {_key(span["ref"]): span for span in finished}
    data = [_data(name, outcome.duration_us / 1000, None, None)]
    for measure in stable:
        span = last.get(_key(measure.ref))
        value = None
        if span is not None and span["status"] in _MEASURED:
            value = span["duration_us"] / 1000
        data.append(_data(measure.name, value, measure.warning_ms, measure.critical_ms))
    return f"{_STATES[shown]} - {_one_line(text)} | {' '.join(_unique(data))}"


def _text(name: str, outcome: Outcome, spans: Sequence[Mapping[str, Any]]) -> str:
    """The status text: the first failed measure, or the slowest over the limit of the state."""
    if outcome.exit == "failed":
        failed = [
            span
            for span in spans
            if "error_code" in span and not span.get("attributes", {}).get("handled")
        ]
        if failed:
            first = min(failed, key=lambda span: int(span["span_id"]))
            return (
                f'{name} failed at "{first["name"]}": {first["error_message"]} '
                f"[{first['error_code']}]"
            )
        if outcome.error_code is not None:
            return f"{name} failed: {outcome.error_message} [{outcome.error_code}]"
        return f"{name} failed"
    if outcome.exit in ("warning", "critical"):
        limit = f"{outcome.exit}_ms"
        over = [
            span
            for span in spans
            if span["status"] == outcome.exit
            and limit in span
            and span["duration_us"] / 1000 > span[limit]
        ]
        if not over:
            return f"{name} ended {outcome.exit}"
        slowest = max(over, key=lambda span: int(span["duration_us"]))
        return (
            f'{name} ended {outcome.exit}: "{slowest["name"]}" took '
            f"{_number(slowest['duration_us'] / 1000)} ms, over its {outcome.exit} limit of "
            f"{_number(slowest[limit])} ms"
        )
    return f"{name} ended ok in {_number(outcome.duration_us / 1000)} ms"


def _data(
    name: str, value_ms: float | None, warning_ms: float | None, critical_ms: float | None
) -> tuple[str, str]:
    """A label, and what follows it: `value[ms];warning;critical`, without empty limits at
    the end."""
    value = "U" if value_ms is None else f"{_number(value_ms)}ms"
    limits = ";".join(
        "" if limit is None else _number(limit) for limit in (warning_ms, critical_ms)
    )
    # A label cannot hold `=`.
    label = _one_line(name).replace("=", "_")
    return label, f"={value};{limits}".rstrip(";")


def _unique(data: Iterable[tuple[str, str]]) -> list[str]:
    """The pairs with their labels quoted when needed. A label that is taken already gets
    ` (2)`, ` (3)`, ... in the order of the stable set, which is the same in every run."""
    taken: set[str] = set()
    pairs: list[str] = []
    for label, rest in data:
        unique, count = label, 1
        while unique in taken:
            count += 1
            unique = f"{label} ({count})"
        taken.add(unique)
        quoted = (
            unique if _PLAIN_LABEL.fullmatch(unique) else "'{}'".format(unique.replace("'", "''"))
        )
        pairs.append(quoted + rest)
    return pairs


def _key(ref: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(ref.items()))


def _one_line(text: str) -> str:
    return _BREAKS_THE_LINE.sub(" ", text)


def _number(value: float) -> str:
    """A number with at most three decimals and no zeros at the end: 1500, 12.25."""
    return f"{value:.3f}".rstrip("0").rstrip(".")
