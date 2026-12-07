<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Coverage of the browser library

Alyvix drives the browser with Playwright, pinned to version 1.65.3. The rule of the product
is that everything the library can do must be usable from Alyvix. This page says how each
group of features of its public interface is reached, and what is still missing.

There are three ways to reach a feature:

| Way | What it is | Measured |
| --- | --- | --- |
| **Node** | A node of the catalog (`alyvix/spec/nodes/web.json`), used in a graph | Yes, as a span with the detail level of the node |
| **Code** | A function of `alyvix.web`, called from a `code.python` or `code.script` node | Yes, as a detail span under the code node |
| **Raw page** | The page object of the library itself, from `web.raw_page()` or from a script that imports the library | Yes, one span for each action. Not built yet: it comes with the runner of plain scripts |

```mermaid
flowchart LR
    GRAPH["Graph of a test case"]
    CODE["Code node (code.python, code.script)"]
    NODES["Web nodes (alyvix/nodes/web.py)"]
    FACADE["alyvix.web (alyvix/web/facade.py)"]
    RAW["web.raw_page(), not built yet"]
    ACTIONS["alyvix/web/actions.py"]
    SESSION["WebSession (alyvix/web/session.py)"]
    LIBRARY["Browser library (Playwright)"]
    GRAPH -->|"runs"| NODES
    GRAPH -->|"runs"| CODE
    CODE -->|"calls"| FACADE
    CODE -.->|"will call"| RAW
    NODES -->|"one action for each node"| ACTIONS
    FACADE -->|"the same actions"| ACTIONS
    ACTIONS -->|"timed, masked, with a timeout"| SESSION
    SESSION -->|"page, locator and context calls"| LIBRARY
    RAW -.->|"the page object itself"| LIBRARY
```

*The three ways from a test case to the library. A node and a function of `alyvix.web` call the
same action, so they are measured and masked in the same way. The raw page (dotted) gives the
object of the library to the code: it reaches every feature of the tables below.*

## What is covered

| Group of the library | Calls | Node | Code |
| --- | --- | --- | --- |
| Navigation | `goto`, `reload`, `go_back`, `go_forward`, `wait_for_url` | `web.goto`, `web.reload`, `web.back`, `web.forward`, `web.expect_url` | `goto`, `reload`, `back`, `forward`, `expect_url` |
| Finding elements | `get_by_role`, `get_by_text`, `get_by_label`, `get_by_placeholder`, `get_by_alt_text`, `get_by_title`, `get_by_test_id`, `locator` (CSS, XPath), `filter`, `and_`, `or_`, `nth`, `first`, `last`, `frame_locator` | The locator of a node: strategies `role`, `text`, `label`, `placeholder`, `alt`, `title`, `test_id`, `css`, `xpath`, `frame`, with filters, `and`, `or`, `nth` and child locators | `role`, `text`, `label`, `placeholder`, `alt`, `title`, `test_id`, `css`, `xpath` |
| Pointer actions | `click`, `dblclick`, `hover`, `drag_to`, `scroll_into_view_if_needed`, scrolling the page, `focus` | `web.click` (also with `follow_href`), `web.dblclick`, `web.hover`, `web.drag_and_drop`, `web.scroll`, `web.focus` | `click`, `dblclick`, `hover`, `drag_and_drop`, `scroll`, `focus` |
| Form actions | `fill`, `press_sequentially`, `press`, `check`, `uncheck`, `select_option`, `set_input_files` | `web.fill`, `web.type`, `web.press`, `web.check`, `web.uncheck`, `web.select`, `web.upload_file` | `fill`, `type_text`, `press`, `check`, `uncheck`, `select`, `upload_file` |
| Waiting | `wait_for` (attached, detached, visible, hidden) | `web.wait_for` | `wait_for` |
| Assertions | `to_be_visible`, `to_have_text`, `to_contain_text`, `to_have_value`, `to_be_checked`, `aria_snapshot` | `web.assert_visible`, `web.assert_text`, `web.assert_value`, `web.assert_checked`, `web.assert_snapshot` | `assert_visible`, `assert_text`, `assert_value`, `assert_checked`, `assert_snapshot` |
| Reading | `inner_text`, `input_value`, `get_attribute`, `count`, `evaluate`, `screenshot` | `web.get_text`, `web.get_value`, `web.get_attribute`, `web.count`, `web.evaluate`, `web.screenshot` | `get_text`, `get_value`, `get_attribute`, `count`, `evaluate`, `screenshot` |
| Pages | `new_page`, `pages`, pop-ups, `close` | `web.new_page`, `web.switch_page`, `web.close_page`, `web.close_browser` | `new_page`, `switch_page`, `close_page`, `close_browser` |
| Dialogs and downloads | `Dialog.accept`, `Dialog.dismiss`, `expect_download`, `Download.path` | `web.dialog`, `web.download` | `dialog`, `download` |
| Emulation | viewport, device presets, locale, time zone, colour scheme (options of the context, and `set_viewport_size`) | `settings.browser` of the test case, `web.emulate`, `web.set_viewport` | `emulate`, `set_viewport` |
| Certificates | `ignore_https_errors` | `settings.browser.ignore_certificate_errors` | The same setting |
| HTTP calls | `APIRequestContext.fetch` | `web.request` | `request` |
| Recording | `record_video_dir`, `record_har_path`, `tracing` | `settings.artifacts` of the test case | The same settings |
| Requests of the page | `request`, `requestfinished`, `requestfailed` events, `Request.timing`, `Request.sizes` | `perf.watch_request`, and the detail levels `network` and `full` | `perf.watch_request`, `perf.measure(detail=...)` |

A device, a locale and a time zone are fixed by the library when it makes the context of the
browser. So `web.emulate` works only before the first step in the browser.

## What is missing

Each line is a gap of the nodes and of `alyvix.web`. Until its task is done, the feature is
reached only through the raw page.

| Group of the library | Calls | Plan |
| --- | --- | --- |
| More assertions | `to_be_enabled`, `to_be_disabled`, `to_be_editable`, `to_be_hidden`, `to_be_focused`, `to_be_empty`, `to_be_attached`, `to_be_in_viewport`, `to_have_count`, `to_have_attribute`, `to_have_class`, `to_contain_class`, `to_have_css`, `to_have_id`, `to_have_role`, `to_have_values`, `to_have_title`, `to_have_url`, the accessible name, description and error message, `to_have_js_property`, and the negative form of each | Nodes and functions |
| More reads | `inner_html`, `content`, `title`, `url`, `is_visible`, `is_enabled`, `is_editable`, `is_checked`, `bounding_box`, `all_inner_texts` | Nodes and functions |
| More actions | `tap`, `clear`, `blur`, `select_text`, `dispatch_event`, `set_checked`, `drop` | Nodes and functions |
| Low-level input | `keyboard.down`, `keyboard.up`, `keyboard.insert_text`, `mouse.move`, `mouse.down`, `mouse.up`, `mouse.click` on coordinates, `touchscreen.tap` | Nodes and functions; the mouse and the keyboard on coordinates come with the vision nodes |
| More waits | `wait_for_load_state`, `wait_for_function`, `expect_response`, `expect_request`, `expect_console_message`, `expect_event` | Nodes and functions |
| Cookies and storage | `cookies`, `add_cookies`, `clear_cookies`, `storage_state`, `set_storage_state`, `local_storage`, `session_storage` | Nodes and functions |
| Context settings | `set_geolocation`, `grant_permissions`, `clear_permissions`, `set_offline`, `set_extra_http_headers`, HTTP credentials, the user agent, `emulate_media` (print, reduced motion, forced colours) | Settings of the test case, nodes and functions |
| Changing the network | `route`, `unroute`, `Route.abort`, `Route.fulfill`, `Route.continue_`, `route_from_har`, `route_web_socket` | Nodes and functions |
| Messages of the page | `console_messages`, `page_errors`, the `console` and `pageerror` events | Lines of the run log, by a setting |
| Scripts and styles | `add_init_script`, `add_script_tag`, `add_style_tag`, `set_content` | Nodes and functions |
| Uploads | `set_input_files` with a file from the assets of the test case, `FileChooser` | `web.upload_file` reads the assets |
| Documents | `pdf` | A node and a function |
| Time | `clock` (install, fast forward, pause) | Nodes and functions |
| Locator handlers | `add_locator_handler`, `remove_locator_handler` (an overlay that may appear at any time) | A node and a function |

## What stays with the raw page

These parts of the library are not planned as nodes. They are tools for code, or they change
how the browser itself is started, which the run owns.

| Group of the library | Calls | Why |
| --- | --- | --- |
| Handles | `ElementHandle`, `JSHandle`, `evaluate_handle`, `query_selector` | The library itself discourages them in favour of locators; a handle is an object of code, not a value of a graph |
| Functions for the page | `expose_function`, `expose_binding` | They call code of the test case from the page: only code can give that function |
| Workers and web sockets | `workers`, `service_workers`, `expect_worker`, `expect_websocket`, `WebSocket` events | Event streams that need code to be read |
| The developer protocol | `new_cdp_session`, `CDPSession.send` | Chromium only, and outside what the library keeps stable |
| How the browser starts | `launch`, `launch_persistent_context`, `connect`, `connect_over_cdp`, more than one context, proxy settings | The run starts one browser and one context, with its sandbox and its recording; a script that starts a browser of its own is measured, but it is another browser |
| Developer tools | `pause`, `pick_locator`, `highlight`, `screencast`, `debugger`, `Selectors.register` | Tools for writing a test, which Studio gives with its recorder and inspector |
| Default timeouts | `set_default_timeout`, `set_default_navigation_timeout` | Every step has the time that is left to its node |
