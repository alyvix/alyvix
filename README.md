# Alyvix runtime

Alyvix monitors and automates web applications and measures how long each step takes. A test case
is a graph of nodes (browser actions, computer vision and text reading on page pictures, flow
control, custom Python code). This repository holds the runtime that executes test cases, its
native code, and the specification of the file formats.

The Python distribution is called `alyvix-alpha` and is imported as `alyvix`. It is a new product
line: it does not replace Alyvix 4 and must be installed in its own environment.

> **Status:** early development. The repository builds, installs and runs its command line; the
> packages and crates below are added step by step.

This page is the overview. The details are in the [documents](#documents) under `docs/`.

## Architecture

```mermaid
flowchart TB
    subgraph python ["Python package: alyvix"]
        CLI["cli: the alyvix command"]
        SESSION["session: one run, the protocol of a host"]
        CONVERT["convert: scripts as test cases"]
        PACKAGES["packages: the extra packages of the code"]
        TESTCASE["testcase: load, save, migrate"]
        FLOW["flow: check, compile, interpreter"]
        NODES["nodes: the node types"]
        PERF["perf: spans, values, log lines"]
        REPORT["report: report files"]
        WEB["web: the browser"]
        CV["cv: searches on page pictures"]
        OCR["ocr: the text logic of Alyvix 4"]
        SPEC["spec: descriptors and schemas"]
        NATIVE["_native: extension module"]
    end
    subgraph rust ["Cargo workspace: native/"]
        PY["alyvix-py: PyO3 bindings"]
        FORMAT["alyvix-format: archives"]
        IMGSTORE["alyvix-imgstore: screenshot store"]
        VISION["alyvix-vision: safe vision API"]
        VISIONSYS["alyvix-vision-sys: C++ kernels over OpenCV and Tesseract"]
    end
    LIBRARY["Browser library (Playwright)"]
    SERVER["Alyvix Server (other repository)"]
    CLI -->|"run, session --stdio: Run, Server"| SESSION
    CLI -->|"convert: convert_file"| CONVERT
    CLI -->|"packages install: install"| PACKAGES
    CLI -->|"report show: read"| REPORT
    CLI -->|"validate: check"| FLOW
    SESSION -->|"load, save"| TESTCASE
    SESSION -->|"Interpreter.run"| FLOW
    SESSION -->|"builtin: the implementations"| NODES
    SESSION -->|"SpanRecorder"| PERF
    SESSION -->|"WebSession"| WEB
    SESSION -->|"write"| REPORT
    SESSION -->|"the folder of the packages"| PACKAGES
    NODES -->|"NodeContext, NodeFailure"| FLOW
    NODES -->|"actions in the browser"| WEB
    NODES -->|"searches"| CV
    NODES -->|"measures, outputs"| PERF
    PERF -->|"Observer of the interpreter"| FLOW
    REPORT -->|"spans, values, log lines"| PERF
    REPORT -->|"the copy of the test case"| TESTCASE
    CONVERT -->|"check after each statement"| FLOW
    FLOW -->|"descriptors, schemas"| SPEC
    CV -->|"page pictures, mouse, keys"| WEB
    CV -->|"what a text means"| OCR
    WEB -->|"launch, pages, events"| LIBRARY
    TESTCASE -->|"Archive"| NATIVE
    REPORT -->|"Archive.new_report"| NATIVE
    CV -->|"searches, read_words"| NATIVE
    CONVERT -->|"parse_script"| NATIVE
    PY -->|"is compiled into"| NATIVE
    PY -->|"Archive"| FORMAT
    PY -->|"Store, StoreWriter"| IMGSTORE
    PY -->|"Screenshot, searches"| VISION
    VISION -->|"the C interface of the kernels"| VISIONSYS
    SERVER -->|"path dependency: reads report files"| FORMAT
    SERVER -->|"path dependency: reads screenshot stores"| IMGSTORE
```

*The packages and what each one uses: an arrow goes from a package to the one it uses and
names what it takes. The graph interpreter is Python; heavy work (archives, screenshot
encoding, vision and text reading) is Rust, reached through the single extension module
`alyvix._native`. `alyvix.web` is the only package that imports the browser library. The two
format crates have no Python dependency, because the Alyvix Server uses them too. The modules of
each package and the crates in depth are in [docs/architecture.md](docs/architecture.md).*

```mermaid
flowchart LR
    USER["alyvix run login.alyvix"]
    subgraph cli ["alyvix.cli.run"]
        ARGS["FILE, -p, --params-file"]
        LINES["one line for each measure"]
    end
    LOAD["testcase.load"]
    CHECK["flow.check"]
    RUN["session.Run.execute"]
    INTERPRETER["flow.Interpreter"]
    NODES["nodes: the node types"]
    WEB["web.WebSession"]
    RECORDER["perf.SpanRecorder"]
    REPORT["report.write"]
    FILE[("login_YYYYMMDD_HHMMSS_mmm_UTC+hhmm.report.alyvix")]
    SERVER["Alyvix Server"]
    USER -->|"arguments"| ARGS
    ARGS -->|"the file"| LOAD
    LOAD -->|"Testcase"| CHECK
    CHECK -->|"no problem: RunOptions, run id"| RUN
    RUN -->|"run"| INTERPRETER
    INTERPRETER -->|"each node, with a NodeContext"| NODES
    NODES -->|"steps in the browser"| WEB
    INTERPRETER -->|"start and end of graphs and nodes"| RECORDER
    RECORDER -->|"span.finished, log"| LINES
    RECORDER -->|"spans, values, log lines"| REPORT
    RUN -->|"after the run: result, screenshots, artifacts"| REPORT
    REPORT -->|"written whole or not at all"| FILE
    FILE -->|"--server: upload.push"| SERVER
    LINES -->|"exit code: 0 ok, 1 warning, 2 critical, 3 failed"| USER
```

*The path of a run, from the command to the report file. A test case with problems does not
run (exit code 3). The browser starts before the first graph only when a node needs it, and the
time it takes is in no measure. With `--server` the report file is sent after the run. The
interpreter, the measures, the sessions with a host and the way secrets are kept out of every
output are in [docs/architecture.md](docs/architecture.md); what the report file holds is in
[docs/report-file.md](docs/report-file.md).*

## Getting started

### Requirements

- Python 3.12 or newer, on Windows, Linux or macOS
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

One wheel for each platform works on every Python from 3.12 on, because the extension module
uses the stable ABI (see [The wheel](docs/architecture.md#the-wheel)).

## Usage

The commands a user needs first, each with one example. Every command, option and exit code is
in [docs/command-line.md](docs/command-line.md).

| Command | What it does |
| --- | --- |
| `alyvix browsers install` | Downloads the browser binaries (chromium, or the engines that follow). |
| `alyvix validate login.alyvix` | Lists the problems of a test case file and what a machine needs to run it. Exit code 0 when it can run, 1 with problems, 2 when the file cannot be used. |
| `alyvix run login.alyvix -p base_url=https://example.com` | Runs it, prints each measure, and writes a report file next to the test case. Exit code: 0 ok, 1 warning, 2 critical, 3 failed or not able to run. |
| `alyvix run login.alyvix --output nagios` | The same run as a Nagios check: one status line with performance data ([docs/nagios-output.md](docs/nagios-output.md)). |
| `alyvix report show login_20261203_092000_000_UTC+0100.report.alyvix` | Prints the summary of a report file: the exit of the run and every measure as a tree. |
| `alyvix report push login_20261203_092000_000_UTC+0100.report.alyvix --server https://alyvix.example.com --tenant acme` | Sends a report file to an Alyvix Server, with the token of `ALYVIX_SERVER_TOKEN` ([docs/sending-reports.md](docs/sending-reports.md)). |
| `alyvix convert login.py` | Writes `login.alyvix` from a Python, TypeScript or JavaScript script of the browser library ([docs/converting-scripts.md](docs/converting-scripts.md)). |
| `alyvix packages install login.alyvix` | Installs the Python packages that the code of the test case asks for ([docs/code-nodes.md](docs/code-nodes.md#extra-packages)). |
| `alyvix session --stdio` | Talks to a host program (the editor, the server) on the standard input and output ([alyvix/spec/session-protocol.md](alyvix/spec/session-protocol.md)). |

`--verbose`, on every command, prints the technical log of the program on the standard error.
When the program itself fails, a command says only that something went wrong and ends with
the code 3.

## Project structure

```text
alyvix/                    Python package
  __init__.py              public names and version
  __main__.py              python -m alyvix
  _native.pyi              types of the extension module
  cli/                     the alyvix command: --version; a module for each command
                           (run.py, validate.py, convert.py, report.py, session.py,
                           browsers.py, packages.py); nagios.py: the line of a Nagios
                           check; upload.py: sending a report to a server;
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
                           registry.py: the table of the implementations of a module;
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
                           code of a debug run; vision.py: the vision commands of an
                           editor; protocol.py, server.py: the protocol of a host program
  cv/                      search.py: searches, objects, text rules on page pictures; page.py:
                           watch the page; errors.py; facade.py: alyvix.cv for the code
  ocr/                     the text logic of Alyvix 4 (patterns, numbers, dates, maps);
                           tessdata/: the language data of Tesseract for English, German,
                           French and Italian, the files of Alyvix 4
  spec/                    the file formats, see alyvix/spec/README.md; inside the package
                           because the descriptors and the schemas are needed at run time
    __init__.py            descriptors, schemas, validator_for: reading them
    archive.md             the archive file: entries, refusals, writing, hashes
    imgstore.md            the screenshot store: frames, patches, rules
    session-protocol.md    the protocol of a host program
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
docs/                      the documents of the table below
.vscode/launch.json        the debugging configurations of docs/debugging.md
tests/                     Python tests
  conversions/             scripts of the browser library with the result of their conversion
  installation/            the installation test: run.py, make_case.py, and the test case it
                           runs (testcase.json, logo.png, page.html)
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
`tests/test_doc_links.py` checks that every relative link and picture of this page and of
`docs/` points to a file that exists, and every heading it names too.

`tests/test_packages.py` starts the real installer of packages. It takes them from a folder
of the test, so it needs no network, and it fails in an environment without `pip`.

The installation test builds the wheel of the source tree (or takes the one in the folder it
is given), checks that it holds the package with its descriptors, schemas, language files and
one native module and nothing else, and installs it alone in a new virtual environment in a
temporary folder. With the `alyvix` command of that environment it installs the browser
(`--with-deps` also installs the system packages of the browser on Linux) and runs a test case
with one web node and one vision node against a page that it serves on this machine. The
first build takes minutes: it compiles the Rust workspace in release.

The continuous integration runs the Python checks on Windows and Linux with Python 3.12 and
3.14 and on macOS with Python 3.12, after it installed the browsers with `alyvix browsers
install`, and the installation test on Windows and Linux. The Rust checks run on Windows, Linux
and macOS, and they also build the release profile, so the vision kernels and their libraries
are built in both profiles on the three systems. The wheels of the five targets are built, and
each one is tested with the installation test on a machine of its target, only on demand and
for version tags (see [docs/native-build.md](docs/native-build.md)).

## Security

What the runtime trusts and what it does not, what stops each known way of misuse (a file
that somebody else made, a page, a package, a server) and the limits that remain are in
[SECURITY.md](SECURITY.md). How the value of a secret is kept out of every output of a run is
in [docs/architecture.md](docs/architecture.md#secrets).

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

## Documents

| Document | What it is about |
| --- | --- |
| [docs/command-line.md](docs/command-line.md) | Every command of `alyvix`, its options and exit codes, and the summary of a report. |
| [docs/architecture.md](docs/architecture.md) | The packages and crates in depth, the test case files, the interpreter, the sessions with a host, the recordings and the secrets. |
| [docs/report-file.md](docs/report-file.md) | What the report file of a run holds: the measures as spans, the screenshots and the artifacts. |
| [docs/web-steps.md](docs/web-steps.md) | The steps in the browser: files, secrets, messages of the pages, how a step is measured and the detail levels. |
| [docs/vision-nodes.md](docs/vision-nodes.md) | The searches on page pictures and how they are timed. |
| [docs/code-nodes.md](docs/code-nodes.md) | Python code in a test case, code that calls the browser library itself, extra packages and breakpoints. |
| [docs/converting-scripts.md](docs/converting-scripts.md) | `alyvix convert`: Python, TypeScript and JavaScript scripts as test cases. |
| [docs/nagios-output.md](docs/nagios-output.md) | `alyvix run --output nagios`: the line of a Nagios check. |
| [docs/sending-reports.md](docs/sending-reports.md) | `alyvix report push` and `alyvix run --server`: the token, the address, the proxy and the answers of the server. |
| [docs/python-api.md](docs/python-api.md) | The runtime from a Python program. |
| [docs/browser-library-coverage.md](docs/browser-library-coverage.md) | What of the browser library is reached, and how; the internal parts the runtime uses. |
| [docs/native-build.md](docs/native-build.md) | How the vision kernels and their libraries are built. |
| [docs/debugging.md](docs/debugging.md) | Python, Rust and C++ in one debugging session. |
| [SECURITY.md](SECURITY.md) | What the runtime trusts, and the limits that remain. |
| [alyvix/spec/README.md](alyvix/spec/README.md) | The file formats: test case, report, node descriptors, session protocol. |
