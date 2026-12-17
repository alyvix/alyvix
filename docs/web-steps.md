<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Web steps

How the steps in the browser work and how they are measured.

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
folder of the platform, or `browsers` in the folder that `ALYVIX_DATA_DIR` names), so every
environment on the machine shares
them. A Python that brings its browsers with it (the folder `browsers` inside it, as the offline
installer of Alyvix Studio makes it) uses those until the user installs some: `alyvix browsers
install` always writes to the folder of the user, and adds the browsers that were brought.*

Which features of the browser library have a node or a function of `alyvix.web` is in
[docs/browser-library-coverage.md](browser-library-coverage.md): every group has one, and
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
