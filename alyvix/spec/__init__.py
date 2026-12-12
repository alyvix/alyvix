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
    return Draft202012Validator({"$ref": SCHEMA_BASE + reference}, registry=_registry())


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
