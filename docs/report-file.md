<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The report file

What a run writes into its report file (`.report.alyvix`), how the measures become spans, and
how the screenshots and the artifacts get into the file.

## Writing and reading a report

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

## The measures of a run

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
files of [alyvix/spec/schemas/report.schema.json](../alyvix/spec/schemas/report.schema.json): `spans`, `values`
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
- *A group in another group: its span is inside the span of the group around it, and a node is
  inside the span of the innermost group around it. With a group "Form" inside "Login", the
  tree is graph, "Login", "Form", the nodes of "Form". A group without a span is passed over:
  what is inside it goes under the next span outwards. The span of a group lasts until the
  last node of the group or of a group inside it. With `children: false` a group hides the
  spans of the groups inside it too; their time budgets still count.*
- *The name of a span is the name of its measure, when the measure has one; otherwise the
  name of what it measures. A node is named by its title. A node without a title has an
  automatic name: the name of the function it calls, or the title of its type, then the
  number of its id (`n7` gives "Click 7"; an id of another form is taken whole, so `submit`
  gives "Click submit"). Two nodes of one type are so told apart in a report, in the
  measures and on the line of a monitoring check, and an editor shows the same name.*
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
  of kind `detail` (see [Code nodes](code-nodes.md)).*
- *The status of the run span is the exit of the run: `ok`, `warning`, `critical` or `failed`.*
- *The spans are the measures, so a node without a measure has none. The way of the run is
  kept apart, in `flow.jsonl`: one line for each node that the flow reached (a start node, a
  branch, a node inside a group that hides its spans), in the order they began, with its
  time, how it ended, the calls that lead to it and the number of its span when it has one.
  A replay of the run on the graph follows these lines.*

## Screenshots and artifacts of a run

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
recorded at all), `on_failure` (kept when the run ends as `failed`) or `always`: `video`
(`video.webm`), `network_log` (`network.har`) and `diagnostic_trace` (`diagnostic.zip`). Each
page of the run has a video of its own, with every
document it went through: `video.webm` is the first page, `video-2.webm` the page that opened
next, and so on up to 99.
A report holds at most 64 MiB, the screenshots and the artifacts counted whole and the lines
of text as the file packs them: what the Alyvix Server takes for
one run (`report.MAX_BYTES`). An artifact that would take the report over it is left out, and
so are the screenshots when they alone do that; the spans then name no picture. The steps and
the measures of the run are always kept, and a warning in the log of the run says what was
left out and how to keep it (a shorter run, or recording only when the run fails).
`store_screenshots: false` of the `run` command means no picture, no video and no trace. The
temporary folder is removed at the end, also after an error.*
