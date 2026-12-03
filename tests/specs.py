# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Loading of the files of `spec/` for the tests."""

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

SPEC = Path(__file__).resolve().parent.parent / "spec"
SCHEMAS = SPEC / "schemas"
FIXTURES = SPEC / "fixtures"
NODES = SPEC / "nodes"
SCHEMA_BASE = "https://alyvix.com/spec/1/"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def schema_documents() -> dict[str, Any]:
    return {path.name: load_json(path) for path in sorted(SCHEMAS.glob("*.schema.json"))}


def validator_for(reference: str) -> Draft202012Validator:
    """Build a validator for a schema file, or for one definition inside a schema file."""
    registry: Registry[Any] = Registry().with_resources(
        (document["$id"], Resource.from_contents(document))
        for document in schema_documents().values()
    )
    return Draft202012Validator({"$ref": SCHEMA_BASE + reference}, registry=registry)


def node_descriptors() -> dict[str, dict[str, Any]]:
    """Every node descriptor of `spec/nodes`, by node type id."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(NODES.glob("*.json")):
        for descriptor in load_json(path)["nodes"]:
            assert descriptor["id"] not in found, f"{descriptor['id']} is described twice"
            found[descriptor["id"]] = descriptor
    return found
