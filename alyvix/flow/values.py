# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Values of the type system at run time, and string templates.

| Type | Python value |
| --- | --- |
| `boolean`, `integer`, `string` | `bool`, `int`, `str` |
| `float`, `duration` | `float` (a duration is in milliseconds) |
| `datetime` | `datetime` with a time zone |
| `secret` | `Secret` |
| `list<T>`, `map<string,T>` | `list`, `dict` with text keys |
| `any` | every value except a `Secret` |
"""

import json
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Final
from urllib.parse import quote, quote_plus

from alyvix.spec import validator_for

_LOCATOR = "common.schema.json#/$defs/locator"
# A secret shorter than this is not looked for inside texts: a text of one or two letters is
# in almost every text, and hiding it everywhere would leave nothing readable.
MIN_MASKED_CHARACTERS: Final = 4
MASK: Final = "***"
_TYPE = re.compile(r"list<(?P<item>[a-z]+)>|map<string,(?P<value>[a-z]+)>|(?P<scalar>[a-z]+)")
# A place of a template: `${name}` with an identifier inside.
TEMPLATE_NAME = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class Secret:
    """A text that is never shown: not in logs, reports or error messages."""

    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        self._text = text

    def reveal(self) -> str:
        return self._text

    def __repr__(self) -> str:
        return "Secret(***)"

    def __str__(self) -> str:
        return MASK

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._text == self._text

    def __hash__(self) -> int:
        return hash(self._text)


def masker(secrets: Iterable[str]) -> Callable[[str], str]:
    """A function that writes `***` in place of the texts of `secrets` wherever they are in a
    text: as they are, in any case of their letters, encoded as in a URL, and escaped as in a
    JSON string (a request body inside a network log is often JSON).

    A secret shorter than `MIN_MASKED_CHARACTERS` (also an empty one) is left out. The longest
    secret is looked for first, so a secret inside another one leaves nothing behind.
    """
    forms = {
        form
        for secret in secrets
        if len(secret) >= MIN_MASKED_CHARACTERS
        for form in (
            secret,
            quote(secret, safe=""),
            quote_plus(secret),
            json.dumps(secret)[1:-1],
            json.dumps(secret, ensure_ascii=False)[1:-1],
        )
    }
    if not forms:
        return lambda text: text
    pattern = re.compile(
        "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True)), re.IGNORECASE
    )
    return lambda text: pattern.sub(MASK, text)


class TypeMismatch(ValueError):
    """A value does not have the type that is needed. The message never holds the value."""


def type_name(value: object) -> str:
    """The name of the type of a value, for a message."""
    names: tuple[tuple[type, str], ...] = (
        (bool, "boolean"),
        (int, "integer"),
        (float, "float"),
        (str, "string"),
        (Secret, "secret"),
        (datetime, "datetime"),
        (list, "list"),
        (dict, "map"),
    )
    if value is None:
        return "nothing"
    return next((name for kind, name in names if isinstance(value, kind)), "an unknown type")


def convert(value: object, wanted: str, *, literal: bool = False) -> object:
    """Check that a value has the type `wanted` and give it in the form of that type.

    A whole number becomes a float where a float or a duration is needed. With `literal` the
    value comes from JSON (a literal of the test case, an argument of the run): there a date
    and a secret are texts. A type that is not known here (a type variable such as `T`) takes
    every value.
    """
    match = _TYPE.fullmatch(wanted)
    if match is None:
        return value
    if match["item"] is not None:
        if isinstance(value, list):
            return [convert(item, match["item"], literal=literal) for item in value]
    elif match["value"] is not None:
        if isinstance(value, dict) and all(isinstance(key, str) for key in value):
            return {
                key: convert(item, match["value"], literal=literal) for key, item in value.items()
            }
    else:
        found = _scalar(value, wanted, literal)
        if found is not _NO:
            return found
    raise TypeMismatch(f"a value of type {type_name(value)} was given where {wanted} is needed")


_NO = object()


def _scalar(value: object, wanted: str, literal: bool) -> object:
    number = isinstance(value, int | float) and not isinstance(value, bool)
    match wanted:
        case "boolean" if isinstance(value, bool):
            return value
        case "integer" if number and isinstance(value, int):
            return value
        case "float" | "duration" if number:
            try:
                return float(value)  # type: ignore[arg-type]
            except OverflowError:
                return _NO
        case "string" if isinstance(value, str):
            return value
        case "datetime" if isinstance(value, datetime) and value.tzinfo is not None:
            return value
        case "datetime" if literal and isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                return _NO
            return parsed.astimezone(UTC) if parsed.tzinfo is not None else _NO
        case "secret" if isinstance(value, Secret):
            return value
        case "secret" if literal and isinstance(value, str):
            return Secret(value)
        case "any" if not isinstance(value, Secret):
            return value
        case "locator" if isinstance(value, dict) and validator_for(_LOCATOR).is_valid(value):
            return value
        # shortcut: image, rect, point and measure are not checked here; the tasks that build
        # the vision and measure values add their checks.
        case "image" | "rect" | "point" | "measure":
            return value
    return _NO


def to_text(value: object) -> str:
    """The "anything to string" rule: a text as it is, every other value as JSON writes it, a
    date as ISO 8601 in UTC. A secret has no text."""
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return _iso(value)
    return json.dumps(value, default=_json_default, ensure_ascii=False)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json_default(value: object) -> str:
    if isinstance(value, datetime):
        return _iso(value)
    raise TypeMismatch(f"a value of type {type_name(value)} cannot be written as text")


def render(template: str, lookup: Callable[[str], object]) -> str | Secret:
    """Fill the `${name}` places of a template with the values `lookup` gives.

    A place is `${name}` with an identifier inside; it cannot be escaped, and every other
    text stays as written. A template that takes a secret gives a secret.
    """
    secret = False

    def fill(place: re.Match[str]) -> str:
        nonlocal secret
        value = lookup(place[1])
        if isinstance(value, Secret):
            secret = True
            return value.reveal()
        return to_text(value)

    text = TEMPLATE_NAME.sub(fill, template)
    return Secret(text) if secret else text
