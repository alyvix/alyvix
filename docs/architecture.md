<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Architecture in depth

How the parts of the runtime work inside: the packages, the files, the interpreter, the
sessions with a host, the recordings and the way secrets are kept out of every output. The
overview is in the [README](../README.md#architecture).

## Packages and crates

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
        OCR["alyvix.ocr: the text logic of Alyvix 3, language data"]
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
    OCR -->|"Language, Word"| NATIVE
    VISION -->|"calls the kernels through the C interface"| VISIONSYS
    SERVER -->|"path dependency on a checkout of this repository"| FORMAT
    SERVER -->|"path dependency on a checkout of this repository"| IMGSTORE
```

*The packages that run a test case and how they depend on each other; the session, the
converter and the extra packages are in the overview of the README. The graph interpreter is Python; heavy work (archives, screenshot
encoding, vision and text reading) is Rust, reached through the single extension module
`alyvix._native`, which releases the GIL during the long calls. The two format crates have no
Python dependency because the server uses them too. `alyvix-vision` is the safe interface over the
kernels of `alyvix-vision-sys`, and the bindings of `alyvix-py` (`vision.rs`) give it to Python;
[docs/native-build.md](native-build.md) says how they are built. What a text means
(patterns, numbers, dates, maps) stays Python, in `alyvix.ocr`, as it is in Alyvix 3.*

## Test case files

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
current ones, in memory: a node migration can give its output pins other names, and the edges
of its graph follow; for a pin that is gone it says the value the pin always gave, and the
inputs it fed keep that value as their own. A session does the same for the copy of the test
case inside a report that it opens, so a report of an older Alyvix shows with the pins of
today. `save` writes a document again only when it changed, so a file that is loaded and
saved keeps its bytes; the native module writes the hashes into the manifest (`seal`).
A failed save leaves the old file as it was.*

## The archive and screenshot crates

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
content. The rules are in [alyvix/spec/archive.md](../alyvix/spec/archive.md).*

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
[alyvix/spec/imgstore.md](../alyvix/spec/imgstore.md).*

## The interpreter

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
waited longer than its `timeout_ms`, or than what was left of the budget of a group around it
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

## Sessions with a host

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
[alyvix/spec/session-protocol.md](../alyvix/spec/session-protocol.md). The thread that reads the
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
has nothing to look for yet. The problems of the other nodes do not refuse such a run either:
`Run` gives them to the interpreter (`Interpreter(unfit=...)`), and a node with a problem
fails with `node_invalid` when the flow reaches it. While it waits, the thread of the run does what
the other threads ask through a queue: it reads and sets variables and reads pins on the
`Scene`, records, and gives the inspector its turns. The wait is off every clock: the recorder
of the measures stands still (`SpanRecorder.off_the_clock`) and so does the clock of the
budgets and timeouts of the interpreter. A request to end the run ends the wait, and from
then on the run waits no more.*

## Recordings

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
function moves: [docs/browser-library-coverage.md](browser-library-coverage.md) lists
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

## Secrets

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

## The wheel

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
