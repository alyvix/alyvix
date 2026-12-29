# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The validation of a test case: the schema of `testcase.json`, then what the schema cannot
say about its graphs.

`check` is the full validation of a document. `validate` is its second part: it takes a
document that already follows its schema, and the node descriptors. Both give every problem
they find, each with a stable code, the place and a message for the user. They never raise
for a problem of the document.

What is checked: node types and versions, the config of each node against the schema of its
descriptor, pins, edges (ends, kind, one edge for an execution output, one source for a data
input, types), required inputs, literals, the names that inputs and nodes use, the failure
policy, recursion, circles of pure nodes, the secret parameter that the HTTP credentials of
the browser name, the components of a vision object (the main is not a text, every
component has the settings of its type, every sub its region, a text its pattern when it needs
one). With the code files, `check` also checks that each
code node has its file, that the file can be read, and that the pins of a `code.python` node
are those of the signature of its function; with the names of the templates, that every image
component of a vision object has its template; with the text of `requirements.txt`, that
each of its lines is a package with one exact version.

Not checked here, and so a failure at run time: `flow.break_loop` outside a loop, and an output
read before its node ran.
"""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

from jsonschema import Draft202012Validator

from alyvix import ocr, spec
from alyvix.flow.code import PYTHON, SCRIPT, CodeInvalid, parse, path_of, signature
from alyvix.flow.errors import component_named
from alyvix.flow.pins import (
    SCALAR_TYPES,
    NodePin,
    format_type,
    is_type_variable,
    parse_type,
    pins_of,
)
from alyvix.flow.values import TEMPLATE_NAME, TypeMismatch, convert
from alyvix.testcase import pinned

EVENT_GRAPHS: Final = ("main", "fail", "exit")
_CALL: Final = "flow.call_function"
_ENTRIES: Final = {False: "flow.start", True: "flow.function_entry"}
_NORMAL_OUTPUTS: Final = ("then", "completed")
_VISION_OBJECT: Final = "vision.object"
_NO_COMPONENTS: Final = (
    'This vision node has nothing to look for yet: open its picture ("Draw on the picture" '
    "in its properties) and draw at least the main component."
)
_ALL_SETTINGS: Final = "The group of settings of the node"
# The types whose values come only from another node, a variable or a parameter.
_NOT_WRITTEN: Final = frozenset({"image", "measure"})
_COMPONENT_TYPES: Final = ("image", "rectangle", "text")

type _Type = tuple[str | None, str]


@dataclass(frozen=True)
class Issue:
    """One problem of a test case."""

    code: str
    message: str
    # `main`, `fail`, `exit` or the id of a function; None for the test case as a whole.
    graph: str | None = None
    node: str | None = None
    pin: str | None = None


def check(
    document: object,
    code: Mapping[str, str] | None = None,
    templates: Collection[str] | None = None,
    requirements: str | None = None,
) -> list[Issue]:
    """Every problem of a `testcase.json` document: those of its schema, or, when it follows
    the schema, those of its graphs. `code` holds the code files by their path in the archive
    (`code/n7.py`); without it the code nodes are not compared with their files. `templates`
    are the file names in `assets/templates/`; without them the templates are not looked
    for. `requirements` is the text of `requirements.txt`; without it the packages are not
    looked at."""
    places: dict[str, str] = {}
    for error in spec.validator_for("testcase.schema.json").iter_errors(document):
        path = "/".join(str(step) for step in error.absolute_path)
        # One problem for each place: the first thing that is wrong there.
        places.setdefault(f"'{path}'" if path else "the document", spec.wrong(error))
    if places:
        return [
            Issue(
                "schema_invalid",
                f"The test case is not written as its format asks: {place} {reason}.",
            )
            for place, reason in places.items()
        ]
    # The schema says that the document is an object.
    testcase = cast("Mapping[str, Any]", document)
    issues = validate(testcase, spec.descriptors())
    if code is not None:
        issues += _code(testcase, code)
    if templates is not None:
        issues += _templates(testcase, templates)
    if requirements is not None:
        issues += [
            Issue(
                "requirements_invalid",
                f"Line {line} of the list of packages cannot be used: a line names one "
                "package, once, with one exact version, like name==1.2.3.",
            )
            for line in pinned(requirements)[1]
        ]
    return issues


def validate(
    testcase: Mapping[str, Any], descriptors: Mapping[str, Mapping[str, Any]]
) -> list[Issue]:
    """Every problem of the graphs of a test case; an empty list when it can run."""
    issues = list(_names(testcase))
    for name in EVENT_GRAPHS:
        issues += _Graph(testcase, descriptors, name, testcase["graphs"][name], None).issues()
    for name, function in testcase["functions"].items():
        issues += _Graph(testcase, descriptors, name, function, function).issues()
    issues += _recursion(testcase)
    return issues


def _names(testcase: Mapping[str, Any]) -> Iterator[Issue]:
    for name in testcase["functions"]:
        if name in EVENT_GRAPHS:
            yield Issue(
                "function_id_reserved",
                f"A function cannot have the id '{name}': it is the name of an event graph.",
                name,
            )
    for kind in ("parameters", "variables"):
        yield from _repeated(testcase[kind], kind[:-1], None)
    for name, function in testcase["functions"].items():
        yield from _repeated(function.get("variables", []), "variable", name)
    for item in testcase["variables"]:
        yield from _default(item, "variable", None)
    for item in testcase["parameters"]:
        yield from _default(item, "parameter", None)
    for name, function in testcase["functions"].items():
        for item in function.get("variables", []):
            yield from _default(item, "variable", name)
    credentials = testcase.get("settings", {}).get("browser", {}).get("http_credentials")
    if credentials is not None:
        password = credentials["password_parameter"]
        if not any(
            item["name"] == password and item["type"] == "secret" for item in testcase["parameters"]
        ):
            yield Issue(
                "setting_parameter_invalid",
                f"The password of the HTTP credentials must be a secret parameter: '{password}' "
                "is not one.",
            )


def _code(testcase: Mapping[str, Any], code: Mapping[str, str]) -> Iterator[Issue]:
    """The code nodes against their files."""
    for graph, body in (*testcase["graphs"].items(), *testcase["functions"].items()):
        for node in body["nodes"]:
            if node["type"] not in (PYTHON, SCRIPT):
                continue
            path = path_of(node["id"])
            source = code.get(path)
            if source is None:
                yield Issue("code_missing", f"The code file {path} is missing.", graph, node["id"])
                continue
            try:
                tree, _ = parse(source, path)
                found = signature(tree) if node["type"] == PYTHON else None
            except CodeInvalid as error:
                yield Issue("code_invalid", error.message, graph, node["id"])
                continue
            config = node.get("config", {})
            if found is not None and (
                _pins(config.get("inputs")) != found.inputs
                or _pins(config.get("outputs")) != found.outputs
            ):
                yield Issue(
                    "code_signature_mismatch",
                    "The pins of the node are not those of the function in its code: read the "
                    "code again in the editor.",
                    graph,
                    node["id"],
                )


def _templates(testcase: Mapping[str, Any], templates: Collection[str]) -> Iterator[Issue]:
    """The image components of the vision objects against the templates of the archive."""
    for graph, body in (*testcase["graphs"].items(), *testcase["functions"].items()):
        for node in body["nodes"]:
            if node["type"] != _VISION_OBJECT:
                continue
            # The config may not follow its schema: `validate` says so, this check goes on.
            components = node.get("config", {}).get("components")
            for component in components if isinstance(components, list) else []:
                image = component.get("image") if isinstance(component, dict) else None
                name = image.get("template") if isinstance(image, dict) else None
                if isinstance(name, str) and name not in templates:
                    yield Issue(
                        "template_missing",
                        f"The template '{name}' of the component "
                        f"{component_named(component)} is not "
                        "among the templates of the test case.",
                        graph,
                        node["id"],
                    )


def _vision_object(config: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    """What the schema of a vision object cannot say about its components, as (code,
    message). `config` follows the schema."""
    components: list[Mapping[str, Any]] = config["components"]
    if components[0]["type"] == "text":
        yield "text_main", "The first component is the main and cannot be a text."
    seen: set[str] = set()
    for index, component in enumerate(components):
        name = component["id"]
        if name in seen:
            yield "component_twice", f"Two components have the id '{name}'."
        seen.add(name)
        named = component_named(component)
        kind = component["type"]
        if kind not in component:
            yield "component_settings_missing", f"The component {named} has no {kind} settings."
        others = [other for other in _COMPONENT_TYPES if other != kind and other in component]
        if others:
            yield (
                "component_settings_invalid",
                f"The component {named} is a {kind}: it cannot have {others[0]} settings.",
            )
        if index > 0 and "region" not in component:
            yield "region_missing", f"The sub {named} has no region of interest."
        text = component.get("text")
        if kind == "text" and text is not None:
            problem = ocr.settings_problem(text["mode"], text.get("pattern"), text.get("extract"))
            if problem is not None:
                yield problem[0], f"The component {named}: {problem[1]}"


def _pins(items: object) -> list[dict[str, Any]]:
    """Pins of the config of a code node in the form `signature` gives them."""
    if not isinstance(items, list):
        return []
    return [
        {"id": item.get("id"), "type": item.get("type")}
        | ({"optional": True} if item.get("optional") else {})
        for item in items
        if isinstance(item, dict)
    ]


def _repeated(items: list[Mapping[str, Any]], what: str, graph: str | None) -> Iterator[Issue]:
    seen: set[str] = set()
    for item in items:
        if item["name"] in seen:
            yield Issue(f"{what}_twice", f"Two {what}s have the name '{item['name']}'.", graph)
        seen.add(item["name"])


def _default(item: Mapping[str, Any], what: str, graph: str | None) -> Iterator[Issue]:
    if "default" in item and not _is_literal(item["default"], item["type"]):
        yield Issue(
            f"{what}_default_invalid",
            f"The default of the {what} '{item['name']}' is not a value of its type, "
            f"{item['type']}.",
            graph,
        )


def _recursion(testcase: Mapping[str, Any]) -> Iterator[Issue]:
    """A function that calls itself, directly or through other functions."""
    calls = {
        name: {
            str(node.get("config", {}).get("function"))
            for node in function["nodes"]
            if node["type"] == _CALL
        }
        for name, function in testcase["functions"].items()
    }
    for name in calls:
        reached: set[str] = set()
        pending = list(calls[name])
        while pending:
            other = pending.pop()
            if other not in reached and other in calls:
                reached.add(other)
                pending += calls[other]
        if name in reached:
            yield Issue(
                "recursion", "The function calls itself, directly or through another one.", name
            )


class _Graph:
    """One event graph or function, with what the checks look up."""

    def __init__(
        self,
        testcase: Mapping[str, Any],
        descriptors: Mapping[str, Mapping[str, Any]],
        name: str,
        body: Mapping[str, Any],
        function: Mapping[str, Any] | None,
    ) -> None:
        self._testcase = testcase
        self._descriptors = descriptors
        self._name = name
        self._body = body
        self._function = function
        self._nodes: dict[str, Mapping[str, Any]] = {}
        for node in body["nodes"]:
            self._nodes.setdefault(node["id"], node)
        # (node, True for an output, pin id) -> the pin.
        self._pins: dict[tuple[str, bool, str], NodePin] = {}
        # The same pins by node, and the data edges at each node: a check of one node must
        # not read the whole graph, or a large graph takes minutes.
        self._pins_of: dict[str, dict[tuple[bool, str], NodePin]] = {}
        for node in self._nodes.values():
            descriptor = descriptors.get(node["type"])
            if descriptor is not None:
                own = self._pins_of.setdefault(node["id"], {})
                for pin in pins_of(node, descriptor, testcase=testcase, function=function):
                    own[pin.side.endswith("output"), pin.id] = pin
                    self._pins[node["id"], pin.side.endswith("output"), pin.id] = pin
        self._data_edges = [edge for edge in body["edges"] if edge["kind"] == "data"]
        self._data_edges_at: dict[str, list[Mapping[str, Any]]] = {}
        for edge in self._data_edges:
            # An edge from a node to itself is listed once.
            for node_id in dict.fromkeys((edge["from"][0], edge["to"][0])):
                self._data_edges_at.setdefault(node_id, []).append(edge)

    def _issue(
        self, code: str, message: str, node: str | None = None, pin: str | None = None
    ) -> Issue:
        return Issue(code, message, self._name, node, pin)

    def issues(self) -> Iterator[Issue]:
        yield from self._structure()
        for node in self._body["nodes"]:
            descriptor = self._descriptors.get(node["type"])
            if descriptor is None:
                yield self._issue(
                    "node_type_unknown",
                    f"This program does not know the node type '{node['type']}'.",
                    node["id"],
                )
            else:
                yield from self._node(node, descriptor)
        yield from self._edges()
        yield from self._pure_circles()

    # The graph as a whole --------------------------------------------------------------------

    def _structure(self) -> Iterator[Issue]:
        seen: set[str] = set()
        for node in self._body["nodes"]:
            if node["id"] in seen:
                yield self._issue("node_twice", "Two nodes have this id.", node["id"])
            seen.add(node["id"])
        is_function = self._function is not None
        entries = [n for n in self._body["nodes"] if n["type"] == _ENTRIES[is_function]]
        if len(entries) != 1:
            what = "Function entry" if is_function else "Start"
            yield self._issue("entry_not_single", f"The graph needs exactly one {what} node.")
        for node in self._body["nodes"]:
            if node["type"] == _ENTRIES[not is_function]:
                yield self._issue(
                    "entry_misplaced",
                    "This entry node belongs to the other kind of graph.",
                    node["id"],
                )
            if node["type"] == "flow.return" and not is_function:
                yield self._issue(
                    "return_in_event_graph", "A Return node works only in a function.", node["id"]
                )
        grouped: set[str] = set()
        for group in self._body.get("groups", []):
            for node_id in group["nodes"]:
                if node_id not in self._nodes:
                    yield self._issue(
                        "group_node_unknown",
                        f"The group '{group['name']}' names a node that is not in the graph.",
                        node_id,
                    )
                elif node_id in grouped:
                    yield self._issue("node_in_two_groups", "The node is in two groups.", node_id)
                grouped.add(node_id)
        parents = {group["id"]: group.get("parent") for group in self._body.get("groups", [])}
        known: set[str] = set()
        for group in self._body.get("groups", []):
            if group["id"] in known:
                yield self._issue("group_twice", f"Two groups have the id '{group['id']}'.")
            known.add(group["id"])
            parent = group.get("parent")
            if parent is not None and parent not in parents:
                yield self._issue(
                    "group_parent_unknown",
                    f"The group '{group['name']}' lies in a group that is not in the graph.",
                )
            around: set[str] = set()
            while parent is not None and parent not in around:
                around.add(parent)
                parent = parents.get(parent)
            if group["id"] in around:
                yield self._issue(
                    "group_in_itself",
                    f"The group '{group['name']}' lies in itself, directly or through another "
                    "group.",
                )

    # Nodes -----------------------------------------------------------------------------------

    def _node(self, node: Mapping[str, Any], descriptor: Mapping[str, Any]) -> Iterator[Issue]:
        node_id = node["id"]
        if node.get("version", 1) != descriptor["version"]:
            yield self._issue(
                "node_version_unknown",
                "The node was saved with a version of its type that this program does not have.",
                node_id,
            )
        schema = descriptor.get("config_schema")
        config_valid = True
        if schema is not None:
            config = node.get("config", {})
            incomplete = False
            for error in Draft202012Validator(schema).iter_errors(config):
                config_valid = False
                if error.validator == "required" and not error.absolute_path:
                    # One error for each missing setting: they are named together below.
                    incomplete = True
                    continue
                where = "/".join(str(step) for step in error.absolute_path)
                if _has_no_components(node, where, error.validator):
                    yield self._issue("config_invalid", _NO_COMPONENTS, node_id)
                    continue
                subject = f"The setting '{where}'" if where else _ALL_SETTINGS
                yield self._issue("config_invalid", f"{subject} {spec.wrong(error)}.", node_id)
            if incomplete and _has_no_components(node, "components", "minItems"):
                yield self._issue("config_invalid", _NO_COMPONENTS, node_id)
            elif incomplete:
                missing = ", ".join(name for name in schema["required"] if name not in config)
                yield self._issue(
                    "config_invalid",
                    f"The node has no value for its settings: {missing}. Give them in the "
                    "properties of the node.",
                    node_id,
                )
            else:
                yield from self._named_in_config(node_id, config, descriptor)
        if node["type"] == _VISION_OBJECT and config_valid:
            for code, message in _vision_object(node["config"]):
                yield self._issue(code, message, node_id)
        yield from self._dynamic_pins(node, descriptor)
        outputs = (descriptor.get("exec") or {}).get("outputs", [])
        if node.get("on_failure") == "continue" and not set(_NORMAL_OUTPUTS) & set(outputs):
            yield self._issue(
                "continue_without_output",
                "The node cannot continue after a failure: it has no output to go on from.",
                node_id,
            )
        if node["type"] == _CALL:
            name = node.get("config", {}).get("function")
            if name not in self._testcase["functions"]:
                yield self._issue(
                    "function_unknown", "The node calls a function that does not exist.", node_id
                )
        yield from self._inputs(node, descriptor)

    def _named_in_config(
        self, node_id: str, config: Mapping[str, Any], descriptor: Mapping[str, Any]
    ) -> Iterator[Issue]:
        """The variable or the parameter that the settings of a node name must exist: Get
        variable, Set variable and Get parameter take their type from it."""
        for binding in descriptor.get("type_bindings", {}).values():
            name = config.get(binding["config"])
            if not isinstance(name, str):
                continue
            if binding["from"] == "variable" and self._variable_type(name) is None:
                yield self._issue("variable_unknown", f"There is no variable '{name}'.", node_id)
            elif (
                binding["from"] == "parameter"
                and _type_of(self._testcase["parameters"], name) is None
            ):
                yield self._issue("parameter_unknown", f"There is no parameter '{name}'.", node_id)

    def _dynamic_pins(
        self, node: Mapping[str, Any], descriptor: Mapping[str, Any]
    ) -> Iterator[Issue]:
        """A pin that a rule gives must have a valid id that no other pin of its side has:
        `pins_of` leaves such a pin out, so the lists differ."""
        if not descriptor.get("dynamic_pins"):
            return
        # The same rules with ids that cannot clash tell how many pins there should be.
        wanted = pins_of(
            _indexed(node, descriptor), descriptor, testcase=self._testcase, function=self._function
        )
        found = pins_of(node, descriptor, testcase=self._testcase, function=self._function)
        if len(found) != len(wanted):
            yield self._issue(
                "pin_id_invalid",
                "The settings of the node make pins that cannot exist: two of them have the "
                "same name, or a name has other characters than letters, digits and "
                "underscores. Change the names in the properties of the node.",
                node["id"],
            )

    def _inputs(self, node: Mapping[str, Any], descriptor: Mapping[str, Any]) -> Iterator[Issue]:
        node_id = node["id"]
        listed = {pin["id"]: pin for pin in descriptor.get("data_inputs", [])}
        fed = {
            edge["to"][1]
            for edge in self._data_edges_at.get(node_id, ())
            if edge["to"][0] == node_id
        }
        sources: Mapping[str, Mapping[str, Any]] = node.get("inputs", {})
        rules = descriptor.get("dynamic_pins", [])
        from_template = any(rule["from"] == "template_names" for rule in rules)
        # Pin definitions in the config can say that their input is optional.
        optional: set[object] = set()
        for rule in rules:
            items = node.get("config", {}).get(rule.get("config", ""))
            if rule["from"] == "config_pins" and rule["as"] == "data_inputs":
                optional |= {
                    item.get("id")
                    for item in (items if isinstance(items, list) else [])
                    if isinstance(item, dict) and item.get("optional") is True
                }
        for pin_id, source in sources.items():
            pin = self._pins.get((node_id, False, pin_id))
            if pin is None or pin.type is None:
                yield self._issue(
                    "input_unknown",
                    f"The node has a value for an input '{pin_id}', which its type does not "
                    "have: the value is never read.",
                    node_id,
                    pin_id,
                )
                continue
            yield from self._source(node_id, pin, source)
        for (is_output, pin_id), pin in self._pins_of.get(node_id, {}).items():
            if is_output or pin.type is None:
                continue
            declared = listed.get(pin_id, {})
            if pin_id in fed or pin_id in sources:
                continue
            if "default" in declared or declared.get("optional") or pin_id in optional:
                continue
            if pin_id not in listed and from_template:
                # A place of a template without a value stays in the text as it is written.
                continue
            yield self._issue("input_missing", _input_missing(pin), node_id, pin_id)

    def _source(self, node_id: str, pin: NodePin, source: Mapping[str, Any]) -> Iterator[Issue]:
        if "value" in source:
            wanted = self._resolved(node_id, pin.type or "", set())
            limits = self._limits(node_id, wanted)
            # A free type variable takes every value, unless the descriptor limits it.
            if not is_type_variable(wanted[1]) or limits is not None:
                allowed = [format_type(*one) for one in _concrete(wanted, limits)]
                if not any(_is_literal(source["value"], one) for one in allowed):
                    yield self._issue(
                        "literal_invalid",
                        f"The value of the input '{pin.id}' is not of its type, "
                        f"{' or '.join(allowed)}.",
                        node_id,
                        pin.id,
                    )
        elif "param" in source:
            kind = _type_of(self._testcase["parameters"], source["param"])
            if kind is None:
                yield self._issue(
                    "parameter_unknown",
                    f"There is no parameter '{source['param']}'.",
                    node_id,
                    pin.id,
                )
            else:
                yield from self._source_type(node_id, pin, kind)
        elif "var" in source:
            kind = self._variable_type(source["var"])
            if kind is None:
                yield self._issue(
                    "variable_unknown", f"There is no variable '{source['var']}'.", node_id, pin.id
                )
            else:
                yield from self._source_type(node_id, pin, kind)
        elif "expr" in source:
            # A template gives a text, or a secret when one of its names is a secret.
            result = "string"
            for name in dict.fromkeys(found[1] for found in TEMPLATE_NAME.finditer(source["expr"])):
                kind = self._variable_type(name) or _type_of(self._testcase["parameters"], name)
                if kind is None:
                    yield self._issue(
                        "name_unknown",
                        f"The template names '{name}', which is not a variable or a parameter.",
                        node_id,
                        pin.id,
                    )
                elif kind == "secret":
                    result = "secret"
            yield from self._source_type(node_id, pin, result)

    def _source_type(self, node_id: str, pin: NodePin, kind: str) -> Iterator[Issue]:
        """A parameter, a variable or a template must fit the input that reads it."""
        given = parse_type(kind)
        wanted = self._resolved(node_id, pin.type or "", set())
        limits = self._limits(node_id, wanted)
        if not _fits(given, None, wanted, limits):
            message = _mismatch(given, None, wanted, limits)
            yield self._issue("input_type_mismatch", message, node_id, pin.id)

    def _variable_type(self, name: str) -> str | None:
        # A variable of the function hides one of the test case with the same name.
        local = (self._function or {}).get("variables", [])
        return _type_of(local, name) or _type_of(self._testcase["variables"], name)

    # Edges -----------------------------------------------------------------------------------

    def _edges(self) -> Iterator[Issue]:
        taken: set[tuple[str, str, str]] = set()
        for edge in self._body["edges"]:
            (from_node, from_pin), (to_node, to_pin) = edge["from"], edge["to"]
            source = self._pins.get((from_node, True, from_pin))
            target = self._pins.get((to_node, False, to_pin))
            if source is None or target is None:
                missing_node = from_node if source is None else to_node
                if (
                    missing_node in self._nodes
                    and self._nodes[missing_node]["type"] not in self._descriptors
                ):
                    # The node type is unknown: that is already reported.
                    continue
                missing_pin = from_pin if source is None else to_pin
                yield self._issue(
                    "edge_pin_unknown",
                    f"An edge is connected to the pin '{missing_pin}' of the node "
                    f"'{missing_node}', and the graph has no such node or pin: delete the edge "
                    "and draw it again.",
                    missing_node,
                    missing_pin,
                )
                continue
            is_exec = edge["kind"] == "exec"
            if (source.type is None) != is_exec or (target.type is None) != is_exec:
                yield self._issue(
                    "edge_kind_mismatch",
                    "An execution pin connects only to an execution pin, "
                    "and a data pin only to a data pin.",
                    to_node,
                    to_pin,
                )
                continue
            end = (
                (edge["kind"], from_node, from_pin) if is_exec else (edge["kind"], to_node, to_pin)
            )
            if end in taken:
                yield self._issue(
                    "pin_full",
                    "An execution output can have only one edge."
                    if is_exec
                    else "A data input can have only one source.",
                    end[1],
                    end[2],
                )
            taken.add(end)
            if not is_exec:
                yield from self._types(from_node, source, to_node, target)

    def _types(
        self, from_node: str, source: NodePin, to_node: str, target: NodePin
    ) -> Iterator[Issue]:
        given = self._resolved(from_node, source.type or "", set())
        wanted = self._resolved(to_node, target.type or "", set())
        given_limits = self._limits(from_node, given)
        wanted_limits = self._limits(to_node, wanted)
        if not _fits(given, given_limits, wanted, wanted_limits):
            message = _mismatch(given, given_limits, wanted, wanted_limits)
            yield self._issue("edge_type_mismatch", message, to_node, target.id)

    def _limits(self, node_id: str, kind: _Type) -> list[str] | None:
        if not is_type_variable(kind[1]):
            return None
        descriptor = self._descriptors.get(self._nodes[node_id]["type"], {})
        limits: list[str] | None = descriptor.get("type_variables", {}).get(kind[1])
        return limits

    def _resolved(self, node_id: str, pin_type: str, visiting: set[str]) -> _Type:
        """The type of a pin, with its type variable replaced by what the edges of the node
        decide, when they decide it."""
        container, element = parse_type(pin_type)
        if not is_type_variable(element):
            return container, element
        bound = self._bound(node_id, element, visiting)
        if bound is None:
            return container, element
        if container is None:
            return bound
        return (container, bound[1]) if bound[0] is None else (container, element)

    def _bound(self, node_id: str, variable: str, visiting: set[str]) -> _Type | None:
        """What the data edges of a node say about one of its type variables."""
        if node_id in visiting:
            return None
        visiting.add(node_id)
        for edge in self._data_edges_at.get(node_id, ()):
            for here, there, here_is_output in (
                (edge["to"], edge["from"], False),
                (edge["from"], edge["to"], True),
            ):
                if here[0] != node_id:
                    continue
                own = self._pins.get((node_id, here_is_output, here[1]))
                other = self._pins.get((there[0], not here_is_output, there[1]))
                if own is None or own.type is None or other is None or other.type is None:
                    continue
                own_type = parse_type(own.type)
                if own_type[1] != variable:
                    continue
                other_type = self._resolved(there[0], other.type, visiting)
                if is_type_variable(other_type[1]):
                    continue
                if own_type[0] is None:
                    found = other_type
                elif own_type[0] == other_type[0]:
                    found = None, other_type[1]
                else:
                    continue
                # An edge that gives a type the variable may not take decides nothing: the
                # check of that edge reports it.
                limits = self._limits(node_id, (None, variable))
                if limits is None or found in [parse_type(limit) for limit in limits]:
                    return found
        return None

    # Pure nodes ------------------------------------------------------------------------------

    def _pure_circles(self) -> Iterator[Issue]:
        """Pure nodes that read each other in a circle would never give a value."""
        pure = {
            node_id
            for node_id, node in self._nodes.items()
            if node["type"] in self._descriptors and not self._descriptors[node["type"]].get("exec")
        }
        reads: dict[str, set[str]] = {node_id: set() for node_id in pure}
        for edge in self._data_edges:
            if edge["to"][0] in pure and edge["from"][0] in pure:
                reads[edge["to"][0]].add(edge["from"][0])
        for node_id in sorted(pure):
            reached: set[str] = set()
            pending = list(reads[node_id])
            while pending:
                other = pending.pop()
                if other not in reached:
                    reached.add(other)
                    pending += reads[other]
            if node_id in reached:
                yield self._issue(
                    "data_circle", "The node reads its own result, through its inputs.", node_id
                )


def _indexed(node: Mapping[str, Any], descriptor: Mapping[str, Any]) -> Mapping[str, Any]:
    """The node with the names of its config lists replaced by names that are valid and
    differ, so that every rule of dynamic pins gives all its pins."""
    config = dict(node.get("config", {}))
    rules = descriptor.get("dynamic_pins", [])
    for rule in rules:
        items = config.get(rule.get("config", ""))
        if rule["from"] == "config_items" and isinstance(items, list):
            # What a rule asks of an item (`where`) stays as it is: the rule keeps its items.
            asked = {
                name
                for other in rules
                if other.get("config") == rule["config"]
                for name in other.get("where", {})
            }
            config[rule["config"]] = [
                {name: value if name in asked else f"n{index}" for name, value in item.items()}
                if isinstance(item, dict)
                else f"n{index}"
                for index, item in enumerate(items)
            ]
        elif rule["from"] == "config_pins" and isinstance(items, list):
            config[rule["config"]] = [
                {**item, "id": f"n{index}"} if isinstance(item, dict) else item
                for index, item in enumerate(items)
            ]
    return {**node, "config": config}


def _has_no_components(node: Mapping[str, Any], where: str, rule: object) -> bool:
    """True for a vision object whose list of components is missing or empty."""
    return node["type"] == _VISION_OBJECT and where == "components" and rule == "minItems"


def _input_missing(pin: NodePin) -> str:
    """What to do about an input that has neither a value nor an edge."""
    kind = pin.type or ""
    if parse_type(kind)[1] in _NOT_WRITTEN:
        return (
            f"The input '{pin.id}' has no value, and a value of type {kind} cannot be written "
            "by hand: connect an output, a variable or a parameter of that type to it."
        )
    return (
        f"The input '{pin.id}' has no value: write one in the node, or connect an edge, a "
        "variable or a parameter to it."
    )


def _type_of(items: list[Mapping[str, Any]], name: str) -> str | None:
    """The type that a node reads from a parameter: a file is the path of its copy."""
    kind = next((str(item["type"]) for item in items if item["name"] == name), None)
    return "string" if kind == "file" else kind


def _is_literal(value: object, kind: str) -> bool:
    try:
        convert(value, kind, literal=True)
    except TypeMismatch:
        return False
    return True


def _mismatch(
    given: _Type, given_limits: list[str] | None, wanted: _Type, wanted_limits: list[str] | None
) -> str:
    if given[1] == "secret":
        return "A secret can become text only through the Reveal secret node."
    return (
        f"A value of type {_named(given, given_limits)} cannot go into an input of type "
        f"{_named(wanted, wanted_limits)}."
    )


def _named(kind: _Type, limits: list[str] | None) -> str:
    """A type for a message: a limited type variable is the types it may take."""
    if limits is None:
        return format_type(*kind)
    return " or ".join(format_type(*one) for one in _concrete(kind, limits))


def _concrete(kind: _Type, limits: list[str] | None) -> list[_Type]:
    """The types a pin type can be: itself, or what its free type variable may take."""
    container, element = kind
    if not is_type_variable(element):
        return [kind]
    if limits is not None:
        allowed = [parse_type(limit) for limit in limits]
    else:
        allowed = [(holder, scalar) for holder in ("list", "map", None) for scalar in SCALAR_TYPES]
    if container is None:
        return allowed
    return [(container, scalar) for holder, scalar in allowed if holder is None]


def _fits(
    source: _Type, source_limits: list[str] | None, target: _Type, target_limits: list[str] | None
) -> bool:
    """Whether a value of the source type can go into an input of the target type."""
    return any(
        _fits_concrete(given, wanted)
        for given in _concrete(source, source_limits)
        for wanted in _concrete(target, target_limits)
    )


def _fits_concrete(source: _Type, target: _Type) -> bool:
    if source == target:
        return True
    if source[1] == "secret":
        return False
    if (None, "any") in (source, target):
        return True
    if source[0] == target[0] and "any" in (source[1], target[1]):
        return True
    return (source, target) == ((None, "integer"), (None, "float"))
