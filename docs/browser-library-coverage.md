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
| **Raw page** | The page object of the library itself, from `web.raw_page()`, from a script that starts the library, or from a test file for pytest | Yes: each action, navigation, assertion and wait is a detail span under the code node (`alyvix/web/library_hook.py`); a call that only reads is part of the time of its code node |

```mermaid
flowchart LR
    GRAPH["Graph of a test case"]
    CODE["Code node (code.python, code.script)"]
    NODES["Web nodes (alyvix/nodes/web.py)"]
    FACADE["alyvix.web (alyvix/web/facade.py)"]
    RAW["web.raw_page()"]
    ACTIONS["alyvix/web/actions.py"]
    SESSION["WebSession (alyvix/web/session.py)"]
    LIBRARY["Browser library (Playwright)"]
    GRAPH -->|"runs"| NODES
    GRAPH -->|"runs"| CODE
    CODE -->|"calls"| FACADE
    CODE -->|"calls"| RAW
    NODES -->|"one action for each node"| ACTIONS
    FACADE -->|"the same actions"| ACTIONS
    ACTIONS -->|"timed, masked, with a timeout"| SESSION
    SESSION -->|"page, locator and context calls"| LIBRARY
    RAW -->|"the page object itself"| LIBRARY
```

*The three ways from a test case to the library. A node and a function of `alyvix.web` call the
same action, so they are measured and masked in the same way. The raw page gives the
object of the library to the code: it reaches every feature of the tables below.*

## What is covered

| Group of the library | Calls | Node | Code |
| --- | --- | --- | --- |
| Navigation | `goto`, `reload`, `go_back`, `go_forward`, `wait_for_url` | `web.goto`, `web.reload`, `web.back`, `web.forward`, `web.expect_url` | `goto`, `reload`, `back`, `forward`, `expect_url` |
| Finding elements | `get_by_role`, `get_by_text`, `get_by_label`, `get_by_placeholder`, `get_by_alt_text`, `get_by_title`, `get_by_test_id`, `locator` (CSS, XPath), `filter`, `and_`, `or_`, `nth`, `first`, `last`, `frame_locator` | The locator of a node: strategies `role`, `text`, `label`, `placeholder`, `alt`, `title`, `test_id`, `css`, `xpath`, `frame`, with filters, `and`, `or`, `nth` and child locators | `role`, `text`, `label`, `placeholder`, `alt`, `title`, `test_id`, `css`, `xpath` |
| Pointer actions | `click`, `dblclick`, `hover`, `drag_to`, `scroll_into_view_if_needed`, scrolling the page, `focus`, `tap`, `blur`, `select_text`, `dispatch_event` | `web.click` (also with `follow_href`), `web.dblclick`, `web.hover`, `web.drag_and_drop`, `web.scroll`, `web.focus`, `web.tap` (an element, or a point of the page with `touchscreen.tap`), `web.blur`, `web.select_text`, `web.dispatch_event` | `click`, `dblclick`, `hover`, `drag_and_drop`, `scroll`, `focus`, `tap`, `blur`, `select_text`, `dispatch_event` |
| Form actions | `fill`, `press_sequentially`, `press`, `check`, `uncheck`, `set_checked`, `clear`, `select_option`, `set_input_files`, `FileChooser.set_files`, `drop` | `web.fill`, `web.type`, `web.press`, `web.check`, `web.uncheck`, `web.set_checked`, `web.clear`, `web.select`, `web.upload_file` (a file of the assets of the test case or a file that the run wrote; `chooser` for a file chooser), `web.drop` | `fill`, `type_text`, `press`, `check`, `uncheck`, `set_checked`, `clear`, `select`, `upload_file`, `drop` |
| Low-level input | `keyboard.down`, `keyboard.up`, `keyboard.insert_text`, `mouse.move`, `mouse.down`, `mouse.up`, `mouse.click` on coordinates of the page | `web.key` (`action` down or up), `web.insert_text` (it takes no secret), `web.mouse` (`action` move, down, up or click) | `key`, `insert_text`, `mouse` |
| Waiting | `wait_for` (attached, detached, visible, hidden), `wait_for_load_state`, `wait_for_function`, `expect_request`, `expect_response`, `expect_console_message`, the `pageerror` event, `wait_for_event` | `web.wait_for`, `web.wait_for_load`, `web.wait_for_function`, `web.wait_for_request` (`answered` for the answer), `web.wait_for_message` (`error` for an error of a script), `web.wait_for_event` | `wait_for`, `wait_for_load`, `wait_for_function`, `wait_for_request`, `wait_for_message`, `wait_for_event` |
| Assertions | `to_be_visible`, `to_have_text`, `to_contain_text`, `to_have_value`, `to_have_values`, `to_be_checked`, `aria_snapshot`, `to_be_enabled`, `to_be_disabled`, `to_be_editable`, `to_be_hidden`, `to_be_focused`, `to_be_empty`, `to_be_attached`, `to_be_in_viewport`, `to_have_count`, `to_have_attribute`, `to_have_class`, `to_contain_class`, `to_have_css`, `to_have_id`, `to_have_role`, `to_have_accessible_name`, `to_have_accessible_description`, `to_have_accessible_error_message`, `to_have_js_property`, `to_have_title`, `to_have_url`, and the negative form of each | `web.assert_visible`, `web.assert_text`, `web.assert_value`, `web.assert_values`, `web.assert_checked`, `web.assert_snapshot`, `web.assert_state` (`state` enabled, disabled, editable, hidden, focused, empty, attached, in_viewport), `web.assert_count`, `web.assert_property` (`property` attribute, class, contains_class, css, id, role, accessible_name, accessible_description, accessible_error_message), `web.assert_js_property`, `web.assert_page` (title or url). The negative form is the input `negate` (and `visible` or `checked` set to false) | `assert_visible`, `assert_text`, `assert_value`, `assert_values`, `assert_checked`, `assert_snapshot`, `assert_state`, `assert_count`, `assert_property`, `assert_js_property`, `assert_page`, each with `negate` |
| Reading | `inner_text`, `all_inner_texts`, `input_value`, `get_attribute`, `inner_html`, `content`, `title`, `url`, `is_visible`, `is_hidden`, `is_enabled`, `is_disabled`, `is_editable`, `is_checked`, `bounding_box`, `count`, `evaluate`, `screenshot` | `web.get_text`, `web.get_texts`, `web.get_value`, `web.get_attribute`, `web.get_html`, `web.get_page`, `web.get_state`, `web.get_box`, `web.count`, `web.evaluate`, `web.screenshot` | `get_text`, `get_texts`, `get_value`, `get_attribute`, `get_html`, `get_page`, `get_state`, `get_box`, `count`, `evaluate`, `screenshot` |
| Scripts and styles | `add_script_tag`, `add_init_script`, `add_style_tag`, `set_content` | `web.add_script` (`every_document` for `add_init_script`), `web.add_style`, `web.set_content` | `add_script`, `add_style`, `set_content` |
| Pages | `new_page`, `pages`, pop-ups, `close` | `web.new_page`, `web.switch_page`, `web.close_page`, `web.close_browser` | `new_page`, `switch_page`, `close_page`, `close_browser` |
| Dialogs, downloads and documents | `Dialog.accept`, `Dialog.dismiss`, `expect_download`, `Download.save_as`, `pdf` (Chromium without a window only) | `web.dialog`, `web.download`, `web.pdf` | `dialog`, `download`, `pdf` |
| Locator handlers | `add_locator_handler`, `remove_locator_handler` (an overlay that may appear at any time) | `web.handle_overlay` (`action` add or remove) | `handle_overlay` |
| Emulation | viewport, device presets, locale, time zone, colour scheme, user agent, HTTP credentials (options of the context, and `set_viewport_size`), `emulate_media` (print, colour scheme, reduced motion, forced colours, contrast) | `settings.browser` of the test case (also `user_agent` and `http_credentials`, whose password is a secret parameter), `web.emulate` (also `user_agent`, `http_username`, `http_password`), `web.set_viewport`, `web.emulate_media` | `emulate`, `set_viewport`, `emulate_media` |
| Context settings | `set_geolocation`, `grant_permissions`, `clear_permissions`, `set_offline`, `set_extra_http_headers` | `web.set_geolocation`, `web.set_permissions`, `web.set_offline`, `web.set_headers` | `set_geolocation`, `set_permissions`, `set_offline`, `set_headers` |
| Time | `clock` (`install`, `fast_forward`, `run_for`, `pause_at`, `resume`, `set_fixed_time`, `set_system_time`) | `web.clock` (`action`) | `clock` |
| Cookies and storage | `cookies`, `add_cookies`, `clear_cookies`, `storage_state`, `set_storage_state`, `local_storage`, `session_storage` | `web.get_cookies`, `web.add_cookie`, `web.clear_cookies`, `web.save_storage_state`, `web.load_storage_state`, `web.get_storage`, `web.set_storage`, `web.clear_storage` (`kind` local or session) | `get_cookies`, `add_cookie`, `clear_cookies`, `save_storage_state`, `load_storage_state`, `get_storage`, `set_storage`, `clear_storage` |
| Changing the network | `route`, `unroute`, `unroute_all`, `Route.abort`, `Route.fulfill`, `Route.continue_`, `route_from_har`, `route_web_socket` | `web.route` (`action` fulfill, abort or continue), `web.unroute`, `web.route_from_har` (a network log of the assets), `web.route_web_socket` | `route`, `unroute`, `route_from_har`, `route_web_socket` |
| Certificates | `ignore_https_errors` | `settings.browser.ignore_certificate_errors` | The same setting |
| HTTP calls | `APIRequestContext.fetch` | `web.request` | `request` |
| Recording | `record_video_dir`, `record_har_path`, `tracing` | `settings.artifacts` of the test case | The same settings |
| Requests of the page | `request`, `requestfinished`, `requestfailed` events, `Request.timing`, `Request.sizes` | `perf.watch_request`, and the detail levels `network` and `full` | `perf.watch_request`, `perf.measure(detail=...)` |
| Messages of the page | the `console` and `pageerror` events | Lines of the run log when `settings.browser.log_page_messages` is true (off by default): at most 200 lines of at most 500 characters, with the private texts masked | The same setting |

A device, a locale, a time zone, a user agent and HTTP credentials are fixed by the library
when it makes the context of the browser. So `web.emulate` works only before the first step in
the browser. The other settings of the context change at any time.

### Secrets and files

- A value that a step gives to the browser outside a field (a header of `web.set_headers`, a
  cookie of `web.add_cookie`, an item of `web.set_storage`, the body of `web.route`, the
  password of the HTTP credentials) may be a secret. It becomes a private text of the run: it
  is masked in the network log, in the trace and in the lines of the run log, and a page that
  shows it in clear drops the video and the trace. `web.insert_text` and the scripts take no
  secret.
- The values that the browser gives back and that are credentials by nature are secrets: the
  values of `web.get_cookies` and `web.get_storage`. A storage state is given only as a file.
- A file that a node reads is a file of the assets of the test case (`assets/files/<name>`, by
  its name) or a file that a step of the run wrote (`web.download`, `web.pdf`,
  `web.save_storage_state`), by the path the step gave, or the file of a file parameter, which
  the one who starts the run gives. No other path of the machine, no `..`,
  no link that leaves the folder. The files that steps write stay in a folder of the run, which
  goes away when the browser closes.
- `web.route_from_har` reads only a network log of the assets, and refuses a log whose answers
  name files outside of it. A route answers only with texts of the test case.

## Internal parts of the library that Alyvix uses

The public interface of the library has no recorder: its recorder is a tool of its command
line, with a window of its own. A recording (`record.start` of the session protocol) must work
in the page exactly as that recorder does, so Alyvix runs the recorder that is inside the
installed library. No code of the library is copied into this repository.

The price is that the recorder is reached through parts of the library that are not public.
The library may rename or change them in any release, without notice. Two things guard this:

- The version of the library is exact in `pyproject.toml`, so these parts change only when
  the version is changed on purpose.
- The tests named in the table below fail when a part is gone or works in another way, so a
  new version cannot go out with a recorder that is broken in silence.

### How the recorder is made and used

```mermaid
sequenceDiagram
    participant ACTIONS as UserActions in user_actions.py
    participant CLIENT as Python client of the library
    participant DRIVER as Driver of the library
    participant TOOL as Recorder script of the library in the page
    participant BAR as Bar of user_actions.js in the page

    ACTIONS->>CLIENT: _prime, Page._impl_obj.pick_locator as a task
    CLIENT->>DRIVER: pick a locator
    DRIVER->>DRIVER: makes the one recorder of the browser, in its full form
    ACTIONS->>CLIENT: Page.cancel_pick_locator
    CLIENT-->>ACTIONS: the pick is over, the recorder stays
    ACTIONS->>CLIENT: _begin, BrowserContext._start_recording with the language jsonl
    CLIENT->>DRIVER: start the recording
    DRIVER->>TOOL: mode recording, with mark, locator, menu of actions and dialogs
    TOOL-->>DRIVER: each action of the user
    DRIVER-->>ACTIONS: action_added and action_updated, the action as JSON
    BAR->>TOOL: __pw_recorderSetMode, an assertion tool or recording
    BAR->>TOOL: __pw_recorderState every 500 ms, the mode and the place of the bar
    ACTIONS->>CLIENT: stop, BrowserContext._stop_recording
```

_From `UserActions.start` to `UserActions.stop`. The library keeps one recorder for a browser,
in the form that its first user asks for. A recording that asks first gets a small form, which
marks no element, shows no locator and has no menu. A pick of the page asks for the full form,
so `UserActions._prime` begins a pick and ends it at once, before the first recording. The bar
at the top of the page belongs to Alyvix: the library shows its own toolbar only together with
its window. The bar drives the recorder through the same page functions as that toolbar._

### The parts, what breaks without them, and the test that says so

The tests are in `tests/test_user_actions.py` unless another file is named.

| Internal part | Used by | When it changes | Test that fails |
| --- | --- | --- | --- |
| `BrowserContext._start_recording(params, event_sink)` and `_stop_recording()` of the client (`playwright/_impl/browser_context.py`) | `UserActions._begin`, `pause`, `stop` | No recording starts: `record.start` fails | `test_the_recorder_of_the_library_is_where_alyvix_uses_it` checks the two functions and their parameters |
| `Page._impl_obj.pick_locator()` of the client (`playwright/_impl/page.py`), run as a task of `Page._loop`, and the public `Page.cancel_pick_locator()` | `UserActions._prime` | The recorder is made in its small form: actions are still recorded, but nothing is marked and no locator, menu or dialog is shown | The same test for the functions; `test_the_library_marks_the_element_under_the_mouse_only_while_the_actions_are_told` for the effect |
| The same pick, and `Locator._selector` of its result | The inspector (`alyvix/web/inspector.py`): the public `pick_locator` waits until the user clicks, and the thread of the browser has other work meanwhile | The inspector picks no element | `tests/test_inspector.py` |
| `SyncBase._sync` | `UserActions`, to call the functions above from the synchronous interface | No recording starts | Every test of a recording |
| The sink methods `action_added` and `action_updated`, called with the page, the action and a line of code. With the language `jsonl` the line of code is the action as JSON, with the locator as a tree of steps | `UserActions.action_added`, `action_updated` | Actions are lost or have no locator | `test_the_actions_of_a_user_are_told_in_their_order`, `test_what_the_tools_of_the_library_make_is_told_with_its_values` |
| The names of the actions (`click`, `fill`, `press`, `check`, `uncheck`, `select`, `hover`, `setInputFiles`, `navigate`, `openPage`, `closePage`, `assertVisible`, `assertText`, `assertValue`, `assertChecked`, `assertSnapshot`) and of the steps of a locator | `_NAMES` and `to_locator` of `alyvix/web/user_actions.py` | An action with a new name is not recorded; a locator of a new shape is kept as the selector of the library | `test_what_the_tools_of_the_library_make_is_told_with_its_values`, `test_a_locator_of_the_library_becomes_a_locator_of_a_test_case` |
| The page functions `__pw_recorderState()`, `__pw_recorderSetMode(mode)` and `__pw_recorderSetOverlayState({offsetX})`, and the mode names `recording`, `assertingVisibility`, `assertingText`, `assertingValue`, `assertingSnapshot` | The bar of `alyvix/web/user_actions.js` | The assertion tools of the bar stay off or do nothing, and the bar forgets where the user moved it. Recording itself goes on | `test_the_library_marks_the_element_under_the_mouse_only_while_the_actions_are_told` (the three functions are there, and the tools are on only while the actions are told), `test_a_tool_of_the_bar_makes_an_assertion_and_the_next_click_keeps_its_own_picture` |
| The element `x-pw-glass`, in which the library draws its mark, its menu and its dialogs | `inLibrary` of `user_actions.js`, `_NO_BAR`, `_TAG_MARKS` and `_NO_MARKS` of `user_actions.py` | A click on a menu or a dialog of the library is taken for a click on the page, and the pictures of the nodes show the marks | `test_a_tool_of_the_bar_makes_an_assertion_and_the_next_click_keeps_its_own_picture`, `test_a_picture_that_covers_secrets_shows_neither_the_bar_nor_the_marks` |

### The call hook

`alyvix/web/library_hook.py` measures the calls that the code of a test case makes on the
library itself ([Code that calls the browser library itself](code-nodes.md#code-that-calls-the-browser-library-itself)). The tests are in
`tests/test_library_hook.py`.

| Internal part | Used by | When it changes | Test that fails |
| --- | --- | --- | --- |
| `ChannelOwner._wrap_api_call(func, options)` of the client (`playwright/_impl/channel_owner.py`), with `ApiCallOptions(internal=True)` for the calls of the hook itself | `install`: the function around every public call | No call of the code is measured; `install` raises when the function is gone, so the package does not load | `test_the_library_has_the_names_that_the_hook_needs`; every other test of the file for the effect |
| `capture_library_stack_trace()` (`client_stack_trace.py`): `apiName`, and `frames` with the files outside the library, the innermost first. The library names a call after the innermost function of its own folder, so the function of the hook is compiled with a file name inside that folder | The name of the span, and telling the calls of `alyvix.web` from those of the code | Spans get the name of another call, or the steps of `alyvix.web` are measured twice | `test_a_script_of_the_library_gives_one_span_per_action`, `test_the_page_of_the_run_is_measured_in_a_code_node` |
| `current_zone().data("apiZone")` (`utils/zones.py`) | A call that the library makes inside another call is not a call of the code | Inner calls become spans of their own | The same tests: they compare the whole list of spans |
| The function that a call hands over: its closure holds `params` (`selector`, `url`, `key`, `waitUntil`), and for an assertion the function inside it | The target in the name of a span; the element that gets a secret | Names without a target; a secret typed through the library is not hidden | The same tests; `tests/test_artifacts.py`, the three tests of secrets and code |
| `browser_type._launch_params(options)` and its member `headless` | The window of a browser that the code starts is the one of the run settings | A script that asks for a window opens one on a machine without a desktop | `test_a_script_of_the_library_gives_one_span_per_action` (the script asks for a window and gets none) |
| `connection.create_instrumentation()` and the listener function `run_after_create_browser_context(context)`; `BrowserContext.add_init_script(script, path)` of the client | `timing.js` in the pages of a browser that the code starts, and the browsers folder of the installation before the driver starts | Those pages are timed on the clock of the program (`timing_source` is not `browser`) | `test_a_script_of_the_library_gives_one_span_per_action` |
| The listener functions `run_before_create_browser_context(options)` (the options can still be changed there: `record_video_dir`, `record_video_size`, `record_har_path`, `record_har_content`) and `run_before_close_browser_context(context)` of `ClientInstrumentation`; the events `page` of a context and `close` of a context and of a page; `Browser.contexts`, `BrowserContext.browser`, `BrowserType.name`, `BrowserContext.close(reason)` | `alyvix/web/code_browser.py`: what the run records of a context that the code makes (video, network log, trace), from when it is made to before it closes | The browsers that the code starts are in no recording of the run; `install` raises when a listener function is gone | `test_the_library_tells_its_listeners_about_the_contexts`; `tests/test_artifacts.py`: `test_the_browser_of_a_script_is_in_the_video_the_trace_and_the_picture_of_the_run`, `test_the_contexts_that_code_makes_are_joined_with_the_recordings_of_the_run` |
| `PlaywrightContextManager.__exit__` of the synchronous interface (with `_client`, `_playwright`, `_exit_was_called`, `_client._connection`, `_client._close_promise`) and `__aexit__` of the asynchronous one; the name `Browser.close` of a call, whose first message goes to the browser object | The contexts that the code left open are closed before the library stops or the browser closes: neither tells the listener of a closing context | A script that fails, or closes nothing, has no video and no trace | `test_the_stop_of_the_library_goes_through_the_hook`; `test_a_script_that_fails_and_closes_nothing_keeps_its_video_and_its_picture`; `tests/test_video_time.py`: the `chromium-async` case |
| `Page.screencast.start(on_frame, path, size, quality, fps)` and `stop()`, the member `timestamp` of a frame; `BrowserContext.new_cdp_session(page)`, `CDPSession.send(method, params, timeout)`, `detach()`; `Page.wait_for_function(expression, arg, timeout, polling)`; `Page.video` and `Video.path()`; `Page.frames`, `Page.is_closed()`, `Page.context`, `Page._loop` | The moment of the first picture of the video of a page of the code, as for the browser of the run | The videos of a script begin at the wrong moment in the player | `tests/test_video_time.py`: `test_the_video_of_the_browser_of_a_script_shows_each_call_as_the_page_was_when_it_began`, `test_each_picture_of_the_video_of_a_script_is_shown_at_the_moment_it_was_taken` |
| `Tracing.start(name, title, snapshots, aria_snapshots, screen_snapshots, screenshots, sources, live)` and `Tracing.stop(path)` of the client; the names `Tracing.start`, `Screencast.start` and `Page.close` of a call; the names of the parts of a trace archive (`trace.trace`, `trace.network`, `trace.stacks`) | The trace of a context of the code, the joined `diagnostic.zip`, and giving way to code that records a trace or a screencast itself | No trace of the browsers of the code, or a joined trace that the viewer does not open; code that starts its own trace gets the error of the library | `test_the_contexts_that_code_makes_are_joined_with_the_recordings_of_the_run`, `test_a_script_that_records_a_trace_itself_keeps_it_and_the_run_says_so` |
| `Page._main_frame`, `Frame._page`, `Frame.evaluate(expression, arg)`, `Frame.eval_on_selector(selector, expression, arg, strict)`, `Page.screenshot(...)` with all its parameters by name, `Page.locator`, `Page.get_by_text` of the client; `_impl_obj` and `_sync` of an object of the synchronous interface | The marks of the timing, the dots on a field that gets a secret, the picture of a failure | No browser time, a video that is dropped although the field could show dots, no picture of a failure of a script | `tests/test_artifacts.py`: the three tests of secrets and code; `tests/test_pytest_node.py`: the failure picture of a test |

### What else the code relies on

- The library tells a click of the left button and a typed address about half a second late,
  and its page script listens on the document, after the listeners that `user_actions.js` puts
  on the window.
- A pick ends a recording of the library. So a recording stops for the time the inspector
  picks an element (`UserActions.pause`, `resume`).
- The cover of a secret in a picture is drawn in an `x-pw-glass` of its own, which the library
  adds for that picture only. `UserActions.picture_style` marks the ones that are there
  before the picture and hides only those, so the covers stay.

### What differs from the recorder of the library

- The toolbar is the bar of Alyvix. It has the four assertion tools and the button that
  starts or ends the recording; it has no button to pause and none to pick a locator.
- The locator next to the marked element is written as JavaScript (`getByRole(...)`): only the
  window of the library can choose another language.
- The entry "Pick locator" of the menu of a right click does nothing: it speaks to the window
  of the library, which is not there. Studio has its own inspector for that.

### Upgrading the library

1. Change the version in `pyproject.toml` and at the top of this page, install the package,
   and install its browsers (`python -m playwright install`).
2. Run `pytest tests/test_user_actions.py tests/test_inspector.py tests/test_record.py
   tests/test_library_hook.py tests/test_pytest_node.py tests/test_artifacts.py`. When
   the package does not even load ("the browser library does not have the functions of
   the call hook"), a part of the table "The call hook" moved: look for it in
   `playwright/_impl/` of the installed package. Check also that the pytest plug-in of
   the library (`pytest-playwright` in `pyproject.toml`) has a release for the new
   version.
3. If `test_the_recorder_of_the_library_is_where_alyvix_uses_it` fails, a function of the
   client moved: look for its new name in `playwright/_impl/browser_context.py` and
   `playwright/_impl/page.py` of the installed package.
4. If nothing is marked any more, the driver makes its recorder in another way: in
   `playwright/driver/package/lib/coreBundle.js` of the installed package, look at
   `Recorder.forContext` and at what a pick and a recording ask of it (`recorderMode`).
5. If the tools of the bar fail, look for the functions `__pw_recorder...` and for the mode
   names in the same file.
6. Run the whole test suite. Then record a short test case from Studio and look at the page:
   the mark with its locator, the menu of a right click, the dialog of an assertion, and a
   picture of a node without marks.
7. Update the table above when a name changed.

### What a page can reach

The functions that the recorder of the library puts into a page (`__pw_recorderRecordAction`
and the others above) can be called by any script of that page, and the library does not check
who calls them. A page can so add actions that the user did not do. Alyvix takes every action
as data (a step holds values, never code) and shows the steps to the user before they are
saved; the limit is listed in [SECURITY.md](../SECURITY.md).

## What is missing

Nothing: every group of the library above is reached by a node and by a function of
`alyvix.web`. The groups below stay with the raw page on purpose.

## What stays with the raw page

These parts of the library are not planned as nodes. They are tools for code, or they change
how the browser itself is started, which the run owns.

| Group of the library | Calls | Why |
| --- | --- | --- |
| Handles | `ElementHandle`, `JSHandle`, `evaluate_handle`, `query_selector` | The library itself discourages them in favour of locators; a handle is an object of code, not a value of a graph |
| Functions for the page | `expose_function`, `expose_binding` | They call code of the test case from the page: only code can give that function |
| Workers and web sockets | `workers`, `service_workers`, `expect_worker`, `expect_websocket`, `WebSocket` events | Event streams that need code to be read |
| The developer protocol | `new_cdp_session`, `CDPSession.send` | Chromium only, and outside what the library keeps stable |
| How the browser starts | `launch`, `launch_persistent_context`, `connect`, `connect_over_cdp`, more than one context, proxy settings | The run starts one browser and one context, with its sandbox and its recording; a script that starts a browser of its own is measured and recorded, but it is another browser, without the sandbox choice and the settings of the run |
| Developer tools | `pause`, `pick_locator`, `highlight`, `screencast`, `debugger`, `Selectors.register` | Tools for writing a test, which Studio gives with its recorder and inspector. The inspector of a session uses `pick_locator`, `cancel_pick_locator`, `highlight`, `hide_highlight`, `aria_snapshot` and `get_by_ref` itself; a test case cannot call them |
| Default timeouts | `set_default_timeout`, `set_default_navigation_timeout` | Every step has the time that is left to its node |
