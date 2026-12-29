<!--
SPDX-FileCopyrightText: 2026 Alan Pipitone
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Converting scripts

## A Python script

`alyvix convert SCRIPT` reads a Python script that uses the browser library and writes a test
case that does the same: a script as the code generator of the library writes it (`with
sync_playwright() as playwright: ...`, also with `async` and `await`), or a pytest file with
`def test_...(page)` functions. The script is read, never run.

```sh
alyvix convert login.py                   # writes login.alyvix next to the script
alyvix convert login.py -o portal.alyvix  # another name; --force writes over a file
alyvix convert login.py --report notes.json   # also writes the notes for a program
alyvix convert login.py --as-script       # one node that runs the script as it is
```

With `--as-script` the script is not taken apart: it runs as it is, each action in the browser
is still a measure, and its steps can be changed only in the code (see [Code that calls the
browser library itself](code-nodes.md#code-that-calls-the-browser-library-itself)). Without it the script becomes nodes that can be edited in the
graph, and a step after a failure is reported as `not_executed`.

```text
Wrote login.alyvix: 13 nodes, 1 of them hold code of the script.
  line 16 (kept as code): Lines 16 to 18 of the script have no node: kept as code.
```

```mermaid
flowchart TD
    SCRIPT["Python script"]
    TREE["Syntax tree (ast of the standard library)"]
    STATEMENT["One statement (convert/python.py)"]
    TABLE["Mapping table (convert/mapping.py)"]
    NODES["Nodes and edges in the draft (convert/draft.py)"]
    CHECK{"flow.check: can the graph run?"}
    CODE["code.python node that keeps the statement, with its file under code/"]
    FILE["Test case file, with the notes for the user"]
    SCRIPT -->|"parsed, never run"| TREE
    TREE -->|"statement after statement"| STATEMENT
    STATEMENT -->|"which node does this call?"| TABLE
    TABLE -->|"node type and inputs"| NODES
    STATEMENT -->|"no rule knows it"| CODE
    NODES -->|"checked after each statement"| CHECK
    CHECK -->|"yes: the nodes stay"| FILE
    CHECK -->|"no: the nodes are taken back"| CODE
    CODE -->|"reads and sets variables"| FILE
```

*How a script becomes a test case. Each statement is tried on its own: when the mapping table
and the rules know it, its nodes are added and the whole test case is checked as `alyvix
validate` checks it. Nodes that would not pass are taken back and the statement is kept as
code, so a converted script is always a test case that can run.*

| In the script | In the test case |
| --- | --- |
| `page.goto(...)`, `page.get_by_role(...).click()`, `fill`, `press`, `check`, `select_option`, ... | The web node of the same action; the element as a locator of the node, with `filter`, `nth`, `first`, `last`, frames and nested locators |
| `expect(element).to_be_visible()`, `to_have_text`, `to_have_count`, ..., `expect(page).to_have_title`, and their `not_to_` forms | The assertion node; `re.compile(...)` becomes a pattern |
| `launch`, `new_context(viewport=..., locale=...)` | The engine and the settings of the browser of the test case; the first page is the one a run opens |
| A second page, `with page.expect_popup()`, `page.close()` | `web.new_page`, `web.switch_page` before a step on another page, `web.close_page` |
| `with page.expect_download(): ....click()` | `web.download` |
| `page.once("dialog", lambda dialog: dialog.accept())` | `web.dialog` |
| `timeout=5000` of a call, `set_default_timeout` | The time budget of the node (`timeout_ms`) |
| `name = <value>`, a constant of the module | A variable of the test case, and `data.set_variable` |
| `os.environ["NAME"]`, `os.getenv("NAME", "default")` | A parameter `name`; a secret when its name says so (`password`, `token`, `secret`) |
| An f-string or `+` of texts and variables | A text template (`${name}`) |
| `==`, `<`, `and`, `or`, `not`, `+`, `-`, `*`, `len`, `str`, `int`, `float`, `items[0]` | The pure nodes `compare.*`, `logic.*`, `math.*`, `list.*`, `convert.*` |
| `text = element.inner_text()`, `count()`, `is_visible()`, `page.title()`, `page.url` | The node that reads, then the variable |
| `if` / `else`, `for item in items`, `for index in range(...)`, `while`, `break` | `flow.if`, `flow.for_each`, `flow.for_range`, `flow.while`, `flow.break_loop` |
| `print(...)` | `util.log` |
| `page.wait_for_timeout(500)` | `flow.delay` |
| Each `def test_...(page)` of a pytest file | A group with the name of the test; the browser is closed between two tests, as each test of the plug-in has a context of its own |
| The fixture `browser_context_args` of a pytest file, returning `{"locale": ..., "viewport": ...}` | The settings of the browser of the test case |
| `NAME = os.getenv(...)` at the top of the script | A parameter, given to the variable `NAME` before the first step |
| Anything else: a helper function, `try`, a comprehension, an unusual call | A `code.python` node with the statements as they are |

A code node that is kept gets the variables it reads as inputs and gives back the ones that
the script reads later; its page is `web.raw_page()`, the page of the run; the imports and
the functions of the script that it uses are copied into its file; what it prints goes to the
run log. The command lists each of these nodes with the lines of the script, and says when
one needs a look: it uses something a test case does not have (a fixture, a download object),
or has a `return`. A line at the top of the script that is neither a definition nor a value
(`print(...)`, `logging.basicConfig(...)` before or after the steps) is not in the test case,
and the command says so.

With `--report FILE` the command also writes the notes as one JSON object, for a program that
reads them; the printed lines stay the same. A report file that is already there is refused,
as for `--output`, and nothing is written; `--force` writes over it.

```json
{
  "script": "login.py",
  "counts": {"code": 1, "attention": 0, "info": 0},
  "notes": [
    {"kind": "code", "line": 16, "message": "Lines 16 to 18 of the script have no node: kept as code.", "node": "n9"}
  ]
}
```

`line` is 0 for a note about the script as a whole; `node` is the node of the test case that the
note is about, or null.

`alyvix.convert.python.convert(source)` gives the same result to a program: the document of
the test case, the code files and the notes. `alyvix.convert.script.convert_file(path)` reads
the file first, with the limits of the command (at most 2 MiB, text in UTF-8) and the language
that the ending of its name says. A host of the session protocol gets the same result with the
command `convert`, which writes no file (see [alyvix/spec/session-protocol.md](../alyvix/spec/session-protocol.md)).

The folder `tests/conversions/` holds scripts as people and the code generator of the library
write them, each with the whole result that the converter must give; the docstring of
`tests/test_convert_fixtures.py` says how to write the expected results again after a wanted
change of the converter.

## A TypeScript or JavaScript script

The same command reads a script in TypeScript or JavaScript; the ending of the file name says
the language (`.ts`, `.js`, `.mjs`, `.cjs`, `.mts`, `.cts`, and `.tsx` or `.jsx` for a file with
tags). Three shapes of script are read:

- a script as the code generator of the library writes it, with `import` or `require`;
- a file of the test runner of the library: `test`, `test.describe`, the hooks, `test.step`,
  `test.use`;
- a journey of Elastic Synthetics: `journey`, `step`, `before`, `after`, `params`.

```sh
alyvix convert login.spec.ts              # writes login.spec.alyvix next to the script
alyvix convert journey.js -o portal.alyvix
```

```mermaid
flowchart TD
    SCRIPT["TypeScript or JavaScript script"]
    PARSER["parse_script of the native module (tree-sitter)"]
    READER["The reader (convert/typescript.py)"]
    TWIN["Syntax tree of the Python script that does the same"]
    PYTHON["The Python converter (convert/python.py)"]
    STUB["code.python node that fails, with the lines as a comment"]
    FILE["Test case file, with the notes for the user"]
    SCRIPT -->|"text, never run"| PARSER
    PARSER -->|"syntax tree"| READER
    READER -->|"await goes, getByRole is get_by_role, options are keyword arguments"| TWIN
    READER -->|"a line that Python cannot say"| STUB
    TWIN -->|"same mapping table, same checks"| PYTHON
    PYTHON -->|"nodes, and code that runs"| FILE
    STUB -->|"listed as: look at this"| FILE
```

*How a TypeScript or JavaScript script becomes a test case. The script is written again as
the Python script that does the same with the synchronous interface of the library, and the
Python converter makes the nodes: the two languages give the same test case for the same
script.*

| In the script | In the test case |
| --- | --- |
| `await page.getByRole('button', { name: 'Buy' }).click({ timeout: 5000 })` | What `page.get_by_role("button", name="Buy").click(timeout=5000)` becomes: see the table above |
| `/sign in/i`, `` `row ${name}` ``, `process.env.NAME`, `items.length`, `===`, `&&`, `!` | A pattern, a text template, a parameter, and the pure nodes |
| `const popupPromise = page.waitForEvent('popup')` ... `await popupPromise` | `web.switch_page` to the new page, as for `with page.expect_popup()` |
| `page.evaluate(() => document.title)` | `web.evaluate` with the text of the function, which the page runs |
| `test('name', async ({ page }) => {...})` | A group with the name of the test, after the names of its `describe`; the browser is closed between two tests |
| `test.step('name', ...)`, `step('name', ...)` of a journey | A group with that name and its measure enabled, inside the group of the test (or of the step around it). The steps of a file without a `journey` are in a group named "journey" |
| `test.use({ viewport, locale })` | The settings of the browser of the test case; `...devices['iPhone 13']` is named in a note, to be set by hand |
| `test.beforeEach`, `test.beforeAll`, `before` | At the start of each test, or of the first one |
| `test.afterAll`, `after`, and `test.afterEach` of a file with one test | The Exit graph, which runs whatever happened |
| `test.afterEach` of a file with several tests | At the end of each test; the command says that it does not run when the test fails |
| `params.name` of a journey | A parameter `name` |
| `expect(value).toBe(other)`, `toEqual`, `toContain`, `toBeGreaterThan`, `toBeTruthy` | `assert` in a code node |
| A line without a node that Python can say: `try` and `catch`, an unusual call of the library | A `code.python` node with the line written again in Python. It runs; the command lists it and asks to check that it does the same |
| A line that Python cannot say: a helper of another module, `Promise.all`, a function with statements, `names.map(...)` | A `code.python` node that keeps the lines as a comment and fails until its code is written. The command lists it as "look at this", with the variables the code must give |

A file that is not valid TypeScript or JavaScript is refused with the line of the problem, and
so is a file that is not a script of the library. `alyvix.convert.typescript.convert(source, tsx=False)`
gives the result to a program, in the same form as the Python converter.
