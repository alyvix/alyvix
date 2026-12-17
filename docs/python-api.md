<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The runtime from Python

The packages of the runtime used from a Python program: test case files, the interpreter, the measures, the browser and the report file.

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
