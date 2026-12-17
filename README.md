# Alyvix runtime

Alyvix monitors and automates web applications and measures how long each step takes. A test case
is a graph of nodes (browser actions, computer vision and text reading on page pictures, flow
control, custom Python code). This repository holds the runtime that executes test cases, its
native code, and the specification of the file formats.

The Python distribution is called `alyvix-alpha` and is imported as `alyvix`. It is a new product
line: it does not replace Alyvix 4 and must be installed in its own environment.

> **Status:** early development. The repository builds, installs and runs its command line; the
> packages and crates below are added step by step.

## Architecture

```mermaid
flowchart TB
    subgraph python ["Python package: alyvix"]
        CLI["alyvix.cli: the alyvix command"]
        INIT["alyvix: public names, version"]
        TESTCASE["alyvix.testcase: load, save, migrate"]
        FLOW["alyvix.flow: program, values, interpreter"]
        NODES["alyvix.nodes: implementations of the node types"]
        PERF["alyvix.perf: span recorder, measures for code"]
        REPORT["alyvix.report: write and read report files"]
        WEB["alyvix.web: browser session, actions, locators, browser binaries, functions for code"]
        CV["alyvix.cv: searches on page pictures, objects, coordinates, functions for code"]
        OCR["alyvix.ocr: the text logic of Alyvix 4, language data"]
        NATIVE["alyvix._native: extension module"]
    end
    subgraph rust ["Cargo workspace: native/"]
        PY["alyvix-py: PyO3 bindings"]
        FORMAT["alyvix-format: test case and report archives"]
        IMGSTORE["alyvix-imgstore: screenshot store codec"]
        VISION["alyvix-vision: safe vision API, objects of a main and its subs"]
        VISIONSYS["alyvix-vision-sys: C++ kernels over OpenCV and Tesseract"]
    end
    SERVER["Alyvix server (other repository)"]
    LIBRARY["Browser library (Playwright) and its browsers"]
    CLI -->|"reads the version"| INIT
    CLI -->|"browsers.install"| WEB
    NODES -->|"WebSession, actions"| WEB
    WEB -->|"NodeFailure, NodeTimeout, the code node that runs"| FLOW
    WEB -->|"SpanRecorder: a detail span for each call of the code"| PERF
    WEB -->|"starts the browser, runs the actions"| LIBRARY
    INIT -->|"imports"| NATIVE
    TESTCASE -->|"Archive: read, seal, to_bytes"| NATIVE
    FLOW -->|"JSON types of testcase.json"| TESTCASE
    NODES -->|"NodeContext, NodeFailure"| FLOW
    NODES -->|"SpanRecorder: measures, outputs"| PERF
    PERF -->|"Observer, Position, Program, the code node that runs"| FLOW
    CLI -->|"report show: read"| REPORT
    CLI -->|"report push, run --server: HTTPS POST of the report file"| SERVER
    REPORT -->|"spans, values, log lines of the run"| PERF
    REPORT -->|"put_documents, replace_file"| TESTCASE
    REPORT -->|"new_id, Archive.new_report, seal, to_bytes"| NATIVE
    PY -->|"is compiled into"| NATIVE
    PY -->|"Archive, ArchiveError"| FORMAT
    PY -->|"Picture, StoreWriter, Store, StoreError"| IMGSTORE
    PY -->|"Screenshot, searches, Language, read_words, find_object, auto_contour"| VISION
    NODES -->|"the vision nodes: searches, page pictures, clicks"| CV
    CV -->|"page_picture, click_at, move_to, drag, type_keys, the template files"| WEB
    CV -->|"what a text sub means: patterns, numbers, dates"| OCR
    CV -->|"Screenshot, ImageSearch, RectangleSearch, find_object, read_words"| NATIVE
    FLOW -->|"settings_problem: the text settings of a vision.object"| OCR
    VISION -->|"calls the kernels through the C interface"| VISIONSYS
    SERVER -.->|"Git dependency, pinned revision"| FORMAT
    SERVER -.->|"Git dependency, pinned revision"| IMGSTORE
```

*The parts that exist today and how they depend on each other. A dotted arrow is a dependency that
is planned and not written yet. The graph interpreter is Python; heavy work (archives, screenshot
encoding, vision and text reading) is Rust, reached through the single extension module
`alyvix._native`, which releases the GIL during the long calls. The two format crates have no
Python dependency because the server uses them too. `alyvix-vision` is the safe interface over the
kernels of `alyvix-vision-sys`, and the bindings of `alyvix-py` (`vision.rs`) give it to Python;
[docs/native-build.md](docs/native-build.md) says how they are built. What a text means
(patterns, numbers, dates, maps) stays Python, in `alyvix.ocr`, as it is in Alyvix 4.*

```mermaid
flowchart LR
    FILE["File: name.alyvix"]
    subgraph testcase ["alyvix.testcase"]
        LOAD["load"]
        MIGRATE["migrations.migrate: format chain, node chains"]
        TC["Testcase: archive, logic, layout, manifest"]
        SAVE["save"]
    end
    ARCHIVE["alyvix._native.Archive"]
    FILE -->|"bytes, at most Archive.MAX_BYTES"| LOAD
    LOAD -->|"Archive.read: refuses hostile and newer files"| ARCHIVE
    LOAD -->|"testcase.json and layout.json as JSON objects"| MIGRATE
    MIGRATE -->|"documents of the current format"| TC
    TC -->|"changed documents"| SAVE
    SAVE -->|"insert, seal, to_bytes"| ARCHIVE
    SAVE -->|"temporary file in the same folder, then replace"| FILE
```

*How a test case file is loaded and saved. The native module reads the archive and checks the
format of the manifest first, so a file of a newer format is refused with a message that names
the version. `load` then checks that `testcase.json` and `layout.json` are JSON objects of the
format of the manifest, and the migrations bring an older format and older node versions to the
current ones, in memory. `save` writes a document again only when it changed, so a file that is
loaded and saved keeps its bytes; the native module writes the hashes into the manifest (`seal`).
A failed save leaves the old file as it was.*

```mermaid
flowchart LR
    HOST["Caller: alyvix run, session server"]
    TC["alyvix.testcase.Testcase"]
    REC["alyvix.perf.SpanRecorder"]
    RESULT["alyvix.flow.RunResult"]
    INFO["alyvix.web.WebSession.info"]
    subgraph report ["alyvix.report"]
        ID["new_run_id"]
        WRITE["write"]
        READ["read"]
    end
    ARCHIVE["alyvix._native.Archive"]
    FILE["File: name_YYYYMMDD_HHMMSS_mmm_UTC+hhmm.report.alyvix"]
    SHOW["alyvix.cli.report: report show"]
    HOST -->|"before the run starts"| ID
    ID -->|"run_id, a UUID version 7"| HOST
    HOST -->|"run_id, name, trigger, arguments, secret names, folder"| WRITE
    TC -->|"archive, logic, layout"| WRITE
    REC -->|"spans, flow, values, logs, exit, state, started_at"| WRITE
    RESULT -->|"error_code, error_message"| WRITE
    INFO -->|"browser of run.json"| WRITE
    WRITE -->|"new_report: copy under testcase/, then run.json and the .jsonl entries, seal"| ARCHIVE
    WRITE -->|"to_bytes, temporary file, then replace"| FILE
    FILE -->|"bytes, at most Archive.MAX_BYTES"| READ
    READ -->|"Archive.read, then run.json and every .jsonl line against report.schema.json"| SHOW
```

*How a report is made and read back. The caller makes the run identifier before the run starts,
so a host can be told it at once, and gives it to `write` after the run. `write` builds
`run.json` (a secret argument is `***`; the recorder already wrote secret outputs as `***` and
masked the texts of the secrets in its lines, and the run masked them in its failure),
copies the test case that ran under `testcase/` with the documents it ran with, and lets the
native module write the hashes of that copy into both manifests. The file is written whole or
not at all. `read` trusts nothing in the file: the native module refuses hostile archives, and
the two documents that `report show` uses are checked against their schema.*

```mermaid
flowchart TB
    CALLER["Caller: bytes of a file"]
    subgraph format ["Crate alyvix-format"]
        ARCHIVE["lib.rs: Archive, Kind, Limits, detect"]
        CONTAINER["container.rs: strict ZIP reader, deterministic ZIP writer"]
        PATHS["paths.rs: closed list of entry names"]
        MANIFEST["manifest.rs: manifest.json, format version"]
        HASH["hash.rs: canonical forms, logic and content hash"]
    end
    CALLER -->|"Archive::read, Archive::to_bytes"| ARCHIVE
    ARCHIVE -->|"unpack and pack entries"| CONTAINER
    ARCHIVE -->|"is this name allowed for this kind?"| PATHS
    ARCHIVE -->|"parse and write manifests"| MANIFEST
    ARCHIVE -->|"hashes, verify, seal"| HASH
    MANIFEST -->|"SHA-256 values"| HASH
```

*The modules of `alyvix-format`. The crate works on bytes in memory and opens no file. The reader
refuses everything that is not exactly an Alyvix archive (names outside the known list, links,
entries that unpack to more than they declare); the writer gives the same bytes for the same
content. The rules are in [alyvix/spec/archive.md](alyvix/spec/archive.md).*

```mermaid
flowchart TB
    CALLER["Caller: pictures as RGB pixels, bytes of a store"]
    subgraph imgstore ["Crate alyvix-imgstore"]
        LIB["lib.rs: Picture, StoreWriter, Store"]
        DELTA["delta.rs: changed tiles, patches"]
        LAYOUT["layout.rs: header, frame table, patch list, rules"]
        CODEC["codec.rs: one image file to and from pixels"]
    end
    WEBP["webp crate (libwebp): writes WebP"]
    IMAGEWEBP["image-webp crate: reads WebP"]
    PNG["png crate: reads and writes PNG"]
    CALLER -->|"StoreWriter::push, push_frame, finish"| LIB
    CALLER -->|"Store::open, rebuild, pictures"| LIB
    LIB -->|"which tiles differ from the previous picture?"| DELTA
    LIB -->|"read and write the table and the patch lists"| LAYOUT
    LIB -->|"encode, then decode again to check"| CODEC
    CODEC -->|"pixels given by the caller"| WEBP
    CODEC -->|"bytes of a store, not trusted"| IMAGEWEBP
    CODEC -->|"both directions"| PNG
```

*The modules of `alyvix-imgstore`. A picture is stored whole (key frame) or as the rectangles
that differ from the previous picture (delta frame), and is always rebuilt exactly: the writer
decodes what it wrote and compares the pixels, the reader checks a hash of the pixels. A frame
that is encoded already (a server keeps each frame in a row of its database) goes back into a
store as it is with `push_frame`, at the cost of a copy. WebP files
are written by libwebp, which gives the smallest files, and read by a decoder written in Rust,
because the bytes of a store can come from anywhere. The rules are in
[alyvix/spec/imgstore.md](alyvix/spec/imgstore.md).*

```mermaid
flowchart TB
    CALLER["Caller: testcase.json, node descriptors, arguments, secrets"]
    subgraph flow ["alyvix.flow"]
        PROGRAM["program.py: compile_testcase, Program, Graph, Node"]
        INTERPRETER["interpreter.py: Interpreter, NodeContext, Observer"]
        VALUES["values.py: convert, to_text, render, Secret, masker"]
        POSTDOM["postdominators.py: postdominators, exec_outputs"]
        VALIDATION["validation.py: check, validate, capabilities, Issue"]
        PINS["pins.py: pins_of, parse_type"]
        CODE["code.py: parse, signature, measures_in, running"]
        ERRORS["errors.py: NodeFailure, NodeTimeout, ProgramError, signals"]
    end
    subgraph nodes ["alyvix.nodes"]
        BUILTIN["builtin: implementations by node type id"]
        CODENODES["code.py: code.python, code.script, CodeFiles"]
        FLOWNODES["flow.py: start, functions, branches, loops, try, fail, delay"]
        DATANODES["data.py: variables, parameters, literals, lists, maps, JSON, time, random"]
        NUMBERNODES["numbers.py: math, compare, logic"]
        TEXTNODES["text.py: string, convert"]
        UTILNODES["util.py: log, set output, reveal secret"]
        PERFNODES["perf.py: custom measures, get measure, assert"]
    end
    OBSERVER["Observer of the caller: measures, debugger, log"]
    CALLER -->|"check, before the test case is compiled"| VALIDATION
    CALLER -->|"compile_testcase"| PROGRAM
    CALLER -->|"builtin"| BUILTIN
    CALLER -->|"Interpreter.run, request_stop, request_break"| INTERPRETER
    BUILTIN -->|"collects NODES"| FLOWNODES
    BUILTIN -->|"collects NODES"| DATANODES
    BUILTIN -->|"collects NODES"| NUMBERNODES
    BUILTIN -->|"collects NODES"| TEXTNODES
    BUILTIN -->|"collects NODES"| UTILNODES
    BUILTIN -->|"collects NODES"| PERFNODES
    BUILTIN -->|"collects NODES"| CODENODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| CODENODES
    CODENODES -->|"reads the files once a run, marks the node whose code runs"| CODE
    VALIDATION -->|"code files: syntax, signature against the pins of the node"| CODE
    INTERPRETER -->|"nodes by id, edges by pin"| PROGRAM
    INTERPRETER -->|"calls the implementation with a NodeContext"| FLOWNODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| DATANODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| NUMBERNODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| TEXTNODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| UTILNODES
    INTERPRETER -->|"calls the implementation with a NodeContext"| PERFNODES
    TEXTNODES -->|"to_text, render"| VALUES
    INTERPRETER -->|"type checks, templates"| VALUES
    INTERPRETER -->|"what certainly follows a node, once for each graph"| POSTDOM
    POSTDOM -->|"nodes and execution edges of a graph"| PROGRAM
    POSTDOM -->|"execution outputs of a node"| PINS
    VALIDATION -->|"pins of every node"| PINS
    VALIDATION -->|"literals and defaults against their types"| VALUES
    PROGRAM -->|"defaults of variables and parameters"| VALUES
    FLOWNODES -->|"raise NodeFailure, BreakLoop, Return"| ERRORS
    INTERPRETER -->|"start and end of the run, of a graph, of a node; not_executed, variable_changed, log"| OBSERVER
```

*The interpreter. `compile_testcase` turns `testcase.json` into nodes by id and edges by pin, and
goes through the reroute nodes. The interpreter follows the execution edges; for each node it
calls the implementation registered for the node type, with a `NodeContext` that reads the
inputs (edge, literal, parameter, variable, template, default of the descriptor), sets the
outputs, runs the nodes after an execution output (loops, sequences) and calls functions. A
node without execution pins is pure: it is computed when a node reads it, once for each
execution of that node. The interpreter knows nothing about measures or debugging: it tells an
`Observer` when the run, an event graph and a node start and end. What the observer gives back
when a node ends becomes outputs of the node: this is how a measured node gets its `measure`
output.*

*Before a test case runs, `check` validates `testcase.json` against its schema and then calls
`validate`, which checks what the schema cannot say: node types and versions, the config of
each node against the schema of its descriptor, pins, edges and their types, required inputs,
literals, names of variables and parameters, recursion. Given the code files of the test
case, it also checks that each code node has its file, that the file can be compiled and, for
`code.python`, that the pins of the node are those of the signature of its function. Every
problem is an `Issue` with a stable code, its place (graph, node, pin) and a message for the
user. A message names the input or the setting it is about, says what is wrong with it and,
where there is one way to put it right, what to do; `spec.wrong` turns what the schema
refused into such a sentence. `pins.py` lists the pins of a node from its descriptor and the rules of dynamic pins;
the editor has the same rules, and both are tested against `alyvix/spec/fixtures/pins`.*

```mermaid
flowchart TB
    RUN(["Interpreter.run"])
    MAIN["Event graph main"]
    FAIL["Event graph fail"]
    EXIT["Event graph exit"]
    RESULT(["RunResult: the first failure, or none"])
    RUN -->|"values of the parameters, defaults of the variables"| MAIN
    MAIN -->|"ended without an unhandled failure, or stop requested"| EXIT
    MAIN -->|"unhandled failure, or break requested"| FAIL
    FAIL -->|"always, also after its own failure or a request"| EXIT
    EXIT -->|"always"| RESULT
```

*The order of the event graphs. `exit` always runs. A stop or break request belongs to the event
graph that runs when it arrives: it ends that graph before its next node and ends a wait at
once, and it is void when that graph is already over. A node that fails after the request does
not make the run a failed one: the request is what ended the graph.*

```mermaid
flowchart TB
    RAISED["A node raises NodeFailure, or a pure node it reads does"]
    EDGE{"Edge on its on_failure output?"}
    POLICY{"on_failure is continue, and the node has a then or completed output?"}
    HANDLED["The flow goes on from on_failure"]
    CONTINUE["The flow goes on from then or completed"]
    UP["UnhandledFailure: goes up through loops and sequences"]
    TRY["flow.try: runs on_error, the flow goes on from finally"]
    CALL["The flow.call_function node fails with it: same questions for that node"]
    END["The event graph ends with this failure"]
    RAISED -->|"after_node tells the observer"| EDGE
    EDGE -->|"yes"| HANDLED
    EDGE -->|"no"| POLICY
    POLICY -->|"yes"| CONTINUE
    POLICY -->|"no"| UP
    UP -->|"reaches the body of a flow.try"| TRY
    UP -->|"reaches the top of a function"| CALL
    UP -->|"reaches the top of an event graph"| END
```

*What happens when a node fails. A timeout is a failure too (`NodeTimeout`): of the node that
waited longer than its `timeout_ms`, or than what was left of the budget of its group
(`budget_ms`) or of the function call around it (`timeout_ms` of the call node). An error in the
code of a node that is not a `NodeFailure` becomes the failure `internal_error`: its details go
to the log of the program, never into the message.*

```mermaid
flowchart LR
    BOOM["boom: fails, nothing handles it"]
    BRANCH["branch, a flow.if: reported"]
    YES["yes: not reported"]
    NO["no: not reported"]
    BOTH["both: reported"]
    LOOP["loop, a flow.for_range: reported"]
    BODY["body: not reported"]
    DONE["done: reported"]
    BOOM -->|"then"| BRANCH
    BRANCH -->|"true"| YES
    BRANCH -->|"false"| NO
    YES -->|"then"| BOTH
    NO -->|"then"| BOTH
    BOTH -->|"then"| LOOP
    LOOP -->|"body"| BODY
    BODY -.->|"end of its chain: back to the loop"| LOOP
    LOOP -->|"completed"| DONE
```

*The "not executed" rule on an example. When a graph stops at a node (an unhandled failure, a
stop or break request), the interpreter reports to the observer, with `not_executed`, the nodes
that would certainly have run: those that every way from that node to the end of the graph
goes through (its post-dominators, `postdominators.py`). A node of a branch, of a loop body or
behind a handled failure is not reported. The same is done for each caller of a function that
stopped, up to the caller that handles the failure, and a call that is reported brings the
certain nodes of its function with it. A node inside a loop turn is reported with the key of
that turn. A failure that a `flow.try` handles stops no graph, so it reports nothing.*

```mermaid
flowchart LR
    INTERPRETER["flow.Interpreter"]
    subgraph perf ["alyvix.perf"]
        RECORDER["recorder.py: SpanRecorder, an Observer"]
    end
    PERFNODES["nodes/perf.py: perf.scope_end, perf.get_measure, perf.assert"]
    UTILNODES["nodes/util.py: util.set_output"]
    FACADES["web/facade.py, perf/facade.py: the calls of the code of a code node"]
    CODENODES["nodes/code.py: code.python, code.script"]
    CALLER["Caller: writes the report files"]
    HOST["Host of the run: editor or server, while the run goes on"]
    INTERPRETER -->|"start and end of the run, of a graph, of a node; not_executed, variable_changed, log"| RECORDER
    INTERPRETER -->|"what a node says of itself: node_timed, node_attribute, node_detail"| RECORDER
    RECORDER -->|"the measure of a node that ended, as its measure output"| INTERPRETER
    PERFNODES -->|"end_scope, measure_of, note_status"| RECORDER
    UTILNODES -->|"set_output"| RECORDER
    FACADES -->|"begin_detail, end_detail, mark"| RECORDER
    HOOK["web/library_hook.py: the calls of code on the browser library itself"]
    HOOK -->|"begin_detail, end_detail"| RECORDER
    CODENODES -->|"not_reached: the declared measures the code did not reach"| RECORDER
    RECORDER -->|"spans, values, logs, exit, state"| CALLER
    RECORDER -->|"emit: span.started, span.finished, value.changed, log"| HOST
    RECORDER -->|"masker: each line and event before it is kept or sent"| MASKER["flow.masker"]
```

*The span recorder. It is the observer of the interpreter and makes the lines of the report
files of [alyvix/spec/schemas/report.schema.json](alyvix/spec/schemas/report.schema.json): `spans`, `values`
and `logs`. The nodes that work with measures get it from the interpreter as a service
(`NodeContext.service`). Times come from one monotonic clock and are stored in microseconds from
the start of the run. The recorder gets the texts of the secret parameters of the run: every line
it keeps and every event it sends has `***` in their place, in every member that holds a text
(name, iteration keys, attributes, error message, stored value, log message, the name of a
detail), whatever kind of span or attribute it is. Only the members whose form the schema fixes
(kind, status, identifiers, error code, type, level, source) keep their form. A stored value is
masked before it is cut at its size limit, so a cut cannot leave the start of a secret.*

```mermaid
flowchart TB
    RUN["run: portal_login, failed"]
    MAIN["graph: main, failed"]
    GROUP["group: Login, failed"]
    OPEN["node: open_login, timed_out"]
    FILL["node: fill Password, not_executed"]
    FAIL["graph: fail, ok"]
    EXIT["graph: exit, ok"]
    RUN -->|"holds"| MAIN
    MAIN -->|"holds"| GROUP
    GROUP -->|"holds"| OPEN
    GROUP -->|"holds"| FILL
    RUN -->|"holds"| FAIL
    RUN -->|"holds"| EXIT
```

*The spans of a run that stopped at a timeout, as in the fixture
`alyvix/spec/fixtures/reports/portal_login_timeout`. The rules of the tree:*

- *One `run` span, and a `graph` span for each event graph that ran. A group has a span when
  its measure is enabled, a node when its type is measurable and its measure is not switched
  off. A `flow.call_function` node is a `function_call` span that holds the spans of the
  function. With `children: false` a group or a call is one span without the spans inside.*
- *A span over a limit is `warning` or `critical`. A node without limits takes those of
  `settings.measures`; a graph, a group and a call have only the limits given to them.*
- *A span that holds others is `failed` when something inside failed and nothing handled the
  failure, or when its graph was stopped; else it has the status its own limits give; else the
  worst status inside. A handled failure stays on its span (`attributes.handled`) and does not
  count for the spans around it. A failure of a node with `on_failure: continue` counts: the
  flow goes on and the run ends as `failed`.*
- *The measure of a group or a call is its time on the clock (`wall_clock`) or the sum of the
  spans directly inside it (`sum_of_children`).*
- *A node reported as not executed is a span without times. A group or a call that was not
  reached is `not_executed` too and holds the spans of its nodes.*
- *A `detail` span is a named measure inside a node. A watched request is one: it has only the
  limits it was given, and its status counts for the node as the status of any span inside.*
- *Inside a code node, each call of `alyvix.web` and each `perf.measure` of the code is a span
  of kind `detail` (see "Code nodes" below).*
- *The status of the run span is the exit of the run: `ok`, `warning`, `critical` or `failed`.*
- *The spans are the measures, so a node without a measure has none. The way of the run is
  kept apart, in `flow.jsonl`: one line for each node that the flow reached (a start node, a
  branch, a node inside a group that hides its spans), in the order they began, with its
  time, how it ended, the calls that lead to it and the number of its span when it has one.
  A replay of the run on the graph follows these lines.*

```mermaid
flowchart TB
    NODES["nodes/web.py: the web nodes"]
    WATCH["nodes/perf.py: perf.watch_request"]
    subgraph web ["alyvix.web"]
        ACTIONS["actions.py: one function for each web node"]
        LOCATORS["locators.py: resolve, describe"]
        SESSION["session.py: WebSession, BrowserSettings, Timing"]
        DETAILS["details.py: page, network, watched, Watch"]
        SCRIPT["timing.js: the script added to every page"]
        ERRORS["errors.py: WebFailure, WebTimeout"]
        BROWSERS["browsers.py: data_dir, browsers_dir, installed, install"]
    end
    CLI["cli: alyvix browsers install, installed, check"]
    LIBRARY["Browser library (Playwright)"]
    FOLDER[("Data folder of the user: browsers/")]
    NODES -->|"an action, with the time that is left to the node"| ACTIONS
    ACTIONS -->|"timed: run on the current page and measure"| SESSION
    ACTIONS -->|"resolve: the locator of the test case, in the current page"| LOCATORS
    ACTIONS -->|"requests: the HTTP client of web.request"| SESSION
    ACTIONS -->|"cover: an element that received a secret or a sensitive value"| SESSION
    ACTIONS -->|"screenshot: a picture with the covered elements"| SESSION
    ACTIONS -->|"keep_private: a secret given to the browser outside a field"| SESSION
    ACTIONS -->|"input_file, asset, new_file: the files of the test case and of the run"| SESSION
    ACTIONS -->|"route, unroute: the routes of the context"| SESSION
    ACTIONS -->|"seen: requests, answers and messages since the step before"| SESSION
    WATCH -->|"watch_request: a name, a URL pattern, a method, limits"| ACTIONS
    ACTIONS -->|"watch: kept for the rest of the run"| SESSION
    SESSION -->|"what end() and the request events gave, by detail level"| DETAILS
    LIBRARY -->|"request, requestfinished, requestfailed, response events"| SESSION
    LIBRARY -->|"console and weberror events: the messages of the pages"| SESSION
    LOCATORS -->|"get_by_role, get_by_text, locator, filter, nth, content_frame"| LIBRARY
    SESSION -->|"add_init_script, for every page and frame"| SCRIPT
    SESSION -->|"launch, new_context, page calls"| LIBRARY
    SESSION -->|"raises, with a message for the user"| ERRORS
    SESSION -->|"use_browsers_dir, before the library starts"| BROWSERS
    CLI -->|"install"| BROWSERS
    CLI -->|"check: start, sandboxed, close"| SESSION
    BROWSERS -->|"runs the installer of the library with this Python"| LIBRARY
    LIBRARY -->|"reads and writes the browser binaries"| FOLDER
```

*The web layer. `alyvix.web` is the only package that imports the browser library. A run has
one `WebSession`: one browser and one context. A run of a test case with a node that needs
the browser starts it, with its first page, as the run starts and before the first graph
(`WebSession.warm_up`): the clock of the spans stands still meanwhile, so no measure holds
the start of the browser, and the run span says in `unmeasured_ms` how long its clock stood
still in all. Elsewhere the browser starts when a step first needs a page. A page
that opens (a new tab, a pop-up) becomes the current page. Each web node calls one function of
`actions.py`, which finds its elements with `locators.resolve` (the locator JSON of the test
case: strategies, filters, frames) inside `WebSession.timed`. `timed` also gives the details of
the detail level of the node (`details.py`, from the answer of `timing.js` and from the request
events of the library) and the requests that a `perf.watch_request` named. `web.request` uses
an HTTP client of the session, apart from the browser and its cookies; `web.emulate` changes the
settings of the context, so it works only before the first step in the browser (a context
that was only warmed up is made again). The certificates of the sites are checked, unless
`settings.browser.ignore_certificate_errors` of the test case is `true` (for sites with a
private authority): this holds for the pages and for `web.request`, and the log of the run
says so. An element that
`web.fill` or `web.type` gives a secret, or a value marked `sensitive`, is covered with a box in
every later picture of its page: every picture is taken by `WebSession.screenshot`, and a
covered locator that finds nothing in a new document covers nothing and does not stop the
picture. The browser starts with its sandbox,
and without it only where the sandbox cannot start, which the log of the run says;
`alyvix browsers check` starts it in the same way and says which of the two it was;
`alyvix browsers installed` only looks for the binaries, in less than a second, for a program
that must know whether a download is needed. The browser
binaries are in the data folder of the user (`alyvix-alpha/browsers` under the application data
folder of the platform, or under `ALYVIX_DATA_DIR`), so every environment on the machine shares
them. A Python that brings its browsers with it (the folder `browsers` inside it, as the offline
installer of Alyvix Studio makes it) uses those until the user installs some: `alyvix browsers
install` always writes to the folder of the user, and adds the browsers that were brought.*

Which features of the browser library have a node or a function of `alyvix.web` is in
[docs/browser-library-coverage.md](docs/browser-library-coverage.md): every group has one, and
the table says which node and which function reach it. A few rules hold for all of them:

- **Files.** A node that reads a file (`web.upload_file`, `web.drop`, `web.load_storage_state`,
  `web.route_from_har`) takes a file of the assets of the test case (`assets/files/<name>` in
  the archive, by its name) or a file that a step of the run wrote, by the path that step gave.
  The files that steps write (`web.download`, `web.pdf`, `web.save_storage_state`) are in a
  working folder of the session (`WebSession.new_file`), which goes away when the browser
  closes. A file is a download, then an upload, in the same way on every host. No other path
  of the machine, no `..` and no link that leaves the folder is taken. A file of the machine
  comes in through a **file parameter** (type `file`): the one who starts the run gives its
  path (`files` of the `run` command of a session, `-p NAME=PATH` of `alyvix run`), the run
  copies it into the same working folder before the first node (`Run._copied_files`), and a
  node reads the parameter as the path of the copy. The report names the file, not its path. A network log of
  `web.route_from_har` comes only from the assets, and a log whose answers name files outside
  of it is refused.
- **Secrets.** A secret that a step gives to the browser outside a field (a header, a cookie,
  an item of the storage, the body of a route, the password of the HTTP credentials) is kept
  as a private text of the session (`WebSession.keep_private`): the network log, the trace,
  the lines of the run log and the video check treat it as a secret of the run. The cookies
  and the items of the storage that a node reads are outputs of type `secret`, so the report
  shows `***`; a storage state is given only as a file. `web.insert_text` and the nodes that
  take a script have inputs of type `string`, and `web.insert_text` refuses a secret given
  from code. The password of `settings.browser.http_credentials` is never written in the test
  case: the setting names a secret parameter (`password_parameter`), and the check of the test
  case says so when the parameter is not a secret.
- **Messages of the pages.** The console messages and the errors of the scripts of the pages
  are kept for `web.wait_for_message`. They go into the log of the run only when
  `settings.browser.log_page_messages` is `true`: at most 200 lines, each cut at 500
  characters, with the private texts masked.
- **Settings of the context.** `web.set_geolocation`, `web.set_permissions`, `web.set_offline`,
  `web.set_headers`, `web.emulate_media`, `web.clock`, `web.handle_overlay` and the route nodes
  change the context at once and have no measure, as `web.set_viewport` and `web.dialog`. The
  user agent and the HTTP credentials are fixed when the context is made: they are settings of
  the test case, or inputs of `web.emulate`.

```mermaid
sequenceDiagram
    participant N as Node web.goto
    participant S as WebSession.timed
    participant P as Page with timing.js
    participant R as SpanRecorder
    N->>S: action, the event the navigation waits for, the detail_level of the node
    S->>P: start(): keep the time of now, empty the buffer, give the time origin of the document
    S->>P: the action (goto, click, ...) with the timeout of the node
    alt the action ends in time
        S->>P: end(origin, until, level)
        P-->>S: time since start(), or the navigation timing of the new document, and the details of the level
        opt detail level full
            S->>P: quiet(pause), again and again: wait until the network is idle and the DOM is stable, at most 5 s
        end
        S->>S: the requests that ended: counts and sizes by type, the slowest, watched requests
        S-->>N: Timing: wall_ms, browser_ms, navigated, details, watched, unmeasured_ms
        N->>R: NodeContext.timed, attribute for each detail, detail for each watched request, unmeasured
    else the library reports a timeout or an error
        S-->>N: WebTimeout or WebFailure, details only in the log of the program
    end
    R->>R: the span of the node ends: duration on the clock of the browser, or on the wall clock
```

*How a step in the browser is measured. When the action stays in one document, the measure is
the time between `start()` and `end()` on the clock of the page. When it ends in a new
document, the measure is the navigation timing of that document, up to the event the action
waited for (`domContentLoadedEventEnd` or `loadEventEnd`), or up to now for another wait. The
recorder uses this measure when `settings.measures.timing_source` is `browser`; the time on the
clock of the program (`wall_us`) is always stored too. A page cannot replace the timing object,
and an answer that is not a sane number is dropped: the span then has the wall time. At level
`full` the step goes on after its action until the network is idle and the DOM is stable; the
node tells the recorder that this time is not measured (`NodeContext.unmeasured`).*

`web.click` has the input `follow_href` (`false` by default; in code, `web.click(...,
follow_href=True)`) for a link whose click opens a menu in place of its page. When the element
is a link, or is inside one, and the click starts no navigation, no pop-up and no change of the
URL within 500 ms, the page goes to the address of the link as `web.goto` does, within the time
left to the node, and the measure of the node is that navigation. A link to a script, to a part
of the same page, with a scheme other than http and https, or inside a frame is only clicked.

The detail level of a web node is the `detail` of its measure, else
`settings.measures.default_detail` of the test case (`none` when its measure is switched off).
Each level adds small named numbers to the `attributes` of the span of the node; times are in
milliseconds, from the start of the new document or, for a step in one document, of the step:

| Level | Attributes |
| --- | --- |
| `none`, `basic` | Nothing more than the measure. |
| `web_vitals` | After a navigation: `ttfb_ms`, `fcp_ms`, `lcp_ms`, `dom_content_loaded_ms`, `load_ms` (each when it happened before the step ended). Always: `cls` (layout shifts without a recent input), `inp_ms` (the longest interaction, when there was one). |
| `network` | After a navigation: `dns_ms`, `connect_ms`, `tls_ms`, `request_ms`, `response_ms` of the document. Always: `requests`, `transfer_bytes`, and `requests.<type>`, `transfer_bytes.<type>` for each resource type of the requests that ended; `slowest.<n>.url` (a text) and `slowest.<n>.ms` for the five slowest of them, slowest first, `n` from 1. |
| `full` | `mark.<name>` (when the page made the mark) and `measure.<name>` (its duration) for at most 50 user timing marks and 50 measures of the page, `element.<identifier>` (the render time) for at most 50 elements that the page marks with `elementtiming` (where the browser has the Element Timing API), `long_tasks`, `long_tasks_ms`, `long_animation_frames`, `long_animation_frames_ms`, `js_heap_bytes` (Chromium). `network_idle_ms`: the end of the last request before 500 ms without a request in flight; `dom_stable_ms`: the last change of the DOM before 500 ms without a change; both from the start of the step, on the clock of the program, and left out when they did not happen in time. |

At level `full` a step lasts longer: after its action it waits until the network is idle and
the DOM is stable, up to 5 seconds together and never beyond the time left to the node. This
wait is in no measure (not of the node, of its group, of a function call or of the run), so the
measures stay the same as at the other levels; the requests that end during it count for the
step. The other levels wait for nothing.

A request named with `perf.watch_request` (a URL pattern where `*` is any text, and a method) is
a `detail` span with that name and its limits, inside the node during which the request ended,
whatever the detail level. The list of all the requests is never stored in spans.

```mermaid
flowchart LR
    SRC["Sources: alyvix/ and native/"]
    MATURIN["maturin (build backend)"]
    CARGO["cargo build of alyvix-py"]
    WHEEL["Wheel alyvix-alpha: abi3, Python 3.12 or newer"]
    VENV["Any virtual environment"]
    SRC -->|"pip wheel . or pip install ."| MATURIN
    MATURIN -->|"runs"| CARGO
    CARGO -->|"_native library"| MATURIN
    MATURIN -->|"packs Python files and _native"| WHEEL
    WHEEL -->|"pip install"| VENV
```

*How a wheel is built. One wheel per platform works on every Python from 3.12 on, because the
extension module uses the stable ABI.*

```mermaid
flowchart LR
    HOST["Host: the editor or the server"]
    subgraph session ["alyvix.session"]
        PROTOCOL["protocol.py: read_message, write_message"]
        SERVER["server.py: Server"]
        RUNNER["runner.py: Run, RunOptions, Outcome"]
    end
    TESTCASE["testcase: load, save"]
    CHECK["flow.check"]
    INTERPRETER["flow.Interpreter"]
    RECORDER["perf.SpanRecorder"]
    WEB["web.WebSession"]
    REPORT["report: write, read"]
    CONVERT["convert.script: convert_file"]
    HOST -->|"commands, on the standard input"| PROTOCOL
    PROTOCOL -->|"the body of each message"| SERVER
    SERVER -->|"answers and events"| PROTOCOL
    PROTOCOL -->|"messages, on the standard output"| HOST
    SERVER -->|"load, save"| TESTCASE
    SERVER -->|"validate"| CHECK
    SERVER -->|"convert: a script as a new test case, nothing written"| CONVERT
    SERVER -->|"run: a thread calls Run.execute; stop, break: requests"| RUNNER
    RUNNER -->|"a test case with problems does not run"| CHECK
    RUNNER -->|"run, request_stop, request_break"| INTERPRETER
    RUNNER -->|"info, then closes the browser when the run is over"| WEB
    RUNNER -->|"write: the report file, when a folder was given"| REPORT
    SERVER -->|"load of a report file: read; report.network: network_log"| REPORT
    INTERPRETER -->|"start and end of the run, of graphs and of nodes"| RECORDER
    RECORDER -->|"span.started, span.finished, value.changed, log"| RUNNER
    RUNNER -->|"run.started first, then the events of the recorder"| SERVER
```

*A session with a host (`alyvix session --stdio`). The messages are JSON-RPC 2.0 with a
`Content-Length` header; their schemas, the states of a session and the error codes are in
[alyvix/spec/session-protocol.md](alyvix/spec/session-protocol.md). The thread that reads the
commands answers each of them at once. A run has a thread of its own, where its browser lives,
and tells what happens in events; `run.finished` is always the last one, and it names the report
file when the host gave a folder for it. A report that cannot be written does not change the exit
of the run: the run log says so. `load` also opens a report file: it gives the test case that ran
and what the run did (the run, its spans, its flow, its values and its log), only to look at and
to replay, and the test case that the session keeps stays the same. The pictures and the
artifacts of that report come as new files of the session folder (`report.picture`,
`report.artifact`), and its network log as rows of a table (`report.network`). `Run` is also what the
`alyvix run` command uses, without a host. For an editor that draws a vision object, the session
takes a picture of the open page (`capture.screenshot`) or of a step of a report file
(`capture.report`), proposes boxes on a picture
(`vision.suggest`) and tries the components once before they are saved (`vision.test`,
`alyvix/session/vision.py`). `convert` gives a script of the browser library as a new test
case with the notes of the conversion, as `alyvix convert` makes it; it writes no file and the
test case that the session keeps stays the same.*

```mermaid
stateDiagram-v2
    [*] --> Running: Run.execute
    Running --> Waiting: Run._watch has a reason (entry, breakpoint, pause, step, until), event paused
    Waiting --> Waiting: Run.variables, Run.set_variable, Run.pin, Run.do, LiveBrowser.turn
    Waiting --> Running: Run.resume, event resumed
    Waiting --> Running: Run.request_stop, Run.request_break
    Running --> [*]: the interpreter is over, event run.finished
```

*A run of a session that waits between two nodes. The interpreter shows the run where the flow
stands before each node and after it (`Interpreter(watch=...)`, a `flow.Scene`); `Run._watch`
decides whether the run waits there: before its first node (`stop_on_entry`), before a node
with a breakpoint (a `debug` run only), before the next node after `pause`, where a step ends
(`_reached`), or after the node of `until`. With `until_before` it waits before that node
and never starts it: the problems of that node do not refuse the run, and a run that goes on
from there ends as stopped. This is how an editor takes the picture of a vision node that
has nothing to look for yet. While it waits, the thread of the run does what
the other threads ask through a queue: it reads and sets variables and reads pins on the
`Scene`, records, and gives the inspector its turns. The wait is off every clock: the recorder
of the measures stands still (`SpanRecorder.off_the_clock`) and so does the clock of the
budgets and timeouts of the interpreter. A request to end the run ends the wait, and from
then on the run waits no more.*

```mermaid
flowchart LR
    USER["User, in the window of the browser"]
    subgraph page ["Page"]
        LIBRARY["Recorder of the browser library: its listeners on the document, the mark and the locator of the element under the mouse, the menu of a right click, the dialogs of the assertions"]
        SCRIPT["web/user_actions.js: listeners on the window, the bar that begins and ends the recording and has the assertion tools"]
    end
    subgraph runtime ["Runtime process: the thread of the browser"]
        ACTIONS["web/user_actions.py: UserActions"]
        NODES["session/record.py: RecordedNodes"]
        RECORDER["session/live.py: LiveBrowser"]
        INSPECTOR["web/inspector.py: Inspector, with inspector.js in the page"]
    end
    SERVER["session/server.py: Server"]
    HOST["Host"]
    USER -->|"mouse and keys: the same DOM events, first for the window"| SCRIPT
    USER -->|"mouse and keys"| LIBRARY
    SCRIPT -->|"binding: target (rectangle), event (kind, hides its text), button of the bar"| ACTIONS
    LIBRARY -->|"event stream: action, selector, locator as JSON"| ACTIONS
    SCRIPT -->|"bindings of the library: its mode (read, and set by an assertion tool), the place of the bar"| LIBRARY
    ACTIONS -->|"UserAction: name, locator, values, Shot (picture, rectangle)"| NODES
    NODES -->|"record.action: node, replaces, parameter, screenshot"| SERVER
    RECORDER -->|"start, wait in slices of 50 ms, stop"| ACTIONS
    SERVER -->|"record.start: LiveBrowser.record(Recording) on the thread of the browser; record.stop: Recording.request_stop"| RECORDER
    SERVER -->|"inspect commands: LiveBrowser.call, done in LiveBrowser.turn between two waits"| RECORDER
    RECORDER -->|"start, picked, at, by_ref, test, outline, stop"| INSPECTOR
    RECORDER -->|"inspect.candidates: candidates, rect, properties"| SERVER
    SERVER -->|"record.action and inspect.candidates events, then record.finished"| HOST
```

*A recording (`record.start`). The actions come from the recorder of the browser library, on its
event stream: no window of the library opens, and no page script of the library is kept here.
That is an internal part of the library, so its version is pinned and a test fails when the
function moves: [docs/browser-library-coverage.md](docs/browser-library-coverage.md) lists
every internal part, what breaks when it changes, and the steps of an upgrade. The library does not say where an element was, whether a field hides its text,
or when exactly the user acted, and it tells a click half a second late; the page script
`user_actions.js` sees the same DOM events first and tells the rest. For each new element the
runtime takes the picture of the page at once, before the page reacts. The page works as it
does in the recorder of the library: while the actions are told, the element under the mouse
is marked and shows its locator, a right click opens the menu of the actions on the element
(click, right click, double click, hover), and an assertion has the dialog of the library. The
library keeps one recorder for a browser, in the form its first user asked for, and a
recording that asks first gets a smaller one that marks nothing: so `UserActions` begins and
ends a pick of the page first, which asks for the full one. That form has no toolbar (the
library shows it only together with its own window), so the bar of the page script has the
assertion tools: a tool sets the mode of the recorder of the library through the binding
that the toolbar of the library uses. A picture never shows the bar, the marks or the
dialogs. The address
of `record.start` is taken as the address bar of a browser takes it: without a scheme it gets
`https://` (`http://` for this machine itself). `UserActions` puts the
actions and the navigations of the pages in the order they happened: a click that leads to
another address comes before the arrival, and redirects are one arrival. `RecordedNodes` makes
one node of each action (the rules are in the protocol document) and writes the pictures into a
folder of the recording, inside the folder of the session. They stay there until the session
ends: `save` puts the ones the host names into the file as definition screenshots
(`alyvix.testcase.pictures`), and `screenshot.read` writes a stored one back as a PNG file. A
text typed into a field that hides it never leaves the web layer: the node reads a secret
parameter. `record.finished` is always the last event, also when the user
ends the recording in the page or closes the browser. The thread of the browser is a thread of
the recording when the session is idle: the browser is new and is closed at the end. After a
run that waits (after the node of `until`, or at a breakpoint), it is the thread of the run
(`Run.do`, `Run.live`): the user records in the browser as the run left it, and afterwards the
run waits again. With `wait_for_user` nothing is told until the user presses "Start
recording" in the bar of the page. The inspector (`inspect.` commands) works in the same
browser: its commands come from the thread that reads the commands, wait in `LiveBrowser.call`,
and are done by the thread of the browser. While the user picks elements in the page, the
recording tells nothing (`UserActions.pause`), so a pick is never a step.*

```mermaid
flowchart LR
    PAGE["Page: field value, text, URL"]
    NODES["Nodes and their code: log lines, outputs, failures"]
    REC["perf.SpanRecorder: _keep, _send"]
    RUN["session.Run.execute"]
    FACTORY["session.runner._TechnicalLog: record factory of logging"]
    SHOT["web.WebSession.screenshot"]
    REPORT[("Report file: spans, values, log, run.json")]
    EVENTS["Events of a session, lines of alyvix run"]
    TECHLOG["Technical log: --verbose, standard error of a session"]
    PICTURES["Pictures: web.screenshot, run screenshots"]
    PAGE -->|"the secret given back as a plain text"| NODES
    NODES -->|"spans, values, log lines"| REC
    REC -->|"lines with *** in place of each secret"| REPORT
    REC -->|"events with *** in place of each secret"| EVENTS
    NODES -->|"the failure that ended the run"| RUN
    RUN -->|"error_message with ***: Outcome, run.finished, run.json"| EVENTS
    NODES -->|"logging calls, traces of exceptions"| FACTORY
    FACTORY -->|"message and trace with ***"| TECHLOG
    NODES -->|"fill or type with a secret or sensitive: cover"| SHOT
    SHOT -->|"the covered elements as boxes"| PICTURES
    HAR["session.runner._masked_network_log"]
    ARTIFACTS[("Report file: artifacts/")]
    RUN -->|"the network log the browser recorded"| HAR
    HAR -->|"*** in every text, credential headers and cookies"| ARTIFACTS
    DOTS["web.WebSession.hide_text"]
    NODES -->|"fill or type with a secret or sensitive, while a video or a trace is recorded"| DOTS
    DOTS -->|"the field shows dots: no frame has its text"| ARTIFACTS
    TRACE["session.runner._masked_trace"]
    RUN -->|"the diagnostic trace the browser recorded"| TRACE
    TRACE -->|"*** in every text entry"| ARTIFACTS
    RUN -->|"videos, unless a page showed a private text in clear"| ARTIFACTS
    PRIVATE["web.WebSession.keep_private"]
    NODES -->|"a secret in a header, a cookie, the storage, a route body"| PRIVATE
    PRIVATE -->|"private texts: masked like the secrets of the run"| HAR
    PRIVATE -->|"private texts: masked like the secrets of the run"| TRACE
```

*Where the value of a secret could leave a run, and the one place that masks it on each way. A
page can give a secret back as a plain text (`web.get_value` on the field, a text of the page,
a URL), so the texts of the secret parameters are looked for in every text: as they are, in any
case of their letters, and as a URL encodes them. The recorder masks what it keeps and sends,
the run masks the failure it gives back, and the technical log masks every record of the process
when it is made, in all loggers: the message, already formatted, and the trace of an exception,
already written as text. The secrets of a run stay in the mask of the technical log after the
run, so a late line is masked too. A secret shorter than four characters is not looked for
inside texts (it is still `***` as a value), and the technical log warns about it. No setting of
a test case turns the masking off. The artifacts of a run are more ways out. The network log is
recorded without the bodies of the answers; before it is stored, every text in it is masked
(also a secret as a JSON string escapes it), and the values of the headers `Authorization`,
`Proxy-Authorization`, `Cookie`, `Set-Cookie` and of the cookies become `***`. A video and
the pictures inside a diagnostic trace show the page and cannot be changed afterwards, so the
value is kept out of them: while the browser records one of the two, a field shows dots in
place of its text from before it gets a secret or a sensitive value, as a password field does
(`WebSession.hide_text`; this style on the field is the only thing a run changes in a page).
The texts of the trace (the calls with their values, the snapshots of the documents, the
resources) are masked before it is stored, also for the sensitive values. After every step,
and when the browser closes, the page is asked whether it shows one of these texts in clear: a
field that lost its dots, or a text that repeats the value. Then the videos and the trace are
not stored, and the log of the run says why; in a picture such a text is covered by a box, as
the fields are, also inside a frame of the page, and the pictures of a recording that follows
the steps of a paused run are covered the same way. Neither the trace nor the network log is
stored when a secret or a sensitive value is shorter than four characters, because it cannot
be masked in them (a form sends it in the address or in a field of its request). Not seen by
this check: what happens between two steps, a text inside a shadow tree, and a text drawn as a
picture. A
secret that a step gives to the browser outside a field (`WebSession.keep_private`) joins the
private texts: the network log, the trace and the messages of the pages are masked with them
too.*

### Screenshots and artifacts of a run

```mermaid
flowchart LR
    SETTINGS["testcase.json: settings.screenshots, settings.artifacts, screenshots of a node"]
    OPTIONS["session.RunOptions: report_dir, store_screenshots"]
    RUN["session.Run"]
    REC["perf.SpanRecorder: end of a node span"]
    WEB["web.WebSession"]
    TEMP[("Temporary folder of the run")]
    STORE["_native.StoreWriter"]
    REPORT["report.write"]
    FILE[("Report file: screenshots/run.axs, artifacts/")]
    SETTINGS -->|"which pictures, the policy of each artifact"| RUN
    OPTIONS -->|"no folder, or no screenshots: less or nothing is recorded"| RUN
    RUN -->|"record: video, network log, trace, before the browser starts"| WEB
    WEB -->|"the browser library writes the recordings"| TEMP
    REC -->|"camera, after the times of the span are taken"| RUN
    RUN -->|"run_screenshot: never starts the browser"| WEB
    WEB -->|"PNG of the viewport, covered fields as boxes"| RUN
    RUN -->|"Picture.from_png, push"| STORE
    RUN -->|"the frame number, for screenshots of the span"| REC
    TEMP -->|"the files the policies and the exit ask for"| RUN
    STORE -->|"finish: the bytes of the store"| REPORT
    RUN -->|"the artifacts, the network log masked"| REPORT
    REPORT -->|"entries; what would take the report over 64 MiB is left out"| FILE
```

*How a run gets its screenshots and artifacts. Nothing is taken or recorded without a report
folder. A node whose descriptor has `screenshot: true` and that has a span gets a picture of the
viewport of the current page when it ended well (`on_success`) or failed (`on_failure`), as
`settings.screenshots` says and the `screenshots` of the node override; the span names the frame
of `screenshots/run.axs`. The picture is taken after the times of the span, with a timeout of 5
seconds, and only when the browser is running; a picture that cannot be taken is a warning in
the log of the run, never a failure. The time of a picture is in no measure: the clock of
the spans stands still while it is taken. Each artifact of `settings.artifacts` is `off` (not
recorded at all), `on_failure` (kept when the run ends as `failed`) or `always`: `video.webm`,
`network.har`, `diagnostic.zip`. Each page of the run has a video of its own, with every
document it went through: `video.webm` is the first page, `video-2.webm` the page that opened
next, and so on up to 99.
A report holds at most 64 MiB, counted before compression: what the Alyvix Server takes for
one run (`report.MAX_BYTES`). An artifact that would take the report over it is left out, and
so are the screenshots when they alone do that; the spans then name no picture. The steps and
the measures of the run are always kept, and a warning in the log of the run says what was
left out and how to keep it (a shorter run, or recording only when the run fails).
`store_screenshots: false` of the `run` command means no picture, no video and no trace. The
temporary folder is removed at the end, also after an error.*

### Vision nodes

```mermaid
flowchart TB
    NODES["nodes/vision.py: the vision nodes"]
    FACADE["cv/facade.py: alyvix.cv for the code"]
    CHECK["flow/validation.py: check"]
    subgraph cv ["alyvix.cv"]
        PAGE["page.py: watch, the time of a change"]
        SEARCH["search.py: object_of, find_object, find_image, find_rectangles, read_text, text_rule"]
        ERRORS["errors.py: VisionFailure, VisionNotFound"]
    end
    OCR["alyvix.ocr: scrape, find, number_of, date_of, time_of, language"]
    ACTIONS["web/actions.py: page_picture, click_at, move_to, drag, type_keys"]
    SESSION["web/session.py: WebSession.template, definition, frames"]
    NATIVE["alyvix._native: Screenshot, ImageSearch, RectangleSearch, find_object, read_words"]
    CHECK -->|"text main, region, text settings, template names of the archive"| OCR
    NODES -->|"a search on a given picture: once"| SEARCH
    NODES -->|"a search on the page: until found or the time limit"| PAGE
    FACADE -->|"the same searches, as detail spans of the code node"| PAGE
    PAGE -->|"a PNG of the page, in device pixels"| ACTIONS
    PAGE -->|"each picture"| SEARCH
    PAGE -->|"the frames of the screencast, with their times"| SESSION
    PAGE -->|"Screenshot.from_jpeg: a frame to search"| NATIVE
    NODES -->|"the definition screenshot of the node: size, capture context"| SESSION
    SEARCH -->|"the PNG of a template, by its name"| SESSION
    SEARCH -->|"searches and words; the GIL is released"| NATIVE
    NATIVE -->|"each reading of a text sub: words, region, area"| SEARCH
    SEARCH -->|"the rule of the text: place and value, or not found"| OCR
    NODES -->|"points and rectangles of the picture"| ACTIONS
    SEARCH -->|"raises, with a message for the user"| ERRORS
```

*The vision layer. A vision node looks at a picture of the page (`web.screenshot`, or the
`image` input) and never at the screen of the machine. Without an `image` input, the node
watches the current page until it finds what it looks for, and fails with `vision_not_found`
at the time limit of the node; with an `image` input it looks once. The
templates of a test case are its assets (`assets/templates/<name>` in the archive): a template is
never read from another path of the machine, and `alyvix validate` refuses a `vision.object`
whose template is not in the archive. A `save` of a session cuts the template of each image
component from the definition screenshot of its node (`pictures.cut_templates`), so an editor
sends boxes and no pictures. The meaning of a text (`read`, `check` against a pattern,
`extract` of a number, a date, a time or the first group of a pattern) is the Python code of
Alyvix 4, moved to `alyvix.ocr` with its oddities and a comment on each. No message for the user
names OpenCV, Tesseract or the native code: a failure of the kernels is a `vision_failed` with a
plain message, and its details go to the technical log.*

- **Pixels of the picture, pixels of the page.** A picture of the page has the pixels of the
  device: with `device_scale_factor` 2, a viewport of 400 by 200 is a picture of 800 by 400.
  Every rectangle and point of a vision node is in the pixels of the picture. The mouse of the
  browser works in CSS pixels, so `vision.click_at`, `move_to` and `drag` divide a point by the
  device scale factor before they move the mouse. The searches get the same factor as their
  scaling factor, which widens the distance under which Alyvix 4 drops a result near an earlier
  one.
- **vision.object.** The `components` of its config are the main (an image or a rectangle,
  never a text) and its subs, each with a `region` around the main. The rectangles of the
  config are in the definition picture: a region is placed where it is with respect to the
  main. The outputs give the place and the centre of the main and of each sub, and the text of
  each text sub (`<id>_rect`, `<id>_point`, `<id>_text`).
- **Detections.** `appear` waits until the object is on the page. `disappear` and
  `appear_disappear` wait until it is there and then until it is gone, within the same time
  limit; an object that stays fails with `vision_not_gone`, and the outputs are those of the
  object as it appeared. Only `appear` can look at a given picture.
- **The picture the object was drawn on.** A `vision.object` with a `screenshot_id` is
  compared with its definition screenshot (`assets/screenshots/index.json`): a picture of
  another size, or a page with another device scale factor, fails with
  `screenshot_geometry_mismatch` in place of "not found". Another browser engine, operating
  system, colour scheme or locale than the capture context only writes a warning into the log
  of the run.
- **vision.read_text.** `mode` is `read` (the text), `check` (the text matches `pattern`) or
  `extract` (`extract`: `number`, `date`, `time` or `pattern_group`; the output `value`). On the
  page, the node waits until the reading is found: a check that matches, a value that could be
  extracted.
- **vision.type_keys.** It types into the element that has the focus (`text`, then `key`). A
  secret, or a text marked `sensitive`, is kept out of the artifacts as `web.type` does: the
  focused element is covered in later pictures and shows dots while a video or a trace is
  recorded, and the text is a private text of the session.

#### When the page showed it

```mermaid
sequenceDiagram
    participant NODE as nodes/vision.py
    participant WATCH as cv/page.py watch
    participant SESSION as WebSession
    participant BROWSER as Browser page
    NODE->>WATCH: watch(search, time limit)
    WATCH->>SESSION: frames()
    SESSION->>BROWSER: start the screencast
    loop until a lossless picture shows it, or the time limit
        BROWSER-->>SESSION: a frame (JPEG, time of the change) when the picture changes
        WATCH->>SESSION: page_picture (lossless PNG, secrets covered)
        SESSION-->>WATCH: the picture
        WATCH->>WATCH: search the picture
        WATCH->>SESSION: wait for a frame that differs, at most half a second
    end
    WATCH->>WATCH: _changed_at, the first frame that shows it
    WATCH-->>NODE: Watched(found, at_ms, accuracy_ms)
    NODE->>NODE: measure = at_ms - start of the node
```

*How a search on the page is timed. The lossless pictures decide: the search is found, or
gone, when a lossless picture says so, and the places and texts come from that picture. The
frames of the browser screencast only say when. A frame comes when the picture of the page
changes and carries the time of the change, so the first frame that shows what the picture
showed gives the time within one frame period (17 ms in Chromium, 40 ms in the other
browsers); `watch` finds it by halving the frames between the last picture without the change
and the first with it.*

- **The measure** of a search on the page is the time from the start of the node until the
  page showed what was found, not the time the node took to see it. For `disappear` it runs
  from the moment the object appeared until it was gone; for `appear_disappear` from the
  start of the node until it was gone. The attribute `accuracy_ms` of the span says how
  exact the measure is, more or less.
- **Found or not.** A search on the page that finds nothing fails with `vision_not_found`
  when its time ends. A search of a given picture (the input `image`) looks once and ends
  well also with nothing found, so the span of every search that ended has the attribute
  `found`, with the value of the output `found` (`matched` for `vision.read_text`).
- **How well a template matched.** The span of `vision.find_image` has the attributes `score`
  and `threshold`; the span of `vision.object` has `score_<component id>` for each image
  component that was searched (a sub is searched only around a place of its main). A score
  goes from 0 to 1 and is the best of the look that counts: the one that found, the last one
  before the time ran out, or the one in which the object appeared for `disappear` and
  `appear_disappear`. It is there also when nothing was found, and so says how far a template
  is from its threshold on another machine. The score is taken before the check of the
  colours (`colors`): a template with a score at or over its threshold is still not found
  when its colours are different. A rectangle, a text and `vision.read_text` have no score: they are
  found or not, without a degree.
- **Without a usable frame** the time is the one of Alyvix 4 for pictures taken one after
  the other: the middle between the last picture without the change and the first with it,
  more or less half of the time between them. This happens when no frame shows the change
  (a frame is a JPEG picture and differs from a lossless one at sharp edges), when the device
  scale factor is not 1 (the frames are then smaller than a picture), and when the browser
  gives no screencast.
- **A still page costs little.** After a picture without the change, `watch` waits for a
  frame that differs from the one the page showed before, and looks again after half a
  second anyway. A picture makes the browser send frames by itself; they have the bytes of
  the frame before them and are no reason to look again.
- **A frame is never stored or shown.** It is not masked as a picture is, so it stays in
  memory while the node watches. A video or a trace of the run goes on while the frames are
  read.

From a code node, the same searches are functions of `alyvix.cv`; each call on the page is a
detail span of the node:

```python
from alyvix import cv, web

web.goto("https://shop.example/orders")
order = cv.find_object(components)  # the components of a vision.object config
cv.click_at(rect=order.place)
reading = cv.read_text(region=(140, 64, 330, 56), mode="extract", extract="number")
print(reading.extract_text)  # "4521"
```

`cv.find_image(template_png, image=None, region=None, threshold=0.7, colors=True)` and
`cv.find_rectangles(...)` give every place they found; with `image` (the bytes of a PNG) they
look once and do not wait. `cv.move_to`, `cv.drag` and `cv.type_keys` do what their nodes do. A
failure raises `cv.VisionFailure`, and a search that found nothing in time raises
`cv.VisionNotFound`.

## Getting started

### Requirements

- Python 3.12 or newer
- A stable Rust toolchain (edition 2024, Rust 1.85 or newer) with `rustfmt` and `clippy`
- A C compiler (the build tools of Visual Studio on Windows, `gcc` or `clang` elsewhere): the
  WebP encoder, libwebp, is compiled from the sources that its crate brings
- For the Rust checks of the whole workspace: a C++17 compiler, CMake and Conan 2, which build
  the vision kernels with OpenCV and Tesseract (see
  [docs/native-build.md](docs/native-build.md)). The installation of the Python package from
  the sources needs the compiler and CMake too, because the extension module holds the vision
  kernels; it installs Conan by itself, only for the build
- pip 25.1 or newer (for dependency groups)
- For the web steps and their tests: the browser binaries, installed once for each user with
  `alyvix browsers install` (on Linux `alyvix browsers install --with-deps` also installs the
  system packages that the browser needs)

### Installation for development

```sh
python -m venv .venv
.venv/Scripts/activate          # Windows; on Linux and macOS: source .venv/bin/activate
python -m pip install --group native    # Conan, for the Rust checks with Cargo
python -m pip install --group dev -e .
```

The editable install compiles the Rust workspace and puts the extension module next to the Python
sources. Run the same command again after a change to the Rust code.

To stop in Python, Rust and C++ in one debugging session, build the module with the debug
profile and use the configurations of `.vscode/launch.json`: see
[docs/debugging.md](docs/debugging.md).

### Installation of a built wheel

```sh
python -m pip wheel . --no-deps -w dist
python -m venv another-venv
another-venv/Scripts/python -m pip install dist/alyvix_alpha-*.whl
```

## Usage

```sh
alyvix --version
python -m alyvix --version      # the same command
alyvix browsers install         # the browser binaries: chromium, or the names that follow
alyvix browsers installed       # whether the binaries are there, without a download: 0 they are, 1 they are not
alyvix browsers check           # starts the browser as a run does: 0 with its sandbox, 3 only without it, 1 not at all
alyvix packages install login.alyvix    # the Python packages that its code asks for
alyvix packages install login.alyvix --hashes hashes.json   # the same, each file checked by its SHA-256
alyvix packages install --hashes hashes.json   # the packages that hashes.json names, without a test case
alyvix run login.alyvix -p base_url=https://example.com    # runs it and prints its measures
alyvix run login.alyvix --output nagios   # the same run as a Nagios check: one status line
alyvix validate login.alyvix    # the problems of a test case file, and what it needs to run
alyvix convert login.py         # writes login.alyvix from a Python script of the browser library
alyvix convert login.spec.ts    # the same from a TypeScript or JavaScript script
alyvix convert login.py --as-script   # keeps the script, or a pytest file, as it is: one node runs it
alyvix report show login_20261203_092000_000_UTC+0100.report.alyvix   # summary of a report
alyvix report push login_20261203_092000_000_UTC+0100.report.alyvix --server https://alyvix.example.com --tenant acme   # sends it to a server
alyvix run login.alyvix --server https://alyvix.example.com --tenant acme   # runs it, then sends its report
alyvix session --stdio          # the protocol of a host program, on standard input and output
```

`alyvix run` prints one line for each measure when it is complete (status, time, name), the
lines that the test case writes in its log, and at the end the exit of the run. Its exit code
is the state of the run, as a monitoring check gives it: 0 ok, 1 warning, 2 critical, 3 failed
or not able to run. `-p NAME=VALUE` gives a parameter (a text as it is, another type as JSON
writes it: `5`, `true`, `[1, 2]`; for a file parameter, the path of the file);
`--params-file FILE` reads the values from a JSON object.
The value of a secret parameter is never written on the command line: it comes from the
parameters file, or the command asks for it at the terminal without showing it. `--headed`
shows the browser window. Ctrl+C asks the run to stop: the `exit` graph still runs.

Every run writes a report file, named after the test case and the start of the run, and the
last line of the command names it. The file goes next to the test case, or into the folder of
`--output-dir`, which is made when it does not exist. It holds the screenshots and the artifacts
of the run that the settings of the test case ask for (see "Screenshots and artifacts of a run"
above).

No command prints the technical log of the program; `--verbose`, on every command, sends it to
the standard error, to find a problem. When the program itself fails, a command says only that
something went wrong and ends with the code 3; the details are in that log.

`alyvix validate` ends with the code 0 when the test case can run, 1 when it has problems (one
line for each: the graph, the node and the pin, the message, the code of the problem) and 2
when the file cannot be used.

`alyvix report show` prints the name of the test case, the start, the duration, the exit and
the state, the failure, and every measure of the run with its status, as a tree:

```text
Test case: portal_login
Started:   2026-12-03T08:20:00.000Z (time zone of the host: UTC+01:00)
Duration:  10.412 s
Exit:      failed (state 3)
Failure:   The page did not finish loading within 10 seconds. [web_timeout]
Measures:
  main               failed           10004.0 ms
    Login            failed           10001.0 ms
      open_login     timed_out        10000.0 ms  [web_timeout]
      fill Password  not_executed
  fail               ok                   1.0 ms
  exit               ok                   1.0 ms
```

It ends with the code 0 when the summary was printed and 2 when the file cannot be used.

### Nagios output

`alyvix run FILE --output nagios` makes the run a Nagios check (also for Icinga and the other
programs that read the same format). The standard output then holds one line only, in the form
of the Nagios plugin guidelines, `STATE - text | performance data`; the messages that tell a
problem stay on the standard error. The exit code is the same as without the option.

```text
WARNING - portal_login ended warning: "Log in" took 2412.5 ms, over its warning limit of 2000 ms | portal_login=5120.25ms 'Log in'=2412.5ms;2000;5000 Search=U
```

- **The state**: `OK`, `WARNING`, `CRITICAL`, or `UNKNOWN` for a run that failed (exit code 3).
- **The text**: the name of the test case and how the run ended. A run that failed names the
  first measure that failed, with the message and the code of the failure; a warning or a
  critical run names the slowest measure over the limit of that state.
- **The performance data**, after `|`: first the duration of the run, labelled with the name
  of the test case, then each measure that the test case marks "always reported" (the setting
  `always_reported` of the measure of an event graph, a group, a node or a function; the setting
  of a function is the one of each node that calls it). Each value is in milliseconds, followed
  by the warning and the critical limit of the measure when it has them (`2000;5000`, or
  `;5000` with only a critical limit).
- **Always the same labels.** The list comes from the test case, not from what the run did,
  so every run of a test case prints the same labels in the same order. A measure that did not
  run (not reached, a branch that was not taken, a run that failed before it) and a measure
  that failed have the value `U`, the "unknown" of the format, so that a graph of the measure
  has a gap and no false value. A measure that ran more than once, in a loop or in a function
  called twice, gives the value of its last run. The measures that are not marked are never
  printed, wherever they are.
- **Labels.** A label with a character other than letters, digits, `_`, `.` and `-` is between
  single quotes, and a single quote in it is written twice. A label cannot hold `=`: it becomes
  `_`. A line end or `|` in a name becomes a space. When two measures have the same name, the
  second label gets ` (2)`, the third ` (3)`, in the order of the test case.

A test case that cannot run (a file that cannot be read, a test case with problems, a wrong
parameter, `--server` without `--tenant`) prints one line, `UNKNOWN - ` and what is wrong, and
ends with 3; so does an error of the program. An option that the command does not know is
still told by the usage text and the code 2, before the command knows that it is a check.
With `--server`, a run that could not be sent to the server is `UNKNOWN` too, with its
measures, and the reason is on the standard error.

### Sending a report to an Alyvix Server

`alyvix report push FILE --server URL --tenant NAME` sends a report file to the tenant of an
Alyvix Server, for example from a build pipeline; `alyvix run FILE --server URL --tenant NAME`
does the same with the report of the run, after the run.

- **The token** comes only from the environment variable `ALYVIX_SERVER_TOKEN`: a personal
  access token of the server with the role `uploader` (it can only send reports) or `editor` of
  the tenant. It is never an argument, which other users of the machine could see in the list of
  processes, and no output shows it, also not with `--verbose`.
- **The address** starts with `https://`; `http://` is taken only for this machine
  (`localhost`, `127.0.0.1`, `::1`). The certificate of the server is checked against the
  authorities of the system; `--ca-file FILE` adds the authority of a private server (PEM).
  There is no option that turns the check off. A redirect is not followed, so the token goes
  only to the address that was given.
- **A proxy.** A server that is not this machine is reached through the proxy that the
  environment (`HTTPS_PROXY`, with `NO_PROXY` for the names to reach directly) or the settings
  of the system give for https, when there is one. The proxy only carries the encrypted
  connection: it learns the name of the server, never the token or the report. Its address is
  like `http://proxy.example.com:3128`, with a user name and a password when it asks for them.
- **The file** is sent as a stream, not read whole. A file over 64 MiB, the limit of the server
  for one report, is not sent. The command waits at most 10 seconds for the connection and 120
  seconds for the answer.
- **Every answer** of the server becomes a sentence that says what happened and what to do,
  with the request id of the server, which its administrator finds in its log:

| Answer of the server | What the command says | Exit code of `report push` |
| --- | --- | --- |
| 201 | The run is stored, with its id | 0 |
| 200 | The server has the run already: nothing changed (the same report can be sent again) | 0 |
| 401 | The token is not valid or has expired | 3 |
| 403 | The token does not allow uploads to the tenant | 3 |
| 404 | The address is not the one of an Alyvix Server | 3 |
| 409 `run_exists` | Another tenant has a run with this id | 3 |
| 413 `too_large` | The report is over the limit: record fewer screenshots or artifacts | 3 |
| 422 `report_invalid` | The server cannot use the file, with its reason | 3 |
| 422 `testcase_unknown` | The tenant has no test case with the id of the report: save the test case to the server first, from Studio | 3 |
| A redirect, 5xx, no answer | What happened, and to send the report again later | 3 |

`alyvix run --server` checks the address, the token and `--ca-file` before the run starts, so a
mistake costs no run (exit code 3). After the run, its exit code is the state of the run when
the server has the run, and 3 when it does not: then the standard error says why, that the
report file is kept, and the `alyvix report push` command that sends it later. `--server` and
`--tenant` go together.

```mermaid
sequenceDiagram
    participant U as alyvix report push / alyvix run --server
    participant M as alyvix.cli.upload
    participant S as Alyvix Server
    U->>M: server(address, tenant, ca_file)
    M->>M: https (http for this machine only), ALYVIX_SERVER_TOKEN, authorities of the system and of --ca-file
    M-->>U: Server, or UploadFailed: message, exit code 3 (a run does not start)
    U->>M: push(report file, Server)
    M->>M: size of the file: over 64 MiB is UploadFailed
    M->>S: POST {URL}/alpha/v1/{tenant}/runs, Authorization: Bearer, the file as a stream
    S-->>M: status, {"run_id"} or {"code", "message", "request_id"}, at most 64 KiB read
    alt 201 or 200 with a run id
        M-->>U: message: the run is stored, or was there already
    else any other answer, a redirect, no answer in time
        M-->>U: UploadFailed: what happened and what to do, with the request id
    end
```

*An upload. Everything that can be checked on this machine is checked before a byte is sent;
the answer of the server is untrusted input, read with a bounded size and a checked shape, and
its texts lose the characters that could control the terminal.*

Test case files from Python:

```python
from pathlib import Path

from alyvix import testcase

case = testcase.load(Path("portal_login.alyvix"))  # testcase.ArchiveError when refused
print(case.manifest.testcase_id, case.archive.paths())
case.logic["variables"] = [{"name": "retries", "type": "integer", "default": 2}]
testcase.save(case, Path("portal_login.alyvix"))  # new hashes, file replaced in one step
```

A refused file raises `ArchiveError`, whose `kind` (`newer_format`, `hash_mismatch`,
`path_not_allowed`, ...) says why; the message is written for the user. `testcase.new(logic)`
makes a test case with a new identifier, and `case.archive.verify()` checks that the hashes of
the manifest are those of the content.

Running the graphs of a test case from Python, step by step (`alyvix.session.Run` does all of
them for the `alyvix run` command and for a session):

```python
from alyvix import flow, nodes, spec

descriptors = spec.descriptors()  # the node descriptors of alyvix/spec/nodes, by node type id
for issue in flow.check(case.logic):  # the schema, then the graphs; empty when it can run
    print(issue.code, issue.graph, issue.node, issue.pin, issue.message)
print(flow.capabilities(case.logic, descriptors))  # ["browser"]: what the machine needs
program = flow.compile_testcase(case.logic)  # flow.ProgramError when it cannot be run
run = flow.Interpreter(
    program,
    descriptors,
    nodes.builtin(),
    arguments={"base_url": "https://example.com"},
    secrets={"password": "..."},
)
result = run.run()
print(result.ok, result.error_code, result.error_message)
```

With measures (the nodes of `perf.json` and `util.set_output` need the recorder):

```python
from alyvix import perf

recorder = perf.SpanRecorder(program, descriptors, name="portal_login")
run = flow.Interpreter(
    program,
    descriptors,
    nodes.builtin(),
    observer=recorder,
    services={perf.SpanRecorder: recorder},
)
run.run()
print(recorder.exit, recorder.state)  # "warning", 1
for span in recorder.spans:  # the lines of spans.jsonl
    print(span["kind"], span["name"], span["status"], span.get("duration_us"))
```

With a browser (the web nodes need the session; `headless=False` opens a window):

```python
from alyvix import web

session = web.WebSession(
    web.BrowserSettings.of_testcase(case.logic["settings"]["browser"], headless=True),
    log=recorder.runtime_log,
)
run = flow.Interpreter(
    program,
    descriptors,
    nodes.builtin(),
    observer=recorder,
    services={perf.SpanRecorder: recorder, web.WebSession: session},
)
try:
    run.run()
finally:
    session.close()
print(session.info())  # None when no step needed the browser
```

The report file of the run. The run identifier is made before `run.run()`, so a host can be
told it before the first span; `result` is what `run.run()` gave:

```python
from alyvix import report

run_id = report.new_run_id()  # a UUID version 7
path = report.write(
    case,
    recorder,
    result,
    run_id=run_id,
    name="portal_login",  # the name of the test case: its file name without .alyvix
    trigger="manual",  # or "schedule", "editor"
    arguments={"base_url": "https://example.com"},
    secrets={"password": "..."},  # only the names are read: each is written as ***
    browser=session.info(),
    folder=Path("."),  # next to the test case, or the output folder
    screenshots=None,  # the bytes of a screenshot store whose frames the spans name
    artifacts={},  # "video.webm", "network.har", "diagnostic.zip": bytes, already masked
)  # Path("portal_login_20261203_092000_000_UTC+0100.report.alyvix")
found = report.read(path)  # report.ArchiveError when refused
print(found.run["exit"], [span["name"] for span in found.spans])
```

Every node type of `alyvix/spec/nodes` has an implementation, except the ones that only the
editor uses (`editor_only`); a node without one fails with `node_not_supported` when the flow
reaches it. The implementation of a node type is a function that takes a `flow.NodeContext`:

```python
def if_(ctx: flow.NodeContext) -> str:
    return "true" if ctx.typed("condition", bool) else "false"  # the output where the flow goes on
```

### Converting a Python script

`alyvix convert SCRIPT` reads a Python script that uses the browser library and writes a test
case that does the same: a script as the code generator of the library writes it (`with
sync_playwright() as playwright: ...`, also with `async` and `await`), or a pytest file with
`def test_...(page)` functions. The script is read, never run.

```sh
alyvix convert login.py                   # writes login.alyvix next to the script
alyvix convert login.py -o portal.alyvix  # another name; --force writes over a file
alyvix convert login.py --report notes.json   # also writes the notes for a program
alyvix convert login.py --as-script       # one node that runs the script as it is
```

With `--as-script` the script is not taken apart: it runs as it is, each action in the browser
is still a measure, and its steps can be changed only in the code (see "Code that calls the
browser library itself" below). Without it the script becomes nodes that can be edited in the
graph, and a step after a failure is reported as `not_executed`.

```text
Wrote login.alyvix: 13 nodes, 1 of them hold code of the script.
  line 16 (kept as code): Lines 16 to 18 of the script have no node: kept as code.
```

```mermaid
flowchart TD
    SCRIPT["Python script"]
    TREE["Syntax tree (ast of the standard library)"]
    STATEMENT["One statement (convert/python.py)"]
    TABLE["Mapping table (convert/mapping.py)"]
    NODES["Nodes and edges in the draft (convert/draft.py)"]
    CHECK{"flow.check: can the graph run?"}
    CODE["code.python node that keeps the statement, with its file under code/"]
    FILE["Test case file, with the notes for the user"]
    SCRIPT -->|"parsed, never run"| TREE
    TREE -->|"statement after statement"| STATEMENT
    STATEMENT -->|"which node does this call?"| TABLE
    TABLE -->|"node type and inputs"| NODES
    STATEMENT -->|"no rule knows it"| CODE
    NODES -->|"checked after each statement"| CHECK
    CHECK -->|"yes: the nodes stay"| FILE
    CHECK -->|"no: the nodes are taken back"| CODE
    CODE -->|"reads and sets variables"| FILE
```

*How a script becomes a test case. Each statement is tried on its own: when the mapping table
and the rules know it, its nodes are added and the whole test case is checked as `alyvix
validate` checks it. Nodes that would not pass are taken back and the statement is kept as
code, so a converted script is always a test case that can run.*

| In the script | In the test case |
| --- | --- |
| `page.goto(...)`, `page.get_by_role(...).click()`, `fill`, `press`, `check`, `select_option`, ... | The web node of the same action; the element as a locator of the node, with `filter`, `nth`, `first`, `last`, frames and nested locators |
| `expect(element).to_be_visible()`, `to_have_text`, `to_have_count`, ..., `expect(page).to_have_title`, and their `not_to_` forms | The assertion node; `re.compile(...)` becomes a pattern |
| `launch`, `new_context(viewport=..., locale=...)` | The engine and the settings of the browser of the test case; the first page is the one a run opens |
| A second page, `with page.expect_popup()`, `page.close()` | `web.new_page`, `web.switch_page` before a step on another page, `web.close_page` |
| `with page.expect_download(): ....click()` | `web.download` |
| `page.once("dialog", lambda dialog: dialog.accept())` | `web.dialog` |
| `timeout=5000` of a call, `set_default_timeout` | The time budget of the node (`timeout_ms`) |
| `name = <value>`, a constant of the module | A variable of the test case, and `data.set_variable` |
| `os.environ["NAME"]`, `os.getenv("NAME", "default")` | A parameter `name`; a secret when its name says so (`password`, `token`, `secret`) |
| An f-string or `+` of texts and variables | A text template (`${name}`) |
| `==`, `<`, `and`, `or`, `not`, `+`, `-`, `*`, `len`, `str`, `int`, `float`, `items[0]` | The pure nodes `compare.*`, `logic.*`, `math.*`, `list.*`, `convert.*` |
| `text = element.inner_text()`, `count()`, `is_visible()`, `page.title()`, `page.url` | The node that reads, then the variable |
| `if` / `else`, `for item in items`, `for index in range(...)`, `while`, `break` | `flow.if`, `flow.for_each`, `flow.for_range`, `flow.while`, `flow.break_loop` |
| `print(...)` | `util.log` |
| `page.wait_for_timeout(500)` | `flow.delay` |
| Each `def test_...(page)` of a pytest file | A group with the name of the test; the browser is closed between two tests, as each test of the plug-in has a context of its own |
| The fixture `browser_context_args` of a pytest file, returning `{"locale": ..., "viewport": ...}` | The settings of the browser of the test case |
| `NAME = os.getenv(...)` at the top of the script | A parameter, given to the variable `NAME` before the first step |
| Anything else: a helper function, `try`, a comprehension, an unusual call | A `code.python` node with the statements as they are |

A code node that is kept gets the variables it reads as inputs and gives back the ones that
the script reads later; its page is `web.raw_page()`, the page of the run; the imports and
the functions of the script that it uses are copied into its file; what it prints goes to the
run log. The command lists each of these nodes with the lines of the script, and says when
one needs a look: it uses something a test case does not have (a fixture, a download object),
or has a `return`. A line at the top of the script that is neither a definition nor a value
(`print(...)`, `logging.basicConfig(...)` before or after the steps) is not in the test case,
and the command says so.

With `--report FILE` the command also writes the notes as one JSON object, for a program that
reads them; the printed lines stay the same. A report file that is already there is refused,
as for `--output`, and nothing is written; `--force` writes over it.

```json
{
  "script": "login.py",
  "counts": {"code": 1, "attention": 0, "info": 0},
  "notes": [
    {"kind": "code", "line": 16, "message": "Lines 16 to 18 of the script have no node: kept as code.", "node": "n9"}
  ]
}
```

`line` is 0 for a note about the script as a whole; `node` is the node of the test case that the
note is about, or null.

`alyvix.convert.python.convert(source)` gives the same result to a program: the document of
the test case, the code files and the notes. `alyvix.convert.script.convert_file(path)` reads
the file first, with the limits of the command (at most 2 MiB, text in UTF-8) and the language
that the ending of its name says. A host of the session protocol gets the same result with the
command `convert`, which writes no file (see `alyvix/spec/session-protocol.md`).

The folder `tests/conversions/` holds scripts as people and the code generator of the library
write them, each with the whole result that the converter must give; the docstring of
`tests/test_convert_fixtures.py` says how to write the expected results again after a wanted
change of the converter.

### Converting a TypeScript or JavaScript script

The same command reads a script in TypeScript or JavaScript; the ending of the file name says
the language (`.ts`, `.js`, `.mjs`, `.cjs`, `.mts`, `.cts`, and `.tsx` or `.jsx` for a file with
tags). Three shapes of script are read:

- a script as the code generator of the library writes it, with `import` or `require`;
- a file of the test runner of the library: `test`, `test.describe`, the hooks, `test.step`,
  `test.use`;
- a journey of Elastic Synthetics: `journey`, `step`, `before`, `after`, `params`.

```sh
alyvix convert login.spec.ts              # writes login.spec.alyvix next to the script
alyvix convert journey.js -o portal.alyvix
```

```mermaid
flowchart TD
    SCRIPT["TypeScript or JavaScript script"]
    PARSER["parse_script of the native module (tree-sitter)"]
    READER["The reader (convert/typescript.py)"]
    TWIN["Syntax tree of the Python script that does the same"]
    PYTHON["The Python converter (convert/python.py)"]
    STUB["code.python node that fails, with the lines as a comment"]
    FILE["Test case file, with the notes for the user"]
    SCRIPT -->|"text, never run"| PARSER
    PARSER -->|"syntax tree"| READER
    READER -->|"await goes, getByRole is get_by_role, options are keyword arguments"| TWIN
    READER -->|"a line that Python cannot say"| STUB
    TWIN -->|"same mapping table, same checks"| PYTHON
    PYTHON -->|"nodes, and code that runs"| FILE
    STUB -->|"listed as: look at this"| FILE
```

*How a TypeScript or JavaScript script becomes a test case. The script is written again as
the Python script that does the same with the synchronous interface of the library, and the
Python converter makes the nodes: the two languages give the same test case for the same
script.*

| In the script | In the test case |
| --- | --- |
| `await page.getByRole('button', { name: 'Buy' }).click({ timeout: 5000 })` | What `page.get_by_role("button", name="Buy").click(timeout=5000)` becomes: see the table above |
| `/sign in/i`, `` `row ${name}` ``, `process.env.NAME`, `items.length`, `===`, `&&`, `!` | A pattern, a text template, a parameter, and the pure nodes |
| `const popupPromise = page.waitForEvent('popup')` ... `await popupPromise` | `web.switch_page` to the new page, as for `with page.expect_popup()` |
| `page.evaluate(() => document.title)` | `web.evaluate` with the text of the function, which the page runs |
| `test('name', async ({ page }) => {...})` | A group with the name of the test, after the names of its `describe`; the browser is closed between two tests |
| `test.step('name', ...)`, `step('name', ...)` of a journey | A group with that name and its measure enabled |
| `test.use({ viewport, locale })` | The settings of the browser of the test case; `...devices['iPhone 13']` is named in a note, to be set by hand |
| `test.beforeEach`, `test.beforeAll`, `before` | At the start of each test, or of the first one |
| `test.afterAll`, `after`, and `test.afterEach` of a file with one test | The Exit graph, which runs whatever happened |
| `test.afterEach` of a file with several tests | At the end of each test; the command says that it does not run when the test fails |
| `params.name` of a journey | A parameter `name` |
| `expect(value).toBe(other)`, `toEqual`, `toContain`, `toBeGreaterThan`, `toBeTruthy` | `assert` in a code node |
| A line without a node that Python can say: `try` and `catch`, an unusual call of the library | A `code.python` node with the line written again in Python. It runs; the command lists it and asks to check that it does the same |
| A line that Python cannot say: a helper of another module, `Promise.all`, a function with statements, `names.map(...)` | A `code.python` node that keeps the lines as a comment and fails until its code is written. The command lists it as "look at this", with the variables the code must give |

A file that is not valid TypeScript or JavaScript is refused with the line of the problem, and
so is a file that is not a script of the library. `alyvix.convert.typescript.convert(source, tsx=False)`
gives the result to a program, in the same form as the Python converter.

### Code nodes

A `code.python` node runs the function that `@node` marks in `code/<node id>.py`, inside the
test case. Its inputs are the arguments after `ctx`, its outputs the keys of the dict that the
return annotation gives:

```python
from alyvix import node, perf, web


@node
def run(ctx, order_id: str) -> {"total": float}:
    web.goto(ctx.params["shop"] + "/orders")
    with perf.measure("search order", warning_ms=2000, critical_ms=4000):
        web.fill(web.placeholder("Order"), order_id)
        web.press("Enter")
        web.expect_url("**/orders/*")
    total = web.get_text(web.test_id("total"))
    return {"total": float(total)}
```

The pins of the node are read from the signature with the `ast` module: the code is never run
to find them. `alyvix validate` and the session tell when the pins of the node and the
signature differ (`code_signature_mismatch`); the types are in
[alyvix/spec/README.md](alyvix/spec/README.md). A `code.script` node runs a whole file as the
main module and has no data pins.

- `ctx.params` gives the parameters (a secret stays a `flow.Secret`), `ctx.variable` and
  `ctx.set_variable` the variables, `ctx.log(message, level)` writes in the log of the run.
- Each call of `alyvix.web` is a span inside the node (`goto shop.example/orders`,
  `fill "Order"`) with the default limits of the test case and the times of the browser.
  `perf.measure(name, warning_ms=..., critical_ms=..., key=...)` (a `with` block or a
  decorator, also as `perf.measured`) is a span that holds the calls inside it, and
  `perf.mark(name)` is a span without a duration. A name that comes back under the same parent
  gets a key (1, 2, ...), unless `key=` gives one. A call that only changes a setting of the
  context (`web.set_geolocation`, `web.route`, `web.clock`, `web.handle_overlay`, ...) is not a
  span, as its node has no measure. `web.get_cookies` and `web.get_storage` give their values
  as `flow.Secret`.
- `perf.measure(..., detail="network")` sets the detail level of the calls of `alyvix.web`
  inside the block; without it they have the level of the code node. The numbers of the level
  are attributes of the span of each call. `perf.watch_request(name, url, method=...,
  warning_ms=..., critical_ms=...)` names the requests of the page as the node
  `perf.watch_request` does: each is a span under the span of the code node.
- A `perf.measure` with a literal name, outside `if`, loops and `except`, is a declared
  measure: when `settings.measures.declared_from_code` is on, the editor shows it before the
  run, and it is `not_executed` when the code stops before it.
- An error of the code fails the node with `code_error` and its place ("The code stopped with
  ValueError at line 11 of code/order.py."); the text of the exception and the trace go only to
  the technical log. A failed call that the code handles stays `failed` on its own span and does
  not fail the node.
- The modules of `code/lib/` can be imported while the node runs; they are forgotten when it
  ends, so two runs in one session never see each other's code.
- The code can import the extra packages that `requirements.txt` of the test case names,
  once they are installed (see "Extra packages" below).

```mermaid
sequenceDiagram
    participant I as flow.Interpreter
    participant N as nodes/code.py: code.python
    participant F as CodeFiles
    participant U as code/order.py: the function of the user
    participant W as web/facade.py and perf/facade.py
    participant R as perf.SpanRecorder
    I->>N: the node runs, with its NodeContext
    N->>F: load: compiled file, function, declared measures (once a run)
    N->>F: importable: code/lib/ on the import path
    N->>U: running_code(ctx): calls the function with ctx and the inputs
    U->>W: web.fill, perf.measure
    W->>R: begin_detail, then end_detail with the browser times
    W-->>U: the result, or WebFailure
    U-->>N: the dict of the outputs, or an exception
    N->>R: on an exception: not_reached with the declared measures
    N->>F: end of the block: the modules of code/lib/ are forgotten
    N-->>I: then, or NodeFailure code_error with the line
```

*One run of a `code.python` node. The facade functions find the node that runs through a
context variable that `running_code` sets, so they work only inside a code node while a test
case runs; anywhere else they raise `RuntimeError`. The recorder keeps the open detail spans of
each node and closes the ones that are left open when the node ends.*

The functions of `alyvix.cv` work in the same way (see "Vision nodes" above).

#### Code that calls the browser library itself

Code can work with the objects of the browser library itself, and it is still measured action
by action. Nothing in the code changes: no import is replaced and no object is wrapped.

| The code | Its browser | Where it runs |
| --- | --- | --- |
| A code node that takes `web.raw_page()`: the current page of the run, as the page object of the library, for what `alyvix.web` has no function for. The code that `alyvix convert` keeps from a script uses it | The browser of the run: the pages, the cookies and the sign-in of the nodes before it | On the thread of the run |
| A whole Python script as the code generator of the library writes it (`with sync_playwright() as playwright: ...`, also with `async_playwright` and `asyncio.run`), in a `code.script` node | A browser that the script starts itself. It has a window only when the run has one (`--headed`), whatever the script asks for | On a thread of its own, while the thread of the run waits |
| A test file for pytest (`def test_login(page): ...`), with its own fixtures and parameter tables, in a `code.script` node | The browser of the pytest plug-in of the library, with the engine of the settings of the test case | The same; pytest runs the tests in the process of the run |

```sh
alyvix convert login.py --as-script   # writes login.alyvix with one node that runs login.py as it is
python -m pip install "alyvix-alpha[pytest]"   # pytest and the pytest plug-in of the library, for test files
```

- **What becomes a span.** An action, a navigation, an assertion of `expect` and a wait: the
  calls that the converter knows as a node without an output
  (`alyvix/convert/mapping.py`). The span has the name of the step of `alyvix.web` that does
  the same (`goto shop.example/orders`, `fill "Order"`, `press Enter`, `assert text
  "#total"`), the default limits of the test case and the time measured in the page. A call
  that only reads (`title`, `inner_text`, `count`, `evaluate`) is part of the time of what is
  around it, so code that polls does not make thousands of spans. `perf.measure` works around
  the calls as around the calls of `alyvix.web`.
- **A timeout** of a call gives a `timed_out` span, and the code gets the error of the
  library, as it was written for. Another error gives a `failed` span. Code that handles the
  error goes on, and its node does not fail.
- **Two calls at the same time** in one code node (`asyncio.gather`): only the first is a
  span, because a node has one innermost span at a time.
- **A script that starts the library itself** is found by reading the file and the modules of
  `code/lib/` that it imports: it uses `sync_playwright` or `async_playwright`. The library
  can start once on a thread, and the thread of the run is the one of the browser of the run:
  so this code gets its own thread, as when Python runs it alone. The functions of
  `alyvix.web` and `alyvix.cv` for the page work with the browser of the run, not with the one
  of the script: in such a file they fail with `browser_apart`, and the message says to use
  another code node. When no other node needs the browser of the run, it is not started.
- **A test file** is a script with a function `test_...` or a class `Test...` at its top.
  Each test is a span named by its test id (`test_search[chromium]`), with the spans of what
  the test and its fixtures do inside. A failed test is a `failed` span with its message
  (`test_failed`), and the next tests still run; then the node fails with `tests_failed` and
  the names of the failed tests. A test that a mark skips is `not_executed`, and the log of
  the run has the reason; so is a test that pytest found and did not come to. A test that
  skips itself while it runs keeps its span, with the reason in the attribute `skipped`. The
  module `conftest` of `code/lib/` is the `conftest.py` of the tests: its fixtures come before
  those of the plug-in (`browser_context_args`). The tests run one after the other in this
  process; the video, the trace and the screenshots of the plug-in are off, because the run
  settings own them. Without the extra the node fails with `pytest_missing` and names it.
- **The settings of pytest** are the file `code/pytest.ini` of the test case, one for all its
  test files: markers (`markers =`), `addopts` with `-m` or `-k`, and the other settings of
  pytest. A test that they deselect does not run and is not in the report, as pytest leaves
  it out of its own reports; the log of the run names it and says why. What the run owns
  stays with the run, whatever the file says: the browser engine, the window, the video, the
  trace and the screenshots of the plug-in, the folder of its output, the capture of the
  output, the import mode, and no cache and no spreading of the tests over processes. The
  options of the run come after `addopts`, so they win; when pytest does not accept the
  file (an option of a plug-in that is not there, such as `-n`, a value that pytest does not
  know, a line it cannot read), the node fails with `tests_invalid` and a message that names
  the option and says to take it out of the file. A `pyproject.toml` is not read: its
  section `[tool.pytest.ini_options]` goes into `code/pytest.ini` as the section `[pytest]`.
- **Secrets.** A call that gives an element a text equal to a secret of the run is treated
  as `web.fill` treats it: the element is covered in the pictures of its page, and shows dots
  while the run records a video or a trace, in the browser of the run and in one that the
  code started. A secret that goes to the page without an element (`page.keyboard.type`)
  cannot be hidden there: the video and the trace of that run are not stored, and the log
  says so. The names of the spans are masked like every text of the report.
- **The pictures of the node.** The browser of a script is gone when its node ends. The
  picture of a failure is taken when a call of the library fails, when a test fails, or
  when the library stops because of an error of the script; the picture of a node that ends
  well (`screenshots.on_success`) is taken before the last page of the script closes. Both
  have the secrets covered.
- **The recordings of the run** have the browsers that the code starts itself, as they have
  the browser of the run: the video of each page (`video.webm`, `video-2.webm`, ... in the
  order the videos began, with the moment of the first picture of each), and one network log
  and one diagnostic trace for the whole run, which the trace viewer of the library opens.
  This is so for a script, for a test file (pytest gives each test a page of its own, so
  each test has its video) and for a context that a code node makes on the browser of the
  run. A context that the code leaves open is closed before its browser closes or the
  library stops, so its recordings are complete. A page that showed a secret in clear drops
  the video and the trace, as in the browser of the run. Code that asks the library for a
  video or a network log itself keeps what it asked for; code that starts a trace of a
  context itself keeps its trace, and the trace of the run does not have that context (the
  log of the run says so). What the run does for the recordings (the video of a page that
  waits for its first picture, the end of a trace) is part of the time of the script node,
  not of the spans of its actions.
- **A breakpoint of an IDE** stops inside a test file as in any code file. A debug run gives
  pytest the files that it wrote into the workspace (`code/<node>.py`, `code/pytest.ini`),
  so the lines that the IDE marks are those of the file that runs. Nothing else is written
  into the workspace: the conftest is loaded from `code/lib/conftest.py` of the workspace and
  given to pytest as a plug-in, so a line marked in it stops the run too.
- **The version of the library** is the one inside the Alyvix environment, not one of the
  script.

```mermaid
sequenceDiagram
    participant U as Code of the test case
    participant L as Browser library (client)
    participant H as web/library_hook.py
    participant P as Page with timing.js
    participant R as perf.SpanRecorder
    U->>L: page.get_by_label("User").fill("anna")
    L->>H: ChannelOwner._wrap_api_call: every call of the public interface
    H->>H: name of the call from the stack, parameters, mapping table
    H->>P: internal call: start mark of the timing
    H->>R: begin_detail: fill "User"
    H->>L: the call itself, unchanged
    L-->>H: the result, or the error of the library
    H->>P: internal call: end mark, the time of the action in the page
    H->>R: end_detail with the browser time, or failed, or timed_out
    H-->>U: the result, or the same error
```

*One call of the code on the library. `library_hook.install` puts one function around the
place where the client of the library begins every public call, of its synchronous and of its
asynchronous interface, once for the process. A call made from a file of the `alyvix` package
is a step of `alyvix.web`, which measures itself: the hook leaves it alone, so no step is
measured twice. The hook uses names inside the library; the exact version in `pyproject.toml`
and `tests/test_library_hook.py` guard them
(see [docs/browser-library-coverage.md](docs/browser-library-coverage.md)).*

```mermaid
flowchart LR
    NODE["nodes/code.py: code.script"]
    FILES["CodeFiles.load: reads the file"]
    SAME["exec on the thread of the run"]
    APART["flow/code.py run_apart: a thread of its own"]
    PYTEST["nodes/pytest_run.py: pytest.main with the plug-in of ours"]
    SETTINGS["code/pytest.ini of the test case"]
    SCRIPT["exec of the script: sync_playwright or asyncio.run"]
    HOOK["web/library_hook.py"]
    RECORDER["perf.SpanRecorder"]
    NODE -->|"load"| FILES
    FILES -->|"neither tests nor a start of the library"| SAME
    FILES -->|"uses sync_playwright or async_playwright, or has tests"| APART
    APART -->|"a test file"| PYTEST
    SETTINGS -->|"markers, addopts: before the options of the run, which win"| PYTEST
    APART -->|"a plain script"| SCRIPT
    PYTEST -->|"one span for each test: begin_detail, end_detail, not_reached"| RECORDER
    PYTEST -->|"the calls of the tests and of the fixtures"| HOOK
    SCRIPT -->|"the calls of the script"| HOOK
    SAME -->|"the calls on web.raw_page()"| HOOK
    HOOK -->|"one span for each action: begin_detail, end_detail"| RECORDER
```

*How a `code.script` node runs its file. The choice is made by reading the file, never by
running it. The thread of the run waits for the thread of the script, so the spans of a run
still come one after the other, on one clock.*

```mermaid
sequenceDiagram
    participant U as Code of the test case
    participant L as Browser library (client)
    participant H as web/library_hook.py
    participant C as web/code_browser.py
    participant S as web.WebSession
    participant N as session/runner.py
    U->>L: browser.new_context() or browser.new_page()
    L->>H: run_before_create_browser_context(options)
    H->>C: record(options): video folder, network log file
    L->>H: run_after_create_browser_context(context)
    H->>C: created(context): start the trace, watch the pages
    C->>L: internal calls: tracing.start, screencast.start for the first picture
    U->>L: page.goto(...), page.click(...)
    H->>C: ready(page) before the call, checked(page) after it
    C->>S: reveal() when a page shows a secret in clear
    U->>L: context.close(), browser.close(), or the end of "with sync_playwright()"
    L->>H: run_before_close_browser_context(context)
    H->>C: closing(context): last check, tracing.stop, end marks of the videos
    C->>S: code_films, code_traces, code_network_logs
    N->>S: videos, code_traces, code_network_logs at the end of the run
    N->>N: one network.har and one diagnostic.zip, masked, into the report
```

*What the run records of a context that the code makes. The library tells its own listeners
when a context is about to be made, when it was made and before it closes; `browser.close()`
and the stop of the library do not tell the last one, so the hook closes the contexts that
are still open before them. `code_browser` works with the objects inside the library, which
are the same for the synchronous and the asynchronous interface. The start of a video is
found as for the browser of the run (see "Screenshots and artifacts of a run").*

#### Extra packages

A test case names the Python packages that its code needs in `requirements.txt`: one
package on a line, with one exact version (`requests==2.32.3`). `alyvix validate` and the
editor show a line that is written in another way as a problem.

```mermaid
flowchart TD
    FILE["requirements.txt of the test case"]
    PINNED["testcase.pinned: name==version of each line"]
    INSTALL["packages.install, from alyvix packages install FILE"]
    PIP["pip of this environment, a process of its own"]
    FOLDER["data folder of Alyvix, or ALYVIX_PACKAGES_DIR: packages/hash of the list"]
    RUN["session.Run"]
    CODE["CodeFiles.importable: the code of a node"]
    FILE -->|"its lines"| PINNED
    PINNED -->|"the list, only when a person asks"| INSTALL
    INSTALL -->|"starts with --target and --only-binary"| PIP
    PIP -->|"writes a folder that gets its name when it is whole"| FOLDER
    PINNED -->|"the list, at the start of a run"| RUN
    RUN -->|"looks for the folder: packages_missing without it"| FOLDER
    RUN -->|"gives the folder"| CODE
    CODE -->|"last entry of the import path while the code runs"| FOLDER
```

*From the list of a test case to the packages that its code imports. Only the command
installs; a run only looks for the folder.*

- **A run installs nothing.** `alyvix packages install FILE` installs the list of a test
  case, with what the packages depend on, into a folder of the per-user data folder of
  Alyvix. The name of the folder is a hash of the list and of the interpreter: test cases
  with the same list share it, and a list that changed has another folder. A run of a test
  case whose folder is missing is refused (`packages_missing`). The variable
  `ALYVIX_PACKAGES_DIR` names another folder for every list, in place of `packages` of the
  data folder, for the command and for the runs alike; a relative folder is not used. A
  runner of the server sets it, because each of its runs has per-user folders of its own.
- **Checked by hash.** With `--hashes FILE`, a JSON object with a list of the SHA-256 values
  of the files of each package (`{"requests==2.32.3": ["<64 lowercase hexadecimal
  digits>"]}`, 1 to 256 values; a package with compiled code has a file for each system and
  version of Python), every package of the list must have its hashes, `pip` runs in its
  hash-checking mode (`--require-hashes`) and with `--no-deps`: it takes a file with one of
  the hashes of its package, a file with another hash is not installed, and no package
  outside the list is, not even what the listed ones depend on, so the list names those too.
  Without a test case file the list is the names of the file of the hashes, read as the
  lines of a `requirements.txt`: the folder is the one that a test case with the same
  packages finds, so a runner can install a list before a run needs it. A name must be
  written as the package index writes it (`ruamel-yaml==0.18.6`, not `Ruamel_Yaml==0.18.6`).
  Exit code 0 when the packages are installed, 1 when they could not be (no package index, a
  package it does not have), 2 when the test case file or the file of the hashes cannot be
  used, 3 when a file has none of the hashes of its package, 4 when the installer did not end
  in time (30 minutes).
  In every case but 0 the folder is not made. A folder that was installed with the check of
  the same hashes is used as it is (it holds the file `alyvix-hashes.sha256`); a folder that
  was installed without hashes, or with other hashes, is installed again and gives its place
  to the new one. Without `--hashes` a folder that is there already is used as it is.
- **What can be asked for.** Only packages of the package index that the settings of `pip`
  on the machine name, by name and exact version. A line cannot hold an option, an address
  or a folder, so a test case file cannot send the installer anywhere else. Only built
  packages (wheels) are taken: nothing of a package runs while it is installed. The
  installer is started so that a `pip.py` in the folder the command is called from is never
  taken for it.
- **The runtime comes first.** The folder is the last entry of the import path, and only
  while the code of a node runs: a package of the list cannot replace a module of Alyvix,
  of its own packages or of Python. A package that needs another version of something the
  runtime has gets the version of the runtime.
- **One list for a process.** The modules that the code imported stay loaded. When the
  list of the test case changed after its code ran, the next run in the same session is
  refused (`packages_changed`) until the session is started again.
- **Limits.** Without `--hashes`, the packages that the listed ones depend on are not
  pinned, and no hash of a package file is checked. A package that has only a source
  distribution cannot be
  installed. The environment of the runtime needs `pip`, as a virtual environment has it.
  The folders of lists that no test case uses any more are not removed.

#### A breakpoint in the code

In a debug run of a session the user stops the code of a node on a line, in their own IDE.

```mermaid
sequenceDiagram
    participant H as Host (Studio)
    participant S as session.Server
    participant R as session.Run (thread of the run)
    participant B as code_debug.CodeBreakpoints
    participant D as debugpy (in the runtime process)
    participant I as IDE of the user

    H->>S: set_breakpoints (code: code/n7.py, line 11)
    H->>S: debug (options, workspace)
    S->>R: RunOptions.workspace, code_breakpoints
    R->>R: _check_out: writes code/ into the workspace folder
    R->>B: with CodeBreakpoints: a line monitor (sys.monitoring)
    Note over R,B: the code runs under the file names of the workspace, no debugger is loaded
    B->>D: marked line reached: listen on a loopback port (once a process)
    B->>R: tell attach (file, line, port)
    R--)H: event debug.attach
    H->>I: opens the file on the line, the user attaches to the port
    I->>D: attach (Debug Adapter Protocol)
    B->>D: suspend the thread in the frame of the code
    R--)H: event paused (reason code_breakpoint)
    D-->>I: stopped on the marked line
    I->>D: step or continue
    R--)H: event resumed
```

*A breakpoint in the code of a `code.python` or `code.script` node, or of a module of
`code/lib/`. The run carries no debugger: the line monitor asks to be called no more for every
line that is not marked, so the other lines cost nothing after their first run. The debug
server listens on the loopback address only, on a port that the operating system chooses, from
the first marked line that is reached until the process ends; an IDE that stays attached is
used again without a new `debug.attach`. The wait for the IDE and the time on the marked line
are in no measure, no budget and no timeout (`Run._off_the_clocks`); what the user does in the
IDE after the first step is time of the node. `alyvix run` and a server never start a debug
server: only the `debug` command of a session with a workspace folder does. A marked line
stops on the thread of the run and on the thread of a script that starts the browser library
itself (`alyvix.flow.code.run_apart`), which is also the thread of the tests of a test file:
pytest runs the test file of the workspace, so a marked line of a test stops there. Other
threads that the code starts are not stopped.*

The public call of the debugger for "break here" stops one line late and in the calling
function, so `code_debug._suspend` uses two functions of the debugger that are not public.
The version of `debugpy` is pinned exactly in `pyproject.toml`, and
`tests/test_code_breakpoints.py` plays the IDE against a real session process: it fails when
an upgrade changes those functions.

## Project structure

```text
alyvix/                    Python package
  __init__.py              public names and version
  __main__.py              python -m alyvix
  _native.pyi              types of the extension module
  cli/                     the alyvix command: --version; a module for each command
                           (run.py, validate.py, convert.py, report.py, session.py,
                           browsers.py, packages.py); upload.py: sending a report to
                           a server;
                           options.py: what every command has; terminal.py: texts of
                           files and pages made safe to print
  packages.py              the extra Python packages of the code: their folder, install
  convert/                 python.py: a Python script of the browser library as a test case;
                           typescript.py: a TypeScript or JavaScript script, written again
                           as the Python one; script.py: reading a script file and
                           choosing its language;
                           mapping.py: which node does what a call of the library does;
                           draft.py: the test case while it is written
  testcase/                load and save test case files; migrations.py: older formats and nodes;
                           pictures.py: the definition screenshots in the stores of the file
  report/                  write the report file of a run, read one back
  flow/                    program.py, values.py, interpreter.py, postdominators.py, errors.py:
                           running the graphs; pins.py, validation.py: checking them before;
                           code.py: reading the code files of code nodes
  nodes/                   implementations of the node types: flow.py, data.py, numbers.py,
                           text.py, util.py, perf.py, web.py, code.py, vision.py;
                           pytest_run.py: a test file for pytest as the script of a node
  perf/                    recorder.py: the spans, values and log lines of a run;
                           facade.py: perf.measure, perf.mark, perf.watch_request for the
                           code of the user
  web/                     session.py, actions.py, locators.py, errors.py, browsers.py,
                           details.py, timing.js: the browser; facade.py: alyvix.web for the
                           code; library_hook.py: the measures of code that calls the
                           browser library itself; code_browser.py: the video, the network
                           log and the trace of the browsers that such code starts;
                           user_actions.py, user_actions.js: what a user does in the
                           pages, for a recording; inspector.py, inspector.js: the locators
                           that find an element, and the outline of a page
  session/                 runner.py: one run of a test case; record.py: one recording, and
                           the nodes of its actions; live.py: the recordings and the
                           inspector of one browser; code_debug.py: breakpoints in the
                           code of a debug run; protocol.py, server.py: the protocol of a
                           host program
  cv/                      search.py: searches, objects, text rules on page pictures; page.py:
                           watch the page; errors.py; facade.py: alyvix.cv for the code
  ocr/                     the text logic of Alyvix 4 (patterns, numbers, dates, maps);
                           tessdata/: the language data of Tesseract for English, German,
                           French and Italian, the files of Alyvix 4
  spec/                    the file formats, see alyvix/spec/README.md; inside the package
                           because the descriptors and the schemas are needed at run time
    __init__.py            descriptors, schemas, validator_for: reading them
    archive.md             the archive file: entries, refusals, writing, hashes
    schemas/               JSON Schemas of the files inside a test case and a report archive
    nodes/                 descriptors of every node type
    fixtures/              valid examples, their archive files, and documents that must be
                           refused; not in the wheel
native/                    Cargo workspace
  crates/alyvix-format     test case and report archives (also used by the server)
  crates/alyvix-imgstore   screenshot store codec (also used by the server)
  crates/alyvix-py         PyO3 bindings: the alyvix._native module (archive.rs, store.rs,
                           vision.rs; syntax.rs: the parser of TypeScript and JavaScript)
  crates/alyvix-vision     safe API of the vision: screenshots, searches, OCR engines (one
                           for each thread), objects of a main and its subs
  crates/alyvix-vision-sys build script (Conan, the C++ kernels, link lines) and the C
                           interface of the kernels as Rust declarations
  cpp/alyvix_kernels/      C++ kernels over OpenCV and Tesseract, with a C interface
  conan/                   conanfile.txt, conan.lock and the profiles of the five targets
  deny.toml                allowed licenses and advisory checks of the Rust dependencies
.cargo/config.toml         static C runtime for the native code on Windows
docs/                      browser-library-coverage.md: what of the browser library is reached, and how
                           native-build.md: how the vision kernels and their libraries are built
                           debugging.md: Python, Rust and C++ in one debugging session
.vscode/launch.json        the debugging configurations of docs/debugging.md
tests/                     Python tests
  conversions/             scripts of the browser library with the result of their conversion
  installation/            the installation test: run.py, and the test case it runs (testcase.json,
                           logo.png, page.html)
tools/golden/              the golden corpus of the vision: pages, screenshots, definitions and
                           the answers of Alyvix 4, with the tools that write them;
                           text_cases.json: answers of the text logic of Alyvix 4
.github/workflows/ci.yml   checks on Windows, Linux and macOS
.github/workflows/test-repeat.yml  the Python tests five times on each system, for a push to
                           a branch repeat/...: finds a test that fails only sometimes
.github/workflows/wheels.yml  the wheels of the five targets, on demand and for version tags
```

## Testing

All commands run from the repository root, inside the development environment.

| Check | Command |
| --- | --- |
| Python format | `ruff format --check .` |
| Python lint | `ruff check .` |
| Python types | `mypy` |
| Python tests | `pytest` |
| Python advisories | `pip-audit --local --skip-editable` |
| Rust format | `cargo fmt --manifest-path native/Cargo.toml --all --check` |
| Rust lint | `cargo clippy --manifest-path native/Cargo.toml --all-targets --locked -- -D warnings` |
| Rust tests | `cargo test --manifest-path native/Cargo.toml --locked` |
| Rust licenses and advisories | `cargo deny --manifest-path native/Cargo.toml check` |
| Installation test | `python tests/installation/run.py` |

The web tests (`tests/test_web_*.py`, also `tests/test_web_code.py` for the calls of
`alyvix.web` from a code node, and `tests/test_vision_nodes.py`) start a real headless browser
against a small server on the same machine (`tests/conftest.py`); they fail when the browser
binaries are not installed. `tests/test_vision_golden.py` runs the golden corpus through
`alyvix.cv` and `alyvix.ocr` (see [tools/golden/README.md](tools/golden/README.md)).

`tests/test_packages.py` starts the real installer of packages. It takes them from a folder
of the test, so it needs no network, and it fails in an environment without `pip`.

The installation test builds the wheel of the source tree (or takes the one in the folder it
is given), checks that it holds the package with its descriptors, schemas, language file and
one native module and nothing else, and installs it alone in a new virtual environment in a
temporary folder. With the `alyvix` command of that environment it installs the browser
(`--with-deps` also installs the system packages of the browser on Linux) and runs a test case
with one web node and one vision node against a page that it serves on this machine. The
first build takes minutes: it compiles the Rust workspace in release.

The continuous integration runs the same commands on Windows and Linux, after it installed the
browser with `alyvix browsers install`, and the installation test on Windows and Linux.
The Rust checks run on macOS too, and there and on the other two systems they also build the
release profile, so the vision kernels and their libraries are built in both profiles on the
three systems. The wheels of the five targets are built, and each one is tested with the
installation test on a machine of its target, only on demand and for version tags (see
[docs/native-build.md](docs/native-build.md)).

## Security

What the runtime trusts and what it does not, what stops each known way of misuse (a file
that somebody else made, a page, a package, a server) and the limits that remain are in
[SECURITY.md](SECURITY.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). Every source file starts with its SPDX lines; a test
checks this.

The Rust dependencies have licenses that can be combined with it; `native/deny.toml` lists them
and the continuous integration checks them. One dependency brings C sources: the crate
`libwebp-sys` holds libwebp, which has a BSD 3-Clause license.

The Python dependencies are in `pyproject.toml`, each with the reason it is there; `debugpy`,
the debugger that an IDE attaches to, has the MIT license.

The package holds the language data of Tesseract for English, German, French and Italian
(`alyvix/ocr/tessdata`), under the Apache License 2.0; `COPYING` in that folder is its note.
