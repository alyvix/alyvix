# Alyvix specification

This folder is the contract between the products: the runtime executes a test case, the editor
draws it, the server stores it, the report player replays a run. Each of them reads these files and
none of them has a private copy of the rules.

The folder is inside the Python package of the runtime (`alyvix/spec/`), because the runtime
needs the node descriptors and the schemas when it runs: they are in its wheel, the examples
are not. `alyvix.spec` reads them (`descriptors`, `schemas`, `validator_for`).

## What is here

```text
__init__.py  the reading of the descriptors and of the schemas, for Python programs
schemas/     JSON Schemas (draft 2020-12) of every JSON file inside an Alyvix archive,
             and of the node descriptors
nodes/       the descriptor of every node type, one file for each category
fixtures/    examples: valid test cases and reports, messages of a session, and documents that
             must be refused
archive.md            the archive file: entries, what a reader refuses, how it is written,
                      the two hashes of a test case
session-protocol.md   how a host (editor, server) talks to the runtime process
imgstore.md           the byte layout of the screenshot store (.axs)
```

## Archives and schemas

A test case and a report are ZIP archives with the extension `.alyvix`. The first entry,
`mimetype`, says which of the two it is. [archive.md](archive.md) has the rules of the container;
the schemas describe the JSON files inside it.

```mermaid
flowchart LR
    subgraph tc ["Test case archive: application/vnd.alyvix.testcase+zip"]
        TM["manifest.json"]
        TT["testcase.json"]
        TL["layout.json"]
        TI["assets/screenshots/index.json"]
    end
    subgraph rp ["Report archive: application/vnd.alyvix.report+zip"]
        RM["manifest.json"]
        RR["run.json"]
        RS["spans.jsonl"]
        RF["flow.jsonl"]
        RV["values.jsonl"]
        RL["log.jsonl"]
    end
    SM["manifest.schema.json"]
    ST["testcase.schema.json"]
    SL["layout.schema.json"]
    SI["screenshots-index.schema.json"]
    SR["report.schema.json"]
    SC["common.schema.json"]
    TM -->|"$defs/testcase"| SM
    RM -->|"$defs/report"| SM
    TT -->|"whole file"| ST
    TL -->|"whole file"| SL
    TI -->|"whole file"| SI
    RR -->|"$defs/run"| SR
    RS -->|"each line: $defs/span"| SR
    RF -->|"each line: $defs/step"| SR
    RV -->|"each line: $defs/value"| SR
    RL -->|"each line: $defs/log"| SR
    SM -->|"uses"| SC
    ST -->|"uses"| SC
    SL -->|"uses"| SC
    SI -->|"uses"| SC
    SR -->|"uses"| SC
```

_Which schema checks which file. `common.schema.json` holds the definitions used by more than one
schema: identifiers, hashes, the type system, measure settings and the locator._

A report archive also holds a full copy of the test case under `testcase/`, checked by the test
case schemas.

## The model of a test case

```mermaid
erDiagram
    TESTCASE ||--|| SETTINGS : "has"
    TESTCASE ||--o{ PARAMETER : "inputs of the whole test case"
    TESTCASE ||--o{ VARIABLE : "test case scope"
    TESTCASE ||--|{ GRAPH : "main, fail, exit"
    TESTCASE ||--o{ FUNCTION : "reusable graphs, by id"
    FUNCTION ||--o{ VARIABLE : "function scope"
    FUNCTION ||--o{ PIN_DEFINITION : "typed inputs and outputs"
    GRAPH ||--o{ NODE : "contains"
    GRAPH ||--o{ EDGE : "contains"
    GRAPH ||--o{ GROUP : "contains"
    FUNCTION ||--o{ NODE : "contains"
    FUNCTION ||--o{ EDGE : "contains"
    FUNCTION ||--o{ GROUP : "contains"
    GROUP }o--o{ NODE : "names the nodes that lie in it"
    GROUP |o--o{ GROUP : "parent: a group lies in a group"
    EDGE }o--|| NODE : "from: node id and output pin"
    EDGE }o--|| NODE : "to: node id and input pin"
    NODE ||--o{ INPUT_SOURCE : "inputs, by pin id"
    NODE ||--o| MEASURE_SETTINGS : "measure"
    GROUP ||--o| MEASURE_SETTINGS : "measure"
    GRAPH ||--o| MEASURE_SETTINGS : "measure"
```

_The objects of `testcase.json` and how they refer to each other. An edge names two pins, each as
`[node id, pin id]`. An input that no data edge feeds takes its value from an input source: a
literal, a parameter, a variable or a string template._

## Rules the schemas fix

The schemas are stricter than a general description, so every reader and writer agrees:

- **Unknown properties are refused.** A runtime never reads half of a file: one that does not
  know a property refuses the whole file. Format 1 still gets optional properties while the
  product is in its alpha, so a file that uses a new one needs a runtime that is as new; a
  file without them is read by every build.
- **One name per meaning in a locator.** `name` is the accessible name of a role and the text of
  the text strategies; `value` is the selector of `css`, `xpath` and `frame` and the id of
  `test_id`. The aliases that older files accept (`selector`, `css`, `xpath`) are not part of this
  format.
- **Types are written in one way.** `list<T>` and `map<string,T>` without spaces, one level deep.
- **A secret parameter has no default.** The value of a secret is never in a file. In a report it
  is the string `***`.
- **A file parameter has no default.** Its type is `file`, and it is not a type of the type
  system: the file is given when the run starts, the run keeps a copy, and a node reads the
  parameter as a `string`, the path of that copy. In a report it is the name of the file.
- **`inputs` and `config` of a node.** `inputs` are data pins that no edge feeds. `config` holds
  fixed settings that are not pins. This schema checks only their shape; the descriptor of the node
  type says which names and types are allowed.
- **A function declares its inputs and outputs** on the function object. Its entry and return nodes
  show them as pins.
- **A group can lie in another group** of the same graph: its `parent` names it. The `nodes` of a
  group are those that lie in the group itself, not those of the groups inside it, so a node is in
  the `nodes` of one group at most.
- **No name in the archive.** The name of a test case is its file name; `run.json` stores the name
  the test case had during that run.
- **Span ids** are whole numbers from 1, in creation order inside one run. A span that did not run
  (`not_executed`) has no times; every other span has all of them.

What the schemas cannot check is checked by the graph validation of the runtime: that an edge names
pins that exist and have compatible types, that the `parent` of a group is a group of its graph and
no group lies in itself, that a `screenshot_id` exists in the index, that the
manifest hashes and capabilities match the content.

## Node descriptors

A node of a test case names its type (`web.click`). The descriptor of that type, in `nodes/`, says
everything a program must know about it: title and description, execution pins, data inputs and
outputs with their types, defaults and editors, the capabilities it needs, and whether it can be
measured, wait, or have screenshots.

```mermaid
flowchart LR
    DESC["nodes/*.json: descriptors"]
    PAL["Editor: palette and property panel"]
    VAL["Runtime: graph validation"]
    RUN["Runtime: dispatch to the implementation"]
    CONV["Converter: script to graph"]
    ASSIST["Assistant tools: which nodes exist and what they take"]
    DESC -->|"titles, pins, editors"| PAL
    DESC -->|"pin types, required inputs, config schema"| VAL
    DESC -->|"node type id"| RUN
    DESC -->|"node type id and inputs"| CONV
    DESC -->|"descriptions"| ASSIST
```

_Who reads the descriptors. Because all of them read the same files, a new node type needs a
descriptor and an implementation, and no change to the editor._

| File | Category | Node types |
| --- | --- | --- |
| `nodes/web.json` | Browser actions, assertions, reads, waits, cookies and storage, settings of the context, routes | 89 |
| `nodes/vision.json` | Computer vision and text reading on page pictures | 8 |
| `nodes/flow.json` | Start, functions, branches, loops, failures | 17 |
| `nodes/data.json` | Variables, lists, maps, text, numbers, conversions | 45 |
| `nodes/perf.json` | Custom measures | 5 |
| `nodes/code.json` | Python code and whole scripts | 2 |
| `nodes/util.json` | Log, report outputs, secrets | 3 |

Rules of a descriptor:

- **Execution pins.** `exec` lists them. A node without `exec` is pure. An output called
  `on_failure` means the node can fail and the failure can be handled there.
- **Data inputs.** An input with a `default` may stay empty. An input without one must get a value,
  unless it is `optional`.
- **Type variables.** A pin type can be `T`, `list<T>` or `map<string,T>`: the editor resolves `T`
  from what is connected. `type_variables` limits `T` to some types (numbers for `math.add`;
  `string` or `secret` for the text of `web.type` and `vision.type_keys`, so a secret reaches
  them without becoming text).
  `type_bindings` names a variable that the test case decides instead: the type of the variable or
  of the parameter that the config names, or a type written in the config (`data.literal`). A
  binding that finds nothing leaves the variable free.
- **Pins that depend on the test case** are not listed one by one: `dynamic_pins` holds the rules
  that give them (table below). A program lists the pins of a node in this order: execution
  inputs, execution outputs, data inputs, data outputs; on each side first the pins the descriptor
  lists, then those of its rules, in the order of the rules.
- **`any`** takes and gives every type except `secret`: a secret becomes text only through
  `util.reveal_secret`. It is the type of the pins of the JSON nodes, of `web.evaluate`, of the
  names of `string.format` and of custom code that asks for it.
- **`config_schema`** is the JSON Schema of the `config` object of a node of this type: fixed
  settings that are not pins, such as the name of a variable or the components of a vision object.
- **`version`** is raised when pins or config change; the runtime then keeps a migration.

A rule of `dynamic_pins` says which side gets the pins (`as`) and where they come from (`from`):

| `from` | The pins | Used by |
| --- | --- | --- |
| `config_count` | The config property `config` is a whole number N: one pin for each index from 0 to N - 1, with the id of `id`, where `{index}` is the index | `data.make_list` (`item_0`, ...), `string.concat` (`text_0`, ...), `flow.sequence` (`then_0`, ...) |
| `config_items` | The config property is a list: one pin for each item after the first `skip` items. In `id` and `title`, `{index}` is the position in the list, `{item}` a text item, `{name}` the property `name` of an item that is an object. With `where`, only an item that holds its values gives a pin: an object with every property of `where` at the same value, and a value that is an object is compared in the same way | `data.make_map` (`value_0`, ... with the key as title), `flow.switch` (`case_0`, ...), `vision.object` (`<id>_area` and `<id>_point` of each sub; `<id>_scraped` of each text sub, and `<id>_extracted` of each text sub in the mode `extract`) |
| `config_pins` | The config property is a list of pin definitions (`id`, `type`): the pins are those | `code.python`: the config repeats the signature of the function in `code/<node id>.py` |
| `function_inputs`, `function_outputs` | The inputs or outputs that a function declares: the function whose id is in the config property, or without `config` the function whose graph holds the node | `flow.call_function`, `flow.function_entry`, `flow.return` |
| `template_names` | One pin for each different `${name}` in the literal value of the data input `input`, in the order of their first place; the id of the pin is the name | `string.format` |

A rule that finds nothing gives no pin: a config property that is missing, a function that does
not exist, a template that is not a literal. A rule gives at most 256 pins: the config schemas
allow no larger count or list, and a program that lists pins stops there, so that a count of a
billion in a file costs nothing. A pin whose id is not an identifier after its places are filled
is left out. A `${name}` is a place only when the name is an
identifier; there is no way to escape it. A pin that a rule gives must not have the id of another
pin of the same side: the graph validation refuses such a node.

`code.python` keeps its pins in the config so that the test case alone says which pins the node
has: the editor reads the signature from the Python file without running it, writes it into the
config, and the validation refuses a test case where the two differ.

The signature is the one of the only function of `code/<node id>.py` marked with `@node` (or
`@alyvix.node`). Its first parameter is `ctx`; each other parameter is an input, in order, and
one with a default is `optional`. `*args`, `**kwargs` and `/` are refused. The return
annotation is a dict literal of output names and types (`-> {"total": float}`); no annotation,
`-> None` or `-> {}` gives no outputs. An annotation is one of:

| Annotation | Type |
| --- | --- |
| none | `any` |
| `str`, `int`, `float`, `bool`, `datetime`, `Any` | `string`, `integer`, `float`, `boolean`, `datetime`, `any` |
| `list`, `dict` | `list<any>`, `map<string,any>` |
| `list[X]`, `dict[str, X]`, where `X` is one of the names above but `list` and `dict` | `list<x>`, `map<string,x>` |
| A text that is a type of the type system: `"secret"`, `"duration"`, `"list<string>"` | that type |

## Fixtures

```text
fixtures/testcases/minimal/           the smallest valid test case: three empty event graphs
fixtures/testcases/portal_login/      the example of the format documentation
fixtures/reports/portal_login_timeout/  a run of portal_login where the first step timed out
fixtures/invalid/cases.json           documents that a schema must refuse, each with the reason
fixtures/archives/                    the archive file of each fixture folder above
fixtures/imgstore/                    screenshot stores: two small ones and a session of 50 pictures
fixtures/pins/                        a test case with every kind of dynamic pin, and the pins of each node
fixtures/golden.json                  what every reader must find in the archives and test cases above
```

A fixture is the content of an archive as a folder, so that a change can be read in a diff. The
report folder holds the test case it ran under `testcase/`, as a report archive does. The
`manifest.json` files hold the true hashes of their folder, and `fixtures/archives/` holds the
archive that the writer makes from each folder ([archive.md](archive.md), "Fixtures").

The screenshot stores of the fixtures were written by the codec: `definition.axs` of
`portal_login`, which `assets/screenshots/index.json` names, and `screenshots/run.axs` of the
report, whose failed span names frame 0. Both hold one picture of 1280 × 800 pixels.
`fixtures/imgstore/` holds stores on their own ([imgstore.md](imgstore.md), "Examples").

`fixtures/pins/testcase.json` is a `testcase.json` alone, with a node for every rule of
`dynamic_pins` and every kind of `type_bindings`, also where a rule finds nothing.
`fixtures/pins/expected.json` lists the pins of each of its nodes, written by hand from the rules
above. Every program that lists the pins of a node is tested against it.

`fixtures/golden.json` makes the readers of the three languages agree. For each archive of
`fixtures/archives/` it holds the kind, the entries and the manifests, whose hashes are those of
the content; for each test case archive, the nodes of each graph with their pins (written as in
`fixtures/pins/expected.json`) and the number of edges. The Python readers write it, and each
reader is tested against it on the part it implements: the crate `alyvix-format` on the
archives, the model of the editor on the graphs and pins of `testcases/`. After a wanted change
of a fixture or of a reader, write it again and read the difference before committing it:

```sh
ALYVIX_UPDATE_FIXTURES=1 python -m pytest tests/test_spec_golden.py
```

## Checking

```sh
pytest tests/test_spec_fixtures.py tests/test_spec_nodes.py tests/test_spec_archives.py tests/test_spec_pins.py tests/test_spec_golden.py
cargo test --manifest-path native/Cargo.toml -p alyvix-format
```

The first test checks that every schema is a valid schema, that every fixture is accepted, and that
every document of `invalid/cases.json` is refused. The second checks that the descriptors follow
their schema, that the catalog of the first release is complete, and that the nodes of the fixtures
use only pins and settings their descriptor has. The third opens the archive files with the ZIP
reader of Python. The fourth checks the two documents of `fixtures/pins/`. The fifth checks that
`golden.json` holds what the Python readers find. The tests of the crate check the hashes of the
fixtures, the bytes of the archive files, the facts of `golden.json`, and that hostile archives
are refused.
