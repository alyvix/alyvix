# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The pins of a node: those its descriptor lists, then those its rules of dynamic pins give
for the test case (alyvix/spec/README.md, "Node descriptors").

The functions here read a node as `testcase.json` has it. The same rules are in the model of
the editor; both are tested against `alyvix/spec/fixtures/pins`.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

from alyvix.flow.values import TEMPLATE_NAME

# A rule gives at most this many pins, whatever a config says: a count of a billion in a file
# must cost nothing.
MAX_PINS_OF_RULE: Final = 256
SCALAR_TYPES: Final = frozenset(
    {
        "boolean",
        "integer",
        "float",
        "string",
        "duration",
        "datetime",
        "image",
        "rect",
        "point",
        "locator",
        "measure",
        "secret",
        "any",
    }
)
_IDENTIFIER: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PLACE: Final = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_CONTAINER: Final = re.compile(r"(list)<([A-Za-z]+)>|(map)<string,([A-Za-z]+)>")
# The sides of a node in the order of its pins, each with the key of the descriptor that
# lists its pins and the name the rules of dynamic pins give to the side.
_SIDES: Final = (
    ("exec_input", "inputs", None),
    ("exec_output", "outputs", "exec_outputs"),
    ("data_input", "data_inputs", "data_inputs"),
    ("data_output", "data_outputs", "data_outputs"),
)


@dataclass(frozen=True)
class NodePin:
    # exec_input, exec_output, data_input or data_output.
    side: str
    id: str
    # None for an execution pin. A type variable that the test case decides is the type it
    # takes; one that the connections decide stays a variable (`T`).
    type: str | None = None


def pins_of(
    node: Mapping[str, Any],
    descriptor: Mapping[str, Any],
    *,
    testcase: Mapping[str, Any] | None = None,
    function: Mapping[str, Any] | None = None,
) -> list[NodePin]:
    """The pins of a node, in order: execution inputs, execution outputs, data inputs, data
    outputs; on each side the pins of the descriptor, then those of its rules.

    `function` is the function whose graph holds the node. Without `testcase`, the rules
    that need it (functions, variables, parameters) find nothing.

    A pin without a valid id, or with the id of an earlier pin of its side, is left out: the
    validation reports such a node.
    """
    bound = dict(_bound_types(node, descriptor, testcase or {}, function))
    execution = descriptor.get("exec") or {}
    pins: list[NodePin] = []
    for side, key, rule_side in _SIDES:
        found: list[tuple[str, str | None]]
        if side.startswith("exec"):
            found = [(pin, None) for pin in execution.get(key, [])]
        else:
            found = [(pin["id"], pin["type"]) for pin in descriptor.get(key, [])]
        for rule in descriptor.get("dynamic_pins", []):
            if rule["as"] == rule_side:
                found.extend(_pins_of_rule(rule, node, testcase or {}, function))
        seen: set[str] = set()
        for pin_id, kind in found:
            if not _IDENTIFIER.fullmatch(pin_id) or pin_id in seen:
                continue
            seen.add(pin_id)
            if side.startswith("exec"):
                pins.append(NodePin(side, pin_id))
            elif kind is not None:
                pins.append(NodePin(side, pin_id, _typed(kind, bound)))
    return pins


def parse_type(text: str) -> tuple[str | None, str]:
    """A type as (container, element): `list<integer>` is ("list", "integer")."""
    found = _CONTAINER.fullmatch(text)
    if found is None:
        return None, text
    return (found[1], found[2]) if found[1] else (found[3], found[4])


def format_type(container: str | None, element: str) -> str:
    if container == "list":
        return f"list<{element}>"
    return f"map<string,{element}>" if container == "map" else element


def is_type_variable(element: str) -> bool:
    return len(element) == 1 and "A" <= element <= "Z"


def _typed(kind: str, bound: Mapping[str, tuple[str | None, str]]) -> str:
    container, element = parse_type(kind)
    binding = bound.get(element)
    if binding is None:
        return kind
    if container is None:
        return format_type(*binding)
    # A list of lists is not a type: the variable then stays free.
    return format_type(container, binding[1]) if binding[0] is None else kind


def _pins_of_rule(
    rule: Mapping[str, Any],
    node: Mapping[str, Any],
    testcase: Mapping[str, Any],
    function: Mapping[str, Any] | None,
) -> Iterator[tuple[str, str | None]]:
    """The pins one rule gives for a node, as (id, type); none when the rule finds nothing."""
    source = rule["from"]
    kind = rule.get("type")
    config = (node.get("config") or {}).get(rule["config"]) if "config" in rule else None
    if source == "config_count":
        if isinstance(config, float) and config.is_integer():
            config = int(config)
        if isinstance(config, int) and not isinstance(config, bool) and "id" in rule:
            for index in range(min(max(config, 0), MAX_PINS_OF_RULE)):
                yield _fill(rule["id"], index, None), kind
    elif source == "config_items":
        if isinstance(config, list) and "id" in rule:
            first = rule.get("skip", 0)
            wanted = rule.get("where")
            for index, item in enumerate(config[first : first + MAX_PINS_OF_RULE], first):
                if wanted is None or _holds(item, wanted):
                    yield _fill(rule["id"], index, item), kind
    elif source == "config_pins":
        if isinstance(config, list):
            for item in config[:MAX_PINS_OF_RULE]:
                if isinstance(item, dict):
                    pin, declared = item.get("id"), item.get("type")
                    if isinstance(pin, str) and isinstance(declared, str):
                        yield pin, declared
    elif source in ("function_inputs", "function_outputs"):
        definition = function
        if "config" in rule:
            functions = testcase.get("functions", {})
            definition = functions.get(config) if isinstance(config, str) else None
        if definition is not None:
            for pin in definition.get("inputs" if source == "function_inputs" else "outputs", []):
                yield pin["id"], pin["type"]
    elif source == "template_names":
        template = (node.get("inputs") or {}).get(rule.get("input", ""), {}).get("value")
        if isinstance(template, str):
            names = dict.fromkeys(found[1] for found in TEMPLATE_NAME.finditer(template))
            for name in list(names)[:MAX_PINS_OF_RULE]:
                yield name, kind


def _holds(item: object, wanted: object) -> bool:
    """True when an item of a config list holds the values a rule asks for (`where`): every
    property at the same value, an object compared property by property."""
    if isinstance(wanted, dict):
        return isinstance(item, dict) and all(
            name in item and _holds(item[name], value) for name, value in wanted.items()
        )
    # True is not 1: the values of `where` are texts and booleans.
    return type(item) is type(wanted) and item == wanted


def _fill(text: str, index: int, item: object) -> str:
    """The `id` of a rule with its places filled for one pin."""

    def place(match: re.Match[str]) -> str:
        name = match[1]
        if name == "index":
            return str(index)
        value = item if name == "item" else item.get(name) if isinstance(item, dict) else None
        return value if isinstance(value, str) else ""

    return _PLACE.sub(place, text)


def _bound_types(
    node: Mapping[str, Any],
    descriptor: Mapping[str, Any],
    testcase: Mapping[str, Any],
    function: Mapping[str, Any] | None,
) -> Iterator[tuple[str, tuple[str | None, str]]]:
    """The type variables of a node that the test case decides, with the type each takes."""
    for variable, binding in descriptor.get("type_bindings", {}).items():
        value = (node.get("config") or {}).get(binding["config"])
        if not isinstance(value, str):
            continue
        kind: object = None
        if binding["from"] == "config":
            kind = value
        elif binding["from"] == "parameter":
            kind = _type_named(testcase.get("parameters", []), value)
        elif binding["from"] == "variable":
            # A variable of the function hides one of the test case with the same name.
            kind = _type_named((function or {}).get("variables", []), value) or _type_named(
                testcase.get("variables", []), value
            )
        if isinstance(kind, str):
            parsed = parse_type(kind)
            if parsed[1] in SCALAR_TYPES:
                yield variable, parsed


def _type_named(items: list[Mapping[str, Any]], name: str) -> object:
    return next((item.get("type") for item in items if item.get("name") == name), None)
