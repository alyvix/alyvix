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
