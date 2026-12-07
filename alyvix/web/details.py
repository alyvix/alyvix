# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The details of a step in the browser, by detail level, as small named numbers (and the URLs
of the slowest requests).

What the page says comes from `timing.js`; the sizes and the times of the requests come from
the request events of the browser library. Everything the page answers is checked here: a
value that is not a finite number of zero or more is left out.
"""

import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from playwright.sync_api import Error, Request

_LOG = logging.getLogger(__name__)

# The levels that read the page, and the levels that also read the requests.
PAGE_LEVELS: Final = frozenset({"web_vitals", "network", "full"})
NETWORK_LEVELS: Final = frozenset({"network", "full"})
# A user timing name, or an element identifier, of the page is cut to this length in the name
# of an attribute.
_NAME_CHARACTERS: Final = 100
# How many of the slowest requests of a step are named.
_SLOWEST: Final = 5


@dataclass(frozen=True)
class Watch:
    """Requests that get a name of their own (`perf.watch_request`)."""

    name: str
    # True for the URL of a request that the watch takes.
    matches: Callable[[str], bool]
    # An HTTP method, or `any`.
    method: str
    warning_ms: float | None
    critical_ms: float | None


@dataclass(frozen=True)
class WatchedRequest:
    """A request that a watch took, with the limits of the watch."""

    name: str
    started_at: datetime
    duration_ms: float
    warning_ms: float | None
    critical_ms: float | None


def number(value: object) -> float | None:
    """A finite number of zero or more, as the page gave it; None for anything else."""
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return float(value)
    return None


def page(level: str, navigated: bool, found: object) -> dict[str, float]:
    """The details that the page gave at the end of a step (`end()` of `timing.js`)."""
    if level not in PAGE_LEVELS or not isinstance(found, dict):
        return {}
    listed = found.get("entries")
    entries = (
        [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else []
    )
    details: dict[str, float] = {}
    navigation = found.get("navigation")
    if navigated and isinstance(navigation, dict):
        _put(details, "ttfb_ms", navigation.get("responseStart"))
        for entry in _of_type(entries, "paint"):
            if entry.get("name") == "first-contentful-paint":
                _put(details, "fcp_ms", entry.get("startTime"))
        # The last candidate is the largest contentful paint so far.
        for entry in _of_type(entries, "largest-contentful-paint"):
            _put(details, "lcp_ms", entry.get("startTime"))
        for name, key in (
            ("dom_content_loaded_ms", "domContentLoadedEventEnd"),
            ("load_ms", "loadEventEnd"),
        ):
            # Zero: the event has not ended yet.
            if ended := number(navigation.get(key)):
                details[name] = ended
    details["cls"] = sum(
        number(entry.get("value")) or 0.0
        for entry in _of_type(entries, "layout-shift")
        if entry.get("hadRecentInput") is not True
    )
    # An event of an interaction (a click, a key) has an interaction id.
    interactions = [
        number(entry.get("duration")) or 0.0
        for entry in _of_type(entries, "event")
        if number(entry.get("interactionId"))
    ]
    if interactions:
        details["inp_ms"] = max(interactions)
    if level in NETWORK_LEVELS and navigated and isinstance(navigation, dict):
        _phases(details, navigation)
    if level == "full":
        _full(details, entries, found)
    # The clock of the page is not finer than a microsecond.
    return {name: round(value, 3) for name, value in details.items()}


def _of_type(entries: Iterable[dict[str, object]], kind: str) -> list[dict[str, object]]:
    return [entry for entry in entries if entry.get("entryType") == kind]


def _put(details: dict[str, float], name: str, value: object) -> None:
    checked = number(value)
    if checked is not None:
        details[name] = checked


def _phases(details: dict[str, float], navigation: Mapping[str, object]) -> None:
    """The phases of the request of a new document, from its navigation timing."""
    for name, begin, end in (
        ("dns_ms", "domainLookupStart", "domainLookupEnd"),
        ("connect_ms", "connectStart", "connectEnd"),
        ("tls_ms", "secureConnectionStart", "connectEnd"),
        ("request_ms", "requestStart", "responseStart"),
        ("response_ms", "responseStart", "responseEnd"),
    ):
        first, last = number(navigation.get(begin)), number(navigation.get(end))
        if first is not None and last is not None:
            # A start of zero: the phase did not happen (no TLS, a connection used again).
            details[name] = last - first if first > 0 and last >= first else 0.0


def _full(
    details: dict[str, float], entries: list[dict[str, object]], found: Mapping[str, object]
) -> None:
    for kind, name in (
        ("longtask", "long_tasks"),
        ("long-animation-frame", "long_animation_frames"),
    ):
        durations = [number(entry.get("duration")) or 0.0 for entry in _of_type(entries, kind)]
        details[name] = len(durations)
        details[f"{name}_ms"] = sum(durations)
    # A mark is the time it was made; a measure is how long it took; an element is the time
    # it was rendered.
    for kind, key in (("marks", "start"), ("measures", "duration"), ("elements", "start")):
        items = found.get(kind)
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                _put(details, f"{kind[:-1]}.{item['name'][:_NAME_CHARACTERS]}", item.get(key))
    _put(details, "js_heap_bytes", found.get("heap"))


def network(requests: Sequence[Request]) -> dict[str, float | str]:
    """How many requests ended, and how many bytes they brought, in all and by resource
    type (`document`, `script`, `image`, ...); the URL and the duration of the five slowest,
    slowest first (`slowest.1.url`, `slowest.1.ms`, ...)."""
    counts: Counter[str] = Counter()
    sizes: Counter[str] = Counter()
    durations: list[tuple[float, str]] = []
    for request in requests:
        kind = request.resource_type
        counts[kind] += 1
        duration = number(request.timing["responseEnd"])
        if duration is not None:
            durations.append((duration, request.url))
        try:
            # One call to the browser for each request: only the network levels ask for it.
            measured = request.sizes()
        except Error as error:
            _LOG.debug("the size of a request is not known: %s", error.message)
            continue
        sizes[kind] += max(measured["responseHeadersSize"], 0) + max(
            measured["responseBodySize"], 0
        )
    details: dict[str, float | str] = {
        "requests": counts.total(),
        "transfer_bytes": sizes.total(),
    }
    for kind in sorted(counts):
        details[f"requests.{kind}"] = counts[kind]
        details[f"transfer_bytes.{kind}"] = sizes[kind]
    durations.sort(key=lambda item: item[0], reverse=True)
    for rank, (duration, url) in enumerate(durations[:_SLOWEST], start=1):
        details[f"slowest.{rank}.url"] = url
        details[f"slowest.{rank}.ms"] = round(duration, 3)
    return details


def watched(requests: Sequence[Request], watches: Iterable[Watch]) -> list[WatchedRequest]:
    """The requests that the watches take; a request may be taken by more than one."""
    found: list[WatchedRequest] = []
    chosen = list(watches)
    for request in requests:
        timing = request.timing
        start, duration = number(timing["startTime"]), number(timing["responseEnd"])
        if start is None or duration is None:
            continue
        for watch in chosen:
            if watch.method in ("any", request.method) and watch.matches(request.url):
                found.append(
                    WatchedRequest(
                        watch.name,
                        datetime.fromtimestamp(start / 1000, UTC),
                        duration,
                        watch.warning_ms,
                        watch.critical_ms,
                    )
                )
    return found
