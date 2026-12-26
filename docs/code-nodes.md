<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Code nodes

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
[alyvix/spec/README.md](../alyvix/spec/README.md). A `code.script` node runs a whole file as the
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
  once they are installed (see [Extra packages](#extra-packages)).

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

The functions of `alyvix.cv` work in the same way (see [Vision nodes](vision-nodes.md)).

## Code that calls the browser library itself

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
(see [docs/browser-library-coverage.md](browser-library-coverage.md)).*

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
found as for the browser of the run (see
[Screenshots and artifacts of a run](report-file.md#screenshots-and-artifacts-of-a-run)).*

## Extra packages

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

## A breakpoint in the code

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
the first marked line that is reached until the process ends (or until the debugger closes
it: see below); an IDE that stays attached is
used again without a new `debug.attach`. The wait for the IDE and every time that the code of
a node stands in the IDE are in no measure, no budget and no timeout (`Run._off_the_clocks`),
and the host gets `paused` and `resumed` for each of them: the marked line, the line after a
step, a breakpoint that the user set in the IDE itself. For this the wait of the debugger for
the user is wrapped (`_watch_the_stops`). `alyvix run` and a server never start a debug
server: only the `debug` command of a session with a workspace folder does. A run that is no
such debug run never stops in an IDE that stayed attached: the threads that run its code leave
the debugger (`_leave_the_debugger` in `alyvix/nodes/code.py`). A marked line
stops on the thread of the run and on the thread of a script that starts the browser library
itself (`alyvix.flow.code.run_apart`), which is also the thread of the tests of a test file:
pytest runs the test file of the workspace, so a marked line of a test stops there. Other
threads that the code starts are not stopped.*

The session is the program of the host: the IDE only visits it, and however the IDE leaves,
the session lives on and the next debug run stops in an IDE again.

| What the IDE does | What the session does |
| --- | --- |
| It disconnects, or its connection closes | The code goes on. The debug server that the IDE left is not used again: for a while it can refuse the next IDE, or take it and drop it. The next marked line ends the debugger that was left, starts a new debug server (`_listening`) and sends `debug.attach` with its new port. |
| It asks to end the program that it debugs (the "Stop" of an IDE: `terminate`, or `disconnect` with `terminateDebuggee`) | The same: the request is changed into "let the code go on and leave" (`_leave_when_told_to_end`). The session is never ended from an IDE. |
| The debugger closed its debug server by itself (it does so when its link to the IDE breaks: an IDE that disconnects and closes its connection without waiting for the answer is enough) | The same: the next marked line starts a new debug server. When the server closes while a marked line waits for the IDE, a second `debug.attach` follows with the new port. |

The programs that the code of a test case starts are not debugged: the debugger is told not
to follow child processes.

The public call of the debugger for "break here" stops one line late and in the calling
function, so `code_debug._suspend` uses two functions of the debugger that are not public.
The change of the request to end the program, and the second start of the debug server, use
two more. The version of `debugpy` is pinned exactly in `pyproject.toml`, and
`tests/test_code_breakpoints.py` plays the IDE against a real session process: it fails when
an upgrade changes those parts.
