# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The specification of the file formats, and the reading of its files that programs use:
the node descriptors (`nodes/`) and the JSON Schemas (`schemas/`).

The folder is inside the package because the descriptors and the schemas are needed at run
time, so they must be in the wheel. The texts start at `README.md`.
"""

import json
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any, Final

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource

SCHEMA_BASE: Final = "https://alyvix.com/spec/1/"


@cache
def descriptors() -> Mapping[str, Mapping[str, Any]]:
    """Every node descriptor of `nodes/`, by node type id. The result is shared: do not
    change it."""
    found: dict[str, Mapping[str, Any]] = {}
    for document in _documents("nodes", ".json").values():
        for descriptor in document["nodes"]:
            if descriptor["id"] in found:
                raise ValueError(f"the node type {descriptor['id']} is described twice")
            found[descriptor["id"]] = descriptor
    return found


@cache
def schemas() -> Mapping[str, Any]:
    """The documents of `schemas/`, by file name."""
    return _documents("schemas", ".schema.json")


@cache
def validator_for(reference: str) -> Draft202012Validator:
    """A validator for a schema file (`testcase.schema.json`), or for one definition inside
    a schema file (`common.schema.json#/$defs/duration`)."""
    file = reference.partition("#")[0]
    return Draft202012Validator(_inlined({"$ref": reference}, file), registry=_registry())


# The keywords of a schema whose value is a schema, a list of schemas, a map of schemas.
_ONE: Final = frozenset(
    {
        "additionalProperties",
        "contains",
        "contentSchema",
        "else",
        "if",
        "items",
        "not",
        "propertyNames",
        "then",
        "unevaluatedItems",
        "unevaluatedProperties",
    }
)
_LIST: Final = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_MAP: Final = frozenset({"dependentSchemas", "patternProperties", "properties"})


def _inlined(schema: Any, file: str, inside: frozenset[str] = frozenset()) -> Any:
    """A schema of the file `file` with each reference to these schema files replaced by
    what it names. The validator looks a reference up again for every value it checks:
    with the references in place, the check of a test case of some thousand nodes took
    twice as long. A reference that leads back to itself stays a reference, with its
    full address."""
    if not isinstance(schema, dict):
        return schema
    made: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "$defs":
            # Nothing reads them any more.
            continue
        if key in _ONE:
            made[key] = _inlined(value, file, inside)
        elif key in _LIST and isinstance(value, list):
            made[key] = [_inlined(item, file, inside) for item in value]
        elif key in _MAP and isinstance(value, dict):
            made[key] = {name: _inlined(item, file, inside) for name, item in value.items()}
        else:
            made[key] = value
    reference = made.pop("$ref", None)
    if not isinstance(reference, str):
        return made
    name, _, pointer = reference.partition("#")
    name = name or file
    address = f"{name}#{pointer}"
    if name not in schemas() or address in inside:
        return {**made, "$ref": SCHEMA_BASE + address if name in schemas() else reference}
    target: Any = schemas()[name]
    for step in pointer.split("/")[1:]:
        target = target[step.replace("~1", "/").replace("~0", "~")]
    named = _inlined(target, name, inside | {address})
    # Keywords beside a reference apply together with what it names.
    return {**made, "allOf": [*made.get("allOf", []), named]} if made else named


_KINDS: Final = {
    "string": "a text",
    "integer": "a whole number",
    "number": "a number",
    "boolean": "true or false",
    "array": "a list",
    "object": "a group of values",
    "null": "empty",
}


def wrong(error: ValidationError) -> str:
    """What a value does against its schema, as the end of a sentence about that value: a
    user reads it, so it names the limit and not the rule of the schema."""
    limit: Any = error.validator_value
    given: Any = error.instance
    match error.validator:
        case "required":
            missing = [name for name in limit if name not in given]
            return f"has no value for: {', '.join(missing)}"
        case "additionalProperties":
            known = error.schema.get("properties", {}) if isinstance(error.schema, dict) else {}
            extra = [str(name) for name in given if name not in known]
            return f"has a value that is not known there: {', '.join(extra)}"
        case "type":
            kinds = limit if isinstance(limit, list) else [limit]
            return f"must be {' or '.join(_KINDS.get(kind, str(kind)) for kind in kinds)}"
        case "enum":
            return f"must be one of: {', '.join(str(item) for item in limit)}"
        case "const":
            return f"must be {limit}"
        case "minimum":
            return f"must be {limit} or more"
        case "maximum":
            return f"must be {limit} or less"
        case "minItems":
            return f"needs at least {limit} item{'' if limit == 1 else 's'}"
        case "maxItems":
            return f"can have at most {limit} items"
        case "uniqueItems":
            return "has the same item twice"
        case "minLength":
            return "cannot be empty" if limit == 1 else f"needs at least {limit} characters"
        case "maxLength":
            return f"can have at most {limit} characters"
        case "pattern":
            return f"is not written as it must be (the rule is {limit})"
        case _:
            return f"is not valid ({error.message})"


@cache
def _registry() -> Registry[Any]:
    return Registry().with_resources(
        (document["$id"], Resource.from_contents(document)) for document in schemas().values()
    )


def _documents(folder: str, suffix: str) -> dict[str, Any]:
    files = sorted(
        (entry for entry in resources.files(__name__).joinpath(folder).iterdir()),
        key=lambda entry: entry.name,
    )
    return {
        entry.name: json.loads(entry.read_text(encoding="utf-8"))
        for entry in files
        if entry.name.endswith(suffix)
    }
