# Session protocol

One runtime process runs one test case. The program that starts it is its **host**: the editor, the
server, or an extension. The host and the runtime talk with the messages described here. The
`alyvix run` command of a terminal uses the same code inside one process and needs no host.

The schemas of every message are in
[`schemas/session-protocol.schema.json`](schemas/session-protocol.schema.json). This document says
how they are used.

## Transport

- The host starts `alyvix session --stdio` and owns its standard input and output. No network port
  is opened.
- Messages are JSON-RPC 2.0 objects in UTF-8. Each one is sent as a header and a body, as in the
  Language Server Protocol:

  ```text
  Content-Length: 87\r\n
  \r\n
  {"jsonrpc":"2.0","id":1,"method":"initialize","params":{...}}
  ```

  `Content-Length` is the number of bytes of the body. No other header is used.
- Standard error carries nothing of the protocol. The runtime may write diagnostics there; a host
  stores or drops them and never parses them.
- A **command** is a request of the host: it has an `id` (a whole number, growing) and gets exactly
  one response. An **event** is a notification of the runtime: it has no `id` and gets no answer.
  The runtime sends no requests; the host sends no notifications.
- Secrets travel only in the `secrets` property of `run` and `debug`. They are never on the command
  line, in the environment or in an event.
- Files of the machine travel only as paths in the `files` property of `run` and `debug`, one for
  each file parameter of the test case. The runtime copies each file into the working folder of
  the run before the first node, and the test case gets the path of the copy: a path that the
  test case writes itself is refused by the node that reads it (`file_not_allowed`). A host lets
  the user choose the file; it never takes a path from the test case.

## A session

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime process
    H->>R: initialize (protocol version, host name)
    R-->>H: result (protocol version, runtime version, capabilities)
    H->>R: load (path of the .alyvix file)
    R-->>H: result (testcase, layout, code, problems)
    H->>R: run (arguments, secrets, options)
    R-->>H: result (run id)
    R--)H: event run.started
    loop for each node
        R--)H: event node.started
        R--)H: event span.started (a node that is measured)
        R--)H: event value.changed, log, screenshot.captured
        R--)H: event node.finished
        R--)H: event span.finished (a node that is measured)
    end
    R--)H: event run.finished (exit, report path)
    H->>R: shutdown
    R-->>H: result
    Note over R: the process ends
```

_A plain run. The answer to `run` comes at once with the run id; everything that happens during the
run arrives as events, and `run.finished` is always the last event of a run._

## States

```mermaid
stateDiagram-v2
    [*] --> Created
    Created --> Idle: initialize
    Idle --> Idle: load, convert, save, validate, set_breakpoints
    Idle --> Running: run, debug
    Running --> Paused: breakpoint, step done, pause, the node of until is over
    Paused --> Running: resume, step_over, step_into, step_out
    Paused --> Recording: record.start
    Idle --> Recording: record.start
    Recording --> Paused: record.finished (after a run)
    Recording --> Idle: record.finished (new recording)
    Running --> Idle: run.finished
    Paused --> Idle: stop or break, then run.finished
    Idle --> [*]: shutdown
```

_The states of a session and the commands that change them. A command that is not allowed in the
current state gets an error with the code `wrong_state`. Inspecting (`inspect.start`) is possible
whenever a browser is open: in `Paused` and in `Recording`._

- `initialize` must be the first command. When the host asks for a protocol version the runtime
  does not speak, the answer is the error `protocol_version_not_supported` and the process ends.
  This document describes protocol version 1.
- `stop` ends the run and still runs the `exit` graph. `break` ends it and runs `fail`, then
  `exit`. Both are answered at once; the run is over when `run.finished` arrives. A wait of the
  test case ends at once. An action of the browser that runs cannot be taken back: the run ends
  when the action returns, at the latest when the time of its node is over. A node that fails
  after the request does not make the run a failed one: the run was stopped.
- `debug` is `run` with breakpoints (see "Debugging"). With `until`, a run waits after that
  node, when the node ended well: the event `paused` with the reason `until` says so. This is
  how "record from here" brings the browser to the right place before `record.start`. A run that
  never reaches the node, or where the node fails, ends as any other run, without `paused`.
  With `until_before` as well, the run waits before that node instead, with the same event, and
  the node never starts: what is wrong with that node does not refuse the run, and when the
  host lets the run go on, the run ends as a stopped one. This is how an editor takes the
  picture of the page for a vision node that has no components yet. Such a run is not refused
  for the problems of other nodes either, because it may never come to them: a node with a
  problem fails when the flow reaches it, with the code `node_invalid` and a sentence that
  names the node and says its problem. A problem of a graph or of the test case as a whole
  (one that belongs to no node) still refuses the run.
- A recording ends with the event `record.finished`: after `record.stop`, when the user ends it
  in the page or closes the browser, or when the browser cannot start. `record.stop` is
  answered at once, as `stop` is.
- `shutdown` in any state stops what is running, closes the browser and ends the process. A host
  that gets no answer within its own time limit kills the process tree.

## Commands

| Command | Allowed in | What it does |
| --- | --- | --- |
| `initialize` | Created | Agrees on the protocol version; returns versions and capabilities |
| `load` | Idle | Opens a test case or a report file and returns its content as JSON |
| `convert` | Idle | Reads a script of the browser library and returns it as a new test case, with the notes of the conversion; writes nothing |
| `save` | Idle, Paused, Recording | Writes the test case file from the JSON the host sends |
| `validate` | any | Full validation of the loaded test case, or of the one sent; lists problems, required capabilities, the measures declared in code and, in `code_pins`, the pins that the file of each `code.python` node has (an editor writes them into the config of the node when the code changed) |
| `run` | Idle | Starts a run |
| `debug` | Idle | Starts a run that stops at breakpoints |
| `pause` | Running | Pauses before the next node |
| `resume`, `step_over`, `step_into`, `step_out` | Paused | Continue |
| `stop`, `break` | Running, Paused | End the run (see above) |
| `set_breakpoints` | any | Replaces all breakpoints: nodes, and lines of code files |
| `get_variables`, `set_variable`, `evaluate_pin` | Paused | Read and change values |
| `record.start`, `record.stop` | Idle, Paused / Recording | Recording of browser actions as nodes |
| `inspect.start`, `inspect.stop` | Paused, Recording | Picking of elements in the page |
| `inspect.pick` | Paused, Recording | Candidates for the element at a point, or of a row of the outline |
| `inspect.test_locator` | Paused, Recording | Counts and highlights the matches of a locator |
| `inspect.outline` | Paused, Recording | The accessibility tree of the page, as rows |
| `screenshot.read` | Idle, Running, Paused, Recording | Writes a definition screenshot of the loaded test case as a PNG file |
| `report.picture` | Idle, Running, Paused, Recording | Writes a picture of the report loaded last as a PNG file: a screenshot of the run, or a definition screenshot of the test case that ran |
| `report.artifact` | Idle, Running, Paused, Recording | Writes an artifact of the report loaded last (a video, for example) as a file |
| `report.network` | Idle, Running, Paused, Recording | The network log of the report loaded last, as rows of a table |
| `capture.screenshot` | Paused, Recording | Takes a picture of the page for a vision node |
| `capture.report` | Idle, Paused, Recording | Takes a picture of a step of a report file for a vision node |
| `vision.suggest` | Idle, Paused, Recording | Proposes boxes on a picture for the components of a vision node |
| `vision.test` | Idle, Paused, Recording (the current page: Paused, Recording) | Tries the components of a vision node on a picture |
| `shutdown` | any | Ends the process |

The runtime keeps the test case it loaded. The editor works on the JSON it received and sends it
back with `save`, or with `validate` to check an edit that is not saved yet. A run always uses the
last test case that was loaded or saved.

`save` keeps the entries of the loaded file that the host does not send (screenshots, assets)
and its identifier. With `new_identity` the file is a copy with a new identifier. With `fresh`
the test case is one that the host made from nothing: the file gets a new identifier and takes
no entry of the loaded test case.

**Converting a script.** `convert` reads a script of the browser library (`path`) and gives
the test case that does the same, as `alyvix convert` writes it: a Python script or pytest
file, a TypeScript or JavaScript script, a file of the test runner of the library, a journey of
Elastic Synthetics. The ending of the file name says the language: `.ts`, `.mts`, `.cts`, `.js`,
`.mjs`, `.cjs`, and `.tsx` or `.jsx` for a file with tags, are TypeScript or JavaScript; any
other ending is Python. The script is read, never run. With `as_script` a Python script, or
a test file for pytest, is not taken apart: the test case has one `code.script` node that runs
it as it is, and each action in the browser is still a measure of the run. A TypeScript or
JavaScript script cannot run as it is (`script_invalid`).

- The answer has the parts of the answer of `load` that a test case without a file has:
  `testcase`, `layout` (no node is placed: the editor lays out the graphs), `code` and
  `problems`. `notes` says what the user should know, in the order the converter found it:
  `kind` is `code` (lines kept as code), `attention` (something to look at before the test case
  is used) or `info`; `line` is the line of the script, 0 for the script as a whole; `node` is
  the node that the note is about, or null.
- `convert` changes nothing: it writes no file, and the loaded test case stays the one that
  `save`, `validate` and `run` work on. A host treats the answer as a test case that it made
  from nothing: it saves it with `fresh`, and a run needs that save first, as for any new test
  case.
- The script is read with the limits of the command line: a file of more than 2 MiB, or one
  that is not text in UTF-8, is refused with `script_invalid`, and so is a script that cannot
  become a test case (not valid in its language, not a script of the library). The message
  says what is wrong and what to do. A path that cannot be used is `file_not_found` or
  `file_not_readable`.

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime (Server)
    participant S as Script file

    H->>R: convert (path of the script)
    R->>S: reads at most 2 MiB, never runs it
    R-->>H: result (testcase, layout, code, problems, notes)
    Note over H: the user looks at the notes and edits the new test case
    H->>R: save (path, testcase, layout, code, fresh)
    R-->>H: result (manifest)
```

_A script that the user drops on the editor. Only `save` writes a file, and only from then on
is the converted test case the one that the runtime keeps._

**Python packages of the code.** `requirements` is the text of `requirements.txt`, the list
of the extra packages that the code nodes import (`archive.md` says how a line is written).
`load` gives it when the file has one. `save` with `requirements` writes it, or takes it out
of the file when the text is empty; without `requirements` the file keeps what it has.
`validate` checks the text that it gets with a test case, or the one of the loaded test
case: a line that cannot be used is the problem `requirements_invalid`.

A run installs nothing. The packages of a list are installed by a command of their own,
`alyvix packages install FILE`, which a host starts as a process after it asked its user.
They go into a folder of the per-user data folder of Alyvix that is named by a hash of the
list and of the interpreter, so a list that changed never finds the packages of the old
one. `run` and `debug` are refused with `packages_missing` when that folder is not there.
While the code of a node runs the folder is the last entry of the import path: a package
of the list cannot take the place of a module of the runtime or of Python. The modules
that the code imported from there stay loaded in the process, so after the list changed
the next run is refused with `packages_changed` until the host starts the runtime again.

**Definition screenshots.** A node names its picture with `screenshot_id`. The pictures are in
the file, not in the JSON that the host holds, so they travel as files of the session folder: a
folder that the runtime makes for the session and removes when the session ends.

- `save` with `screenshots` says which screenshots the file has from now on. An entry with only
  an `id` keeps a screenshot of the file. An entry with a `path` is a new one: the picture of a
  `record.action` event, with the `context` and the `control_rect` that the event gave. A
  screenshot of the file that the list does not name is removed. Without `screenshots` the file
  keeps what it has.
- A save never fails for a picture. The runtime reads a `path` only when it is a file of the
  session folder; a new picture with another path, or one whose file is gone, counts as a kept
  `id`: the file keeps the picture it has under that id. A kept `id` that the file does not
  have is left out. The answer gives the index of the screenshots that the file has now, so
  the host sees what was stored.
- `screenshot.read` rebuilds one screenshot of the loaded test case and writes it as a PNG file
  in the session folder. It is the way to show a picture of a file that was loaded.

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime (Server)
    participant F as Session folder
    participant A as Test case file

    R--)H: event record.action (node, screenshot: path, context, control_rect)
    Note over R,F: the PNG is in the session folder
    H->>R: save (testcase, layout, code, screenshots: [{id}, {id, path, context}])
    R->>F: reads each new PNG
    R->>A: writes a new store, index.json and the documents
    R-->>H: result (manifest, screenshots: the index)
    H->>R: screenshot.read (id)
    R->>A: rebuilds the frame of the store
    R->>F: writes screenshot-<id>.png
    R-->>H: result (path, width, height)
```

_How a recorded picture gets into the file, and how the host gets a stored one back. Pictures
never travel inside a message: only paths of the session folder do._

**Templates.** The template of an image component of a `vision.object` is a part of the
definition screenshot of its node, and `save` cuts it. The host sends no template: it gives the
component a box (`rect`) and a file name (`image.template`, a plain name such as `n7_c1.png`).

- For every image component of a node whose screenshot the file has, the box is written without
  loss as `assets/templates/<image.template>`. The template follows the box and the picture: a
  moved box, or a new picture under the same `screenshot_id`, gives a new template at the next
  `save`.
- A component of a node without a screenshot in the file, or with a box that is not whole on
  its picture, keeps the template that the file has under that name (a test case that was made
  without an editor). When the file has none, `validate` of the loaded test case and a run say
  `template_missing`.
- A template that no image component names is removed from the file.

**Drawing a vision object.** An editor draws the components of a `vision.object` on a picture
of the page and tries them before it saves. Four commands serve it; none of them changes the
test case.

- `capture.screenshot` takes a picture of the page of the open browser, as the vision nodes see
  it at run time (the viewport, in the pixels of the device, with what got a secret covered),
  and writes it as a new PNG file of the session folder. The answer has the `context` that a
  definition screenshot stores. The host gives the path back in `screenshots` of `save`, as it
  does for a recorded picture.
- `capture.report` takes the picture from a report file instead, so that a template can come
  from the machine that ran the test case: a run of a server, or one of this computer. The
  host gives the `path` of the file (any report, not only the one that `load` opened) and the
  picture as the report names it: the `span_id` of a step and the `role` of the picture in the
  `screenshots` of its span (`on_success`, `on_failure`, `annotation`). The run took the
  picture as `capture.screenshot` takes one. The answer is the one of `capture.screenshot`,
  written into `captured/` in the same way, with the `context` that the report tells and
  `missing`: the members of a capture context that it does not tell. Nothing is guessed:
  - the operating system is the `platform` of `run.json`, and the font rendering is the one
    of that system;
  - the browser engine and its version are the `browser` of `run.json`; its viewport and
    scale factor are those of the end of the run, so they are given only when they make the
    size of the picture;
  - the locale and the colour scheme are the browser settings of the test case in the report
    (light without a colour scheme), and they are missing when the test case has a node that
    can change them during the run: `web.emulate`, `web.emulate_media`, `code.python`.

  `save` needs a whole context: a host gives the missing members (it asks its user) before it
  saves the picture as a definition screenshot. The report file is read as `load` reads one,
  with the same limits and checks, and only the bytes of the picture leave it: no name of the
  report becomes a path. The refusals are `file_not_found` and `file_not_readable` for the
  path, `archive_invalid` for a file that is not a report or is damaged, `format_too_new`,
  `not_found` when the report has no such step or the step has no picture in that role, and
  `picture_too_large` for a picture of more than 33 177 600 pixels (7680 by 4320).
- `vision.suggest` gives the boxes that a picture proposes for components, as the designer of
  Alyvix 3 found them: images first, then rectangles, then texts. The editor shows them, and the
  user takes one in the place of drawing it.
- `vision.test` looks once for the object of a `config` on a picture: `image_path`, or the
  current page when it is missing. `definition_path` is the picture the components were drawn
  on: the template of each image component is its box of that picture, as `save` would cut it;
  without it, and for a box that is not whole on it, the templates are those of the loaded test
  case. The answer says for each component whether it was found, where, and what a text
  component read. When the object is not found, the matches are those of the first place of
  the main, so the editor can show which sub is missing there.
- `image_path` and `definition_path` are read only when they are files of the session folder:
  another path is refused with `not_found`. `scaling_factor` is the device scale factor of the
  picture (from its capture context; 1 when it is missing).
- A `config` that is not one of a vision object is refused with `components_invalid`, a template
  that is nowhere with `template_missing`; the other refusals have the codes and messages of a
  vision step that fails in a run. A refusal about one component names it as the editor lists
  it: by its id, and by its name too when it has one (`The component 'Order number' (c2): …`),
  and carries the id in `data.component_id`, so the editor can select that component.

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime (Server)
    participant B as Browser thread (LiveBrowser)
    participant P as Report file
    participant F as Session folder

    alt the page of the open browser
        H->>R: capture.screenshot
        R->>B: picture
        B-->>R: PNG bytes, capture context
    else a step of a report
        H->>R: capture.report (path, span_id, role)
        R->>P: reads and checks it, rebuilds the frame of the span
        P-->>R: picture, capture context of run.json and of the test case
    end
    R->>F: writes captured/capture-<random>.png
    R-->>H: result (path, width, height, context; missing for a report)
    H->>R: vision.suggest (image_path)
    R->>F: reads the picture
    R-->>H: result (boxes)
    Note over H: the user draws components on the picture
    H->>R: vision.test (image_path, definition_path, config)
    R->>F: reads both pictures, cuts the templates
    R-->>H: result (found, matches, duration_ms)
    H->>R: save (testcase, layout, code, screenshots: [{id, path, context}])
    R-->>H: result (manifest, screenshots: the index)
```

_From a picture of the page, or of a step of a report, to a saved vision object. The components
travel as JSON and the pictures stay in the session folder: only `save` writes into the test
case file._

`load` of a report file answers with `kind: "report"`, the manifest of the report and the test
case that ran, as the report keeps it, and with `report`: the run (`run.json`), its `spans`, its
`flow` (every node the flow reached, in order), its `values` and its `log`, the names of its
`artifacts` and whether it holds `pictures`. This is what a host needs to show the run and to
replay it on the graph. A report is only looked at: the test case that the runtime keeps does
not change. `load` answers only with documents that follow their schema; a file with
another content is refused as `archive_invalid`.

**The pictures and the artifacts of a report.** They are not in the answer of `load`: a video
or a network log can be large. The runtime keeps the report that `load` opened last (also when
a test case is loaded after it), and three commands read it. Each one is refused with
`not_found` before a report was loaded, and when the report has no such thing.

- `report.picture` with a `frame` rebuilds a screenshot of the run (`screenshots/run.axs`; a
  span names its frames in `screenshots`). With an `id` it rebuilds a definition screenshot of
  the test case that ran, as the report keeps it: the loaded test case may be another one, or
  a later version, so `screenshot.read` is not the way for it. The answer has the path of a
  new PNG file of the session folder, and its size.
- `report.artifact` writes a file of `artifacts/` (a name of the answer of `load`, such as
  `video.webm`) as a file of the session folder, whose name ends with the name of the
  artifact. A host plays a video from there. The file is written once for a loaded report:
  the same command again answers with the same file.
- `report.network` reads `artifacts/network.har` and gives its requests as rows, in the order
  they began: when (`start_ms`), how long, method, address, status, type, size and the phases
  of the request. At most 5000 rows (`truncated` says when there were more), an address of at
  most 2048 characters; a request that the file does not describe as a network log does is
  left out, and a file that is not a network log is `archive_invalid`. `start_ms` is on the
  clock of the machine: the offsets of the spans leave out the time when the clock of the
  measures stood still (the start of the browser, a screenshot, a wait of a debug run), so
  the two do not line up exactly.
- A store of pictures that cannot be read is `archive_invalid`. The names of the new files
  have a part of their own: a host that still holds the path of a file of another report
  never gets the wrong picture.

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime (Server)
    participant A as Report file (in memory)
    participant F as Session folder

    H->>R: load (path of a report)
    R->>A: reads and checks it, keeps it
    R-->>H: result (kind report, testcase, report: run, spans, flow, values, log, artifacts, pictures)
    H->>R: report.picture (frame) or (id)
    R->>A: rebuilds the frame of screenshots/run.axs, or of testcase/assets/screenshots/
    R->>F: writes report/<random>-picture.png
    R-->>H: result (path, width, height)
    H->>R: report.artifact (name: video.webm)
    R->>F: writes report/<random>-video.webm
    R-->>H: result (path, size)
    H->>R: report.network
    R->>A: reads artifacts/network.har
    R-->>H: result (requests, truncated)
```

_A host shows the pictures, plays the video and lists the requests of a report without reading
the report file itself. Only paths of the session folder and rows travel in the messages._

`store_screenshots: false` in the `run` command means that the run takes no screenshot, whatever
the test case says, and records no video and no diagnostic trace, because they hold pictures of
the page; the network log follows the test case. A server sets it from its global setting. Without
`report_dir` there is nowhere to keep pictures and artifacts, so none is taken.

`run.finished` has `report_path` when the `run` command gave a `report_dir` and the file was
written. A report that could not be written does not change the exit of the run: a `log` event of
the runtime, with the level `error`, says so before `run.finished`.

## Debugging

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime (Server)
    participant T as Thread of the run

    H->>R: set_breakpoints (nodes: [main/login])
    R-->>H: result
    H->>R: debug (options, stop_on_entry)
    R-->>H: result (run id)
    T--)H: event run.started, then the events of the nodes
    T--)H: event paused (reason: breakpoint, graph, node, call_stack)
    Note over T: waits before the node, its browser stays open
    H->>R: get_variables
    R->>T: asks where the run waits
    R-->>H: result (variables)
    H->>R: set_variable (name, value)
    R-->>H: result
    H->>R: step_over
    R-->>H: result
    T--)H: event resumed
    T--)H: events of the node that ran
    T--)H: event paused (reason: step)
    H->>R: resume
    R-->>H: result
    T--)H: event resumed
    T--)H: event run.finished
```

_A debug run. Every wait of a run is announced by `paused` and ended by `resumed` or by
`run.finished`._

- **Where a run waits.** Always between two nodes: before a node (reasons `entry`,
  `breakpoint`, `pause`, `step`) or after the node of `until`. The node named by `paused` did
  not start yet, except for `until` without `until_before`, where it is over. The time of a
  wait is in no measure, in no budget of a group or of a function call, and in no timeout.
- **Breakpoints** belong to the session: `set_breakpoints` replaces them all, in any state, and
  a run that waits or runs sees the new ones at once. Only a run started with `debug` waits at
  them.
- **Breakpoints in code files** stop a `debug` run that got a `workspace`: a folder of the
  host for the code of this test case. The runtime writes the code files there before the run
  starts (`code/<node id>.py`, `code/lib/<name>.py`, `code/pytest.ini`; a file that is the
  same is not touched, a code file that the test case does not have is removed) and runs the
  code under those file names: pytest runs a test file from there, with those settings and
  with the module `conftest` of `code/lib/` as a plug-in. Nothing else of the folder is
  written or removed. No
  debugger is loaded until a marked line is reached. Then:

  1. the runtime starts a debug server on a loopback port that the operating system chooses.
     The server stays while an IDE is attached to it; after the IDE left, the next marked
     line starts a new one, on a new port;
  2. when no IDE is attached, it sends `debug.attach` (`file`, `line`, `port`) and waits for
     one to attach with the Debug Adapter Protocol; `stop` and `break` end this wait;
  3. it stops the code on the marked line, in the IDE, and sends `paused` with the reason
     `code_breakpoint` and the node that runs the code;
  4. when the IDE lets the code go on (continue or a step), it sends `resumed`.

  The session stays `Running` meanwhile: the run is busy in the IDE and takes no command of a
  run that waits. The time that the code stands in the IDE is in no measure, no budget and no
  timeout. That holds for every stop of the code of a node there, and each one sends `paused`
  and then `resumed` as in steps 3 and 4: the marked line, the line after a step, a breakpoint
  that the user set in the IDE itself. An IDE that stays attached is used again by
  the next stop and by the next run, without `debug.attach`. `stop` does not take the code out
  of the IDE: the run ends when the user lets the code go on.

  Only such a run stops in the IDE. A run started with `run`, or a `debug` run without a
  `workspace`, has its code only in memory: the threads that run it are taken away from a
  debugger that stayed attached, so a breakpoint that the user set in the IDE itself does not
  stop it.

  The workspace folder belongs to the host. Code that the user changes there, in the IDE, is
  the business of the host: it watches the folder and puts the changes into the test case that
  it edits. The runtime only writes the folder, at the start of a debug run.
- **`pause`** makes any run wait before its next node, also one started with `run`. A node that
  runs is not interrupted.
- **Steps.** `resume` lets the run go on to its end or to its next wait. A step lets it go on
  to the next node that the step reaches:

  | Command | The run waits again before |
  | --- | --- |
  | `step_into` | the next node, wherever it is: also the first node of a called function |
  | `step_over` | the next node that is not inside a function called meanwhile and not inside a group that the node is not in, beside its group or inside it: a call and a whole group count as one step |
  | `step_out` | the first node outside the innermost group of the node, and so also outside the groups inside that one; for a node in no group, the first node after the function returns |

  An example: the group "Page" holds the node `open` and the group "Form", which holds `name`
  and `send`; after them "Page" holds `check`. From `open`, a step over goes to `check`: "Form"
  is one step. From `name`, a step over goes to `send`, a step out to `check`.

  A breakpoint that is reached first wins over the step. A step out of an event graph is a
  `resume`.
- **Values.** `get_variables` gives the variables of the test case and, when the run waits
  inside a function, those of that call (`function` is its id). `set_variable` gives one a
  value of its type; the report shows the change as any other. A variable that holds a secret
  cannot be set. `evaluate_pin` gives the type and the value that a data pin has now: an input
  reads its source, an output is what the node gave when it ran, and a node without execution
  pins is computed for the answer. Only the graph where the run waits can be read. A value is
  given as the report stores it: a secret is `***`, an image is null.
- **In `Paused`** the browser of the run is open: the inspector works on it and `record.start`
  records in it. The session is `Running` again from the answer to `resume` or to a step.

## Recording

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime process
    participant B as Browser
    H->>R: record.start (url)
    R-->>H: result
    R->>B: open the url, start to watch
    R--)H: event record.action (web.goto)
    R--)H: event record.action (web.expect_url)
    loop for each thing the user does
        B--)R: action, where the element is
        R--)H: event record.action (node, screenshot)
    end
    H->>R: record.stop
    R-->>H: result
    R->>B: close
    R--)H: event record.finished (reason)
```

_A new recording. The user works in the browser; every action arrives as one node. The user can
also end the recording in the page, or close the browser: `record.finished` then comes without
a `record.stop`._

```mermaid
sequenceDiagram
    participant H as Host
    participant R as Runtime process
    participant B as Browser of the run
    H->>R: run (until: a node)
    R-->>H: result (run id)
    R->>B: the nodes up to that node
    R--)H: event paused (reason until)
    H->>R: record.start
    R-->>H: result
    loop for each thing the user does
        B--)R: action, where the element is
        R--)H: event record.action (node, screenshot)
    end
    H->>R: record.stop
    R-->>H: result
    R--)H: event record.finished (reason)
    Note over R: Paused again: the browser stays open
    H->>R: stop
    R-->>H: result
    R->>B: the exit graph, then close
    R--)H: event run.finished
```

_"Record from here": the run brings the browser to the place, waits there, and the user records in
the same browser. Nothing of the test case runs while the session is paused or records._

- In `Idle`, `record.start` opens a browser and a window, and goes to `url`. Without `url` the
  browser starts on an empty page. A `url` without a scheme is completed as the address bar of
  a browser does it: `https://`, and `http://` for `localhost`, `127.0.0.1` and `[::1]`; the
  recorded `goto` node has the completed address. While the actions are recorded, the page
  works as it does in the recorder of the browser library: the element under the mouse is
  marked and shows its locator, a right click opens a menu of the actions on the element, and
  the bar at the top of the page has the assertion tools (visibility, text, value, snapshot)
  beside the button that ends the recording. The browser is closed when the recording ends. The browser
  has the settings that the host gives in `browser`: those of the test case it edits
  (`settings.browser`), which may be new or changed since it was loaded. So a picture of the
  recording has the size that a run of that test case gives, and a vision object drawn on it is
  found at run time. Without `browser` the settings are those of the loaded test case, or the
  default browser of the runtime (1280 by 720 pixels) when none is loaded.
- In `Paused`, `record.start` records in the browser of the run, as the run left it, and the
  browser stays open afterwards: the session is `Paused` again after `record.finished`, and
  another recording can follow. The ids of the nodes go on from one recording to the next.
  The secrets of the run are masked in the events of the recording.
- With `wait_for_user`, the bar in the page first shows "Start recording": nothing is recorded,
  the start address neither, nothing is marked and the assertion tools are off, until the user
  presses it. This is "record at URL": the user
  brings the page to the right place by hand (a login, some steps), then records from there.
  The same button then ends the recording.
- A `record.action` event carries one node whose inputs are literals. The host puts the node at
  the end of what was recorded, or in the place of the node named by `replaces`. The id of a
  node is unique in the recording only (`rec_1`, `rec_2`, ...): the host gives the node an id
  of its own.
- The rules that make nodes of actions:

  | The user | Node |
  | --- | --- |
  | Opens the start address, or types an address | `web.goto`, then `web.expect_url` with the address that was reached |
  | Does something that leads to another address | The node of the action, then `web.expect_url`. A chain of redirects is one node with the last address |
  | Clicks, clicks twice | `web.click`, `web.dblclick`; the button, the key modifiers and the position only when they are not the defaults |
  | Types into a field | One `web.fill` with the whole text: every key sends the node again with `replaces` |
  | Types into a field that hides its text | `web.fill` whose value reads a secret parameter; the event names it in `parameter`. The text is never in an event |
  | Presses a key that is not text | `web.press`, with its modifiers (`Control+A`) |
  | Ticks or clears a checkbox, chooses in a list | `web.check`, `web.uncheck`, `web.select` |
  | Chooses an action in the menu of a right click | `web.click` (also with the right button), `web.dblclick`, `web.hover` |
  | Gives a file to a file field | `web.upload_file` with the name of the first file: the file itself is added to the test case by the user |
  | Uses an assertion tool of the bar | `web.assert_visible`, `web.assert_text`, `web.assert_value`, `web.assert_checked`, `web.assert_snapshot` |
  | Opens or closes a tab | `web.new_page`, `web.close_page`. Closing the last one ends the recording |

- `screenshot` is the page just before the action, with the rectangle of the element in device
  pixels of the picture. The pictures are PNG files in the session folder, which the runtime
  removes when the session ends; `save` puts them into the file (see "Definition
  screenshots"). `screenshots: false` records without pictures.
- Not recorded yet: a download, a dialog of the page.

## Inspecting

The inspector answers one question: which locators find this element, and how well will each of
them hold when the page changes. It works on the current page of the open browser, so in `Paused`
and in `Recording`.

```mermaid
sequenceDiagram
    participant U as User, in the page
    participant H as Host
    participant R as Runtime
    H->>R: inspect.start
    R-->>H: result
    Note over R: a recording that goes on waits
    U->>R: points at an element (highlight), clicks it
    R-->>H: event inspect.candidates (candidates, rect, properties)
    H->>R: inspect.test_locator (locator)
    R-->>H: result (count, rects), the matches are highlighted
    H->>R: inspect.outline
    R-->>H: result (rows, truncated)
    H->>R: inspect.pick (ref of a row, or x and y)
    R-->>H: result (candidates, rect, properties)
    H->>R: inspect.stop
    R-->>H: result
    Note over R: the recording goes on
```

_The inspector: the user picks in the page, or the host names an element by a point of a picture
or by a row of the outline._

- After `inspect.start` the page highlights the element under the pointer, and a click picks it:
  the page does not get the click. Every pick is one `inspect.candidates` event, until
  `inspect.stop`. A recording that goes on tells nothing meanwhile, so a pick is never a recorded
  step; it goes on after `inspect.stop`. `record.start` also ends the picking.
- `inspect.pick`, `inspect.test_locator` and `inspect.outline` do not need `inspect.start`.
  `inspect.pick` takes a point of a picture of the page in device pixels (frames are followed to
  the innermost element), or the `ref` of a row of the last `inspect.outline`. No candidate in the
  answer means that nothing is there.
- A candidate is a locator of a test case, tried on the page: `count` says how many elements it
  matches now, and one that does not find the element is left out. The candidates come best
  first. `score` goes from 0 to 1 and `reason` says why, in words for the user:

  | Candidate | Score |
  | --- | --- |
  | Role with its accessible name | 0.95 |
  | Label of a field, test id | 0.9 |
  | Placeholder, alternative text | 0.8 |
  | Title, own text (up to 80 characters) | 0.7 |
  | CSS by id | 0.65; 0.3 when the id looks generated |
  | CSS by the name of a field | 0.6 |
  | Role without a name | 0.45 |
  | CSS path | 0.35, less for each step over three and for a place among siblings; never under 0.1 |
  | XPath by position | 0.05 |

  A candidate that matches more than one element has half of its score. An element inside
  frames gets locators that go through each frame (`strategy: frame`).
- `properties` is what the element says about itself. The value of a field is never read.
- `inspect.test_locator` highlights the matches in the page until the next test or
  `inspect.stop`, and gives the rectangles of the first hundred.
- `inspect.outline` gives at most 5000 rows, in the order of the page; `depth` makes the tree.
  A row inside a frame has no `rect`.
- In a session with a run, the secrets of the run are masked in everything the inspector tells.
- The commands wait for the browser for a limited time: `browser_not_ready` means that it did
  not answer, and the host may ask again.

## Events

| Event | When |
| --- | --- |
| `run.started` | A run begins |
| `span.started` | A span opens. Spans that never run (`not_executed`) have no such event |
| `span.finished` | A span is complete: the same object that is written to `spans.jsonl` |
| `node.started` | The flow reached a node: sent for every node that runs, also one without a span |
| `node.finished` | The node is over, with `ok`, `failed` or `timed_out` |
| `value.changed` | A variable changed, an output was set, a text was read |
| `log` | A line of the run log or of the browser console |
| `screenshot.captured` | A picture was written to the session folder |
| `paused`, `resumed` | The run stopped at a node, or continues |
| `debug.attach` | A breakpoint in a code file was reached: the host opens the file in the IDE of the user and attaches it to the given port |
| `record.action` | One recorded action, as a node |
| `record.finished` | The recording is over; always the last event of a recording |
| `inspect.candidates` | The user picked an element in the page |
| `run.finished` | The run is over; always the last event of a run |

Events of one run arrive in the order they happened. `span.finished` of a child comes before the
one of its parent.

`node.started` and `node.finished` tell where the flow is, for every node: the start node, a
branch, a node that is not measured, a node inside a group that hides its spans. They are not
written to the report. A node that is measured has its span too: `node.finished` comes before
the `span.finished` of that span, whose status also knows the limits (`warning`, `critical`),
so a host that shows one state for a node takes the last one it got.

## Errors

A failed command gets a JSON-RPC error object. The codes from -32700 to -32600 have their JSON-RPC
meaning (the message could not be read, the method does not exist, the parameters do not follow the
schema). Every other error has the code -32000 and a stable name in `data.code`:

| `data.code` | Meaning |
| --- | --- |
| `protocol_version_not_supported` | `initialize` asked for another protocol version |
| `wrong_state` | The command is not allowed in the current state |
| `file_not_found`, `file_not_readable` | `load`, `convert`, `save` or `capture.report` could not use the path, or `run` a file of `files` |
| `archive_invalid` | The file is not an Alyvix archive, or it is damaged or unsafe |
| `format_too_new` | The file was written by a newer version; the message names it |
| `testcase_invalid` | The test case has errors; `data.problems` lists them |
| `script_invalid` | `convert` cannot make a test case of the script; the message says why and what to do |
| `capability_missing` | The test case needs something this process cannot give |
| `packages_missing` | The packages that `requirements.txt` of the test case names are not installed |
| `packages_changed` | The process has loaded packages of an older `requirements.txt` of the test case: it must be started again |
| `not_found` | A node, pin, variable, screenshot or file named by the command does not exist, or a pin has no value; for the `report.` commands, no report is loaded or it has no such picture, artifact or network log; for `capture.report`, the report has no such step or no picture of it in that role |
| `picture_too_large` | `capture.report` found a picture larger than a vision node can be drawn on |
| `locator_invalid` | `inspect.test_locator` got a locator that the browser cannot read |
| `browser_not_ready` | The browser did not answer a command of the inspector in time, or could not start |
| `internal_error` | Anything else; the details are in the diagnostics on the standard error, not in the message |

`message` is always safe to show to a user: it holds no stack trace, no internal path and no
library name.

A failure **of the test case** is not an error of the protocol: the run ends normally and
`run.finished` reports the exit `failed` with its own `error_code`.

## Versions

The protocol version is a whole number. It grows when a message changes in a way an older program
would not understand. Adding an optional property to a result or to an event does not need a new
version; this is the only place where a reader must accept properties it does not know, and the
schemas of this version do not allow them, so a host and a runtime of the same version always agree
exactly.
