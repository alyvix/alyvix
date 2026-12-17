# Alyvix security

This document says what the Alyvix runtime trusts, what it does not, and what stops each known
way of misuse. It describes what the code does today; the last section lists the limits that
remain. The rules for secrets are told in more detail in
[docs/architecture.md](docs/architecture.md#secrets).

Contents:

1. [What is protected](#1-what-is-protected)
2. [Parts and trust boundaries](#2-parts-and-trust-boundaries)
3. [A file that somebody else made](#3-a-file-that-somebody-else-made)
4. [Running a test case](#4-running-a-test-case)
5. [Pages](#5-pages)
6. [Secrets](#6-secrets)
7. [Packages of a test case](#7-packages-of-a-test-case)
8. [Sending a report to a server](#8-sending-a-report-to-a-server)
9. [Debugging](#9-debugging)
10. [Limits and open items](#10-limits-and-open-items)

## 1. What is protected

- **The machine and the account that run Alyvix.** Opening, validating or converting a file must
  never run anything from it, and must not use the memory or the processor without a limit.
- **The secrets of a run**: the values of secret parameters, sensitive values typed into fields,
  HTTP credentials, and the token for a server. They must not reach a report, a log, a picture, a
  video, a trace or the terminal.
- **The files of the user.** A test case or a page reads and writes only where the run lets it.
- **The report.** What a report says must be what the run did.

## 2. Parts and trust boundaries

```mermaid
flowchart LR
    subgraph user["Account of the user"]
        HOST["Host: Alyvix Studio, a runner,<br/>or the command line"]
        SESSION["Session process<br/>alyvix session --stdio"]
        CODE["Code of the test case<br/>code nodes, pytest files"]
        IDE["IDE of the user"]
    end
    FILE[("Test case file<br/>.alyvix")]
    REPORT[("Report file<br/>.report.alyvix")]
    BROWSER["Browser and its pages"]
    INDEX["Package index"]
    SERVER["Alyvix Server"]

    HOST -->|"commands, checked against the protocol schema"| SESSION
    SESSION -->|"events and answers, secrets masked"| HOST
    FILE -->|"read with limits, never executed on open"| SESSION
    SESSION -->|"only in a run: executes it"| CODE
    SESSION -->|"steps of the test case"| BROWSER
    BROWSER -->|"content, console messages, recorder messages"| SESSION
    SESSION -->|"written whole, secrets masked"| REPORT
    REPORT -->|"read with limits, each line checked"| SESSION
    INDEX -->|"wheels only, pinned versions, optional hashes"| SESSION
    HOST -->|"HTTPS, token from the environment"| SERVER
    IDE -->|"debug protocol on 127.0.0.1"| SESSION
```

*The parts of a run and what passes between them. Everything inside the box runs with the rights
of the same account; the files, the pages, the package index and the server are outside it.*

| Part | Trusted with | Not trusted for |
| --- | --- | --- |
| The host (Studio, a runner, the command line) | Everything: it starts the session and gives it the secrets | Nothing is hidden from it but the values of secrets in what the session reports |
| A test case file, before a run | Nothing | Its content is data: sizes, names, numbers and code are checked or only parsed |
| A test case that the user runs | The rights of the account: its code is Python | The values of secrets in the report and the log are still masked |
| A report file | Nothing | Read with limits, every line checked against the schema, texts cleaned before they are printed |
| A page in the browser | What the steps of the test case give it | It cannot make the session raise an error, read a file, or get an error text back |
| The package index | The wheels of the versions that the test case pins | With `--hashes`, only files with the given SHA-256 |
| An Alyvix Server | The report that is sent to it | Its answer is bounded, cleaned, and never followed to another address |

## 3. A file that somebody else made

Opening a file (`load` of a session, `alyvix validate`, `alyvix report show`, `alyvix convert`,
`alyvix packages install`) never runs code of the file: code is parsed and compiled to check it,
never executed, and a script that is converted is neither imported nor run.

- **The archive.** The reader (`native/crates/alyvix-format`) takes the list of entries from the
  central directory only, refuses an entry whose local header says something else, overlapping
  entries, encryption, links, folders, more than 4096 entries, an entry over 256 MiB and a file
  over 512 MiB unpacked. Names are a closed list of patterns: no `..`, no absolute path, no drive,
  no control character, no device name. No entry is ever written to disk under its own name.
- **Limits before parsing.** Parsing takes many times the size of a text in memory, so the size
  is checked first: 16 MiB for a JSON document (`testcase.read_json`), 64 MiB for the lines of a
  report or its network log, 2 MiB for a code file (`flow.code.parse`). A document that `save`
  could not read back is not written.
- **Numbers.** `NaN`, `Infinity` and a number too large to be a number (`1e999`) are refused: no
  answer of a session could carry them. Lists and objects nested more than 256 levels deep are refused, on every version of Python.
- **The terminal.** A text of a file, of a script or of a page is printed without the characters
  that could control the terminal (`cli/terminal.py`), and `report show` bounds the indent of
  spans nested without end.
- **Pictures.** A picture is refused over 100 megapixels before it is decoded, and a template of
  an image component over 16 megapixels.
- **Requirements.** A line is `name==version` and nothing else: no option, address or folder.

## 4. Running a test case

**Running a test case runs its code with the rights of the account.** A code node, a module of
`code/lib` and a pytest file are Python. Run only the test cases of people you trust, as you
would a script, and run the test cases of others on a runner in a container or under an account
of its own.

What a run still keeps, also against its own test case:

- The files that steps read and write are the assets of the archive, by bare name, or paths
  inside the working folder of the run after links are resolved.
- The values of secrets are masked in everything the run reports (section 6).
- A run installs no packages: a test case whose packages are missing is refused.

## 5. Pages

A page is content of somebody else. During a run it gets only what the steps give it.

- **The recorder.** A script of the page can call the function that the recorder puts into the
  page. A message that cannot be used is dropped: no error goes back to the page, because the
  browser library would give it the text of the error with the places of the program's files.
- **Console messages** of a page reach the log masked, cut, and without control characters when
  they are printed.
- **Downloads and uploads** stay inside the folders of the run.
- **The browser sandbox** stays on. Where the system does not allow it (some containers), the
  browser is started without it and the log says so.

## 6. Secrets

The value of a secret parameter is never written: `run.json` has `***` in its place, and every
text that the recorder keeps or sends is searched for the values, as they are, in any case of
their letters, encoded as in an address, and escaped as in JSON.

- **Pictures**: a field that got a secret or a sensitive value is covered, and so is a text of
  the page that repeats a private text, also inside a frame. The pictures of a recording are
  covered the same way when the recording follows the steps of a paused run.
- **Video and diagnostic trace**: the field shows dots while one of the two is recorded; when a
  page still shows a private text in clear, neither is stored, and the log says why.
- **Network log**: recorded without bodies; the headers and cookies that carry credentials
  become `***`, and every text is masked.
- **Short secrets**: a secret or a sensitive value shorter than four characters cannot be looked
  for inside texts. With one in the run, the diagnostic trace and the network log are not
  stored, and the log says why.
- **The log of the program** masks every record when it is made, the trace of an error included.
- **The token for a server** is read from the environment only and sent only to the given host.

## 7. Packages of a test case

`alyvix packages install` starts `pip` from the interpreter of the runtime, with `-P` so that a
`pip.py` in the current folder is never the installer, with only built packages (nothing of a
package runs while it is installed) and into a folder that gets its name only when it is whole.
With `--hashes`, `pip` runs in its hash-checking mode without dependencies, and the folder keeps
the proof of the hashes it was checked against: a set that was installed without hashes, or with
other hashes, is installed again.

## 8. Sending a report to a server

`alyvix report push` and `alyvix run --server` use HTTPS with the certificate check of the
system (plain HTTP only for this machine), send the token only to the given host, follow no
redirect, and read at most 64 KiB of the answer, which is cleaned before it is printed.

## 9. Debugging

A debug run with a breakpoint in code starts the debug server of `debugpy` on `127.0.0.1`, on a
port that the system chooses, and tells the host the port. See the first limit below.

## 10. Limits and open items

- **The debug server has no password.** Any program of this machine that finds the port can
  attach and run Python as the user who debugs, and the port stays open until the session
  process ends (in Studio: until the window of the test case is closed). This is how attaching a
  Python debugger works. Do not debug on a machine that you share with accounts you do not trust.
- **A page can make up recorder messages.** During a recording, a script of the page can add
  steps that the user did not do, and can make a text typed into a password field be recorded
  as a plain value. Steps hold data only, never code, and the user sees them in the editor
  before saving. The functions of the browser library's own recorder are callable from the page
  as well ([docs/browser-library-coverage.md](docs/browser-library-coverage.md)).
- **Between two steps** a page can show a private text that no check sees; a text drawn as a
  picture, or inside a shadow tree, is not found either.
- **A converted script keeps what it said.** `ignore_https_errors` of a script becomes the
  setting of the test case, and a password written in a script becomes the default of a
  variable, in clear as it was. Read the settings and the variables after a conversion.
- **The hashes in the manifest of a file are names, not a seal.** They tell two versions apart;
  they are not compared with the content when a file is opened. Reports are sealed when they
  are written, and a server computes its own hashes.
- **Vision work is bounded for each picture, not in total.** A test case with many image
  components of the largest size uses much memory when it runs or when its components are tried.
- **A report file has the permissions of the folder it is written in.** It holds pictures and
  addresses of the pages: keep the folder of the reports private.
- **A server that answers very slowly** holds `alyvix report push` for its whole time limit at
  every read.
