# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Loading of the files of `alyvix/spec/` for the tests."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from alyvix import spec

SPEC = Path(spec.__file__).resolve().parent
SCHEMAS = SPEC / "schemas"
FIXTURES = SPEC / "fixtures"
NODES = SPEC / "nodes"
SCHEMA_BASE = spec.SCHEMA_BASE


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def schema_documents() -> Mapping[str, Any]:
    return spec.schemas()


def validator_for(reference: str) -> Draft202012Validator:
    """A validator for a schema file, or for one definition inside a schema file."""
    return spec.validator_for(reference)


def node_descriptors() -> dict[str, Mapping[str, Any]]:
    """Every node descriptor of `alyvix/spec/nodes`, by node type id; a copy that a test can
    add to."""
    return dict(spec.descriptors())
