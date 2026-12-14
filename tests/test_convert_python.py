# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The converter of Python scripts of the browser library: what becomes nodes, what stays
code, and a converted script that runs in a browser."""

import json
import textwrap
from pathlib import Path
from typing import Any

import pytest
from code_cases import run_code

from alyvix import flow, spec, testcase
from alyvix.cli import main
from alyvix.convert import mapping
from alyvix.convert.python import Conversion, ConversionError, convert

PAGES: dict[str, str | bytes] = {
    "/orders": """<title>Orders</title>
        <input placeholder="Order"
            onkeydown="if (event.key === 'Enter') location.href = '/orders/' + this.value">""",
    "/orders/42": """<title>Order 42</title><h1>Order 42</h1>
        <p id="words">three small words</p>
        <ul><li>pen</li><li>ink</li></ul>
        <span data-testid="total">12.50</span>""",
}

# As the code generator of the library writes a script.
GENERATED = """
import os
import re
from playwright.sync_api import Playwright, sync_playwright, expect


def run(playwright: Playwright) -> None:
    browser = playwright.firefox.launch(headless=False)
    context = browser.new_context(viewport={"width": 800, "height": 600}, locale="it-IT")
    page = context.new_page()
    page.goto("https://example.com/")
    page.get_by_role("link", name="More information").click()
    page.get_by_label("User").fill("bob")
    page.get_by_label("Password").fill(os.environ["PORTAL_PASSWORD"])
    page.get_by_role("button", name=re.compile("sign in", re.IGNORECASE)).click(timeout=5000)
    expect(page.get_by_role("heading", name="Welcome")).to_be_visible()
    expect(page.locator("#total")).not_to_have_text("0")
    expect(page).to_have_title(re.compile("Portal"))
    with page.expect_popup() as page1_info:
        page.get_by_role("link", name="Help").click()
    page1 = page1_info.value
    page1.get_by_text("Close").first.click()
    page1.close()
    page.locator("#rows").get_by_role("row").filter(has_text="Total").nth(1).hover()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_role("button", name="Delete").click()
    page.wait_for_timeout(500)

    # ---------------------
    context.close()
    browser.close()


with sync_playwright() as playwright:
    run(playwright)
"""


def converted(script: str) -> Conversion:
    found = convert(textwrap.dedent(script))
    # A converted script is a test case that can run.
    assert flow.check(found.testcase, dict(found.code)) == []
    return found


def nodes(found: Conversion) -> list[dict[str, Any]]:
    made: list[dict[str, Any]] = found.testcase["graphs"]["main"]["nodes"]
    return made[1:]


def types(found: Conversion) -> list[str]:
    return [node["type"] for node in nodes(found)]


def values(node: dict[str, Any]) -> dict[str, Any]:
    """The values written in a node, by input."""
    return {pin: source.get("value", source) for pin, source in node.get("inputs", {}).items()}


def in_function(body: str) -> str:
    """A script that does `body` with a page."""
    head = "from playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n"
    setup = "browser = p.chromium.launch()\npage = browser.new_page()\n"
    return head + textwrap.indent(setup + textwrap.dedent(body), "    ")


def test_a_script_of_the_code_generator_becomes_nodes() -> None:
    found = converted(GENERATED)
    assert types(found) == [
        "web.goto",
        "web.click",
        "web.fill",
        "web.fill",
        "web.click",
        "web.assert_visible",
        "web.assert_text",
        "web.assert_page",
        "web.click",
        "web.switch_page",
        "web.click",
        "web.close_page",
        "web.hover",
        "web.dialog",
        "web.click",
        "flow.delay",
    ]
    made = nodes(found)
    # The first page of the script is the one a run opens, and the nodes follow each other.
    edges = found.testcase["graphs"]["main"]["edges"]
    assert edges[0] == {"kind": "exec", "from": ["n1", "then"], "to": [made[0]["id"], "in"]}
    assert len(edges) == len(made)
    assert values(made[1]) == {
        "locator": {"strategy": "role", "role": "link", "name": "More information"}
    }
    # What the machine gave the script, the run gives the test case; a password is a secret.
    assert values(made[3])["value"] == {"param": "portal_password"}
    assert found.testcase["parameters"] == [{"name": "portal_password", "type": "secret"}]
    assert values(made[4])["locator"]["name"] == {"pattern": "sign in", "flags": "i"}
    assert made[4]["timeout_ms"] == 5000
    assert values(made[6]) == {
        "locator": {"strategy": "css", "value": "#total"},
        "expected": "0",
        "match": "equals",
        "negate": True,
    }
    assert values(made[7]) == {"expected": "Portal", "match": "pattern"}
    # The pop-up is the second page; after it closed the first one is the current page again.
    assert values(made[9]) == {"page_index": 1}
    assert values(made[10])["locator"] == {"strategy": "text", "name": "Close", "nth": 0}
    assert values(made[12])["locator"] == {
        "strategy": "css",
        "value": "#rows",
        "locator": {"strategy": "role", "role": "row", "has_text": "Total", "nth": 1},
    }
    assert values(made[13]) == {"action": "dismiss"}
    assert values(made[15]) == {"duration": 500}
    browser = found.testcase["settings"]["browser"]
    assert (browser["engine"], browser["viewport"], browser["locale"]) == (
        "firefox",
        {"width": 800, "height": 600},
        "it-IT",
    )
    assert found.code == {}
    assert found.notes == ()


def test_a_pytest_file_becomes_one_group_for_each_test() -> None:
    found = converted(
        """
        from playwright.sync_api import Page, expect

        def test_title(page: Page) -> None:
            page.goto("https://example.com/")
            expect(page).to_have_title("Example")

        def test_link(page: Page) -> None:
            page.goto("https://example.com/")
            expect(page.get_by_role("link")).to_have_count(1)
        """
    )
    # Each test of the plug-in of the library has a browser context of its own.
    assert types(found) == [
        "web.goto",
        "web.assert_page",
        "web.close_browser",
        "web.goto",
        "web.assert_count",
    ]
    groups = found.testcase["graphs"]["main"]["groups"]
    assert [(group["name"], len(group["nodes"])) for group in groups] == [
        ("test_title", 2),
        ("test_link", 2),
    ]


def test_an_asynchronous_script_is_read_as_a_synchronous_one() -> None:
    found = converted(
        """
        import asyncio
        from playwright.async_api import async_playwright

        async def main():
            async with async_playwright() as p:
                browser = await p.webkit.launch()
                page = await browser.new_page()
                await page.goto("https://example.com/")
                rows = await page.locator("tr").all()
                await browser.close()

        asyncio.run(main())
        """
    )
    assert types(found) == ["web.goto", "code.python"]
    assert found.testcase["settings"]["browser"]["engine"] == "webkit"
    (code,) = found.code.values()
    assert "await" not in code
    assert "from playwright.sync_api import sync_playwright" in code
    assert [note.kind for note in found.notes] == ["info", "code"]


def test_values_branches_and_loops_become_nodes() -> None:
    found = converted(
        in_function(
            """
            LIMIT = 3
            names = page.locator("li").all_inner_texts()
            count = page.locator("li").count()
            if count > LIMIT and not page.get_by_text("Empty").is_visible():
                print(f"many: {count}")
            else:
                page.reload()
            for name in names:
                page.get_by_label("Name").fill(name)
                if name == "stop":
                    break
            turns = 0
            while turns < 2:
                page.keyboard.press("Tab")
                turns += 1
            page.go_back()
            """
        )
    )
    assert types(found) == [
        "data.set_variable",  # LIMIT
        "web.get_texts",
        "data.set_variable",
        "web.count",
        "data.set_variable",
        # What a condition reads from the page is read before its branch.
        "compare.gt",
        "web.get_state",
        "logic.not",
        "logic.and",
        "flow.if",
        "util.log",
        "web.reload",
        "flow.for_each",
        "data.set_variable",
        "web.fill",
        "compare.eq",
        "flow.if",
        "flow.break_loop",
        "data.set_variable",
        "flow.while",
        "compare.lt",
        "web.press",
        "math.add",
        "data.set_variable",
        "web.back",
    ]
    assert found.testcase["variables"] == [
        {"name": "LIMIT", "type": "integer"},
        {"name": "names", "type": "list<string>"},
        {"name": "count", "type": "integer"},
        {"name": "name", "type": "string"},
        {"name": "turns", "type": "integer"},
    ]
    by_type = {node["type"]: node for node in nodes(found)}
    assert values(by_type["util.log"]) == {"message": {"expr": "many: ${count}"}}
    edges = found.testcase["graphs"]["main"]["edges"]
    # Both sides of the branch go on with the loop, and the loop with what follows it.
    loop, back = by_type["flow.for_each"]["id"], by_type["web.back"]["id"]
    assert sorted(edge["from"][1] for edge in edges if edge["to"] == [loop, "in"]) == [
        "then",
        "then",
    ]
    assert [edge["from"] for edge in edges if edge["to"] == [back, "in"]] == [
        [by_type["flow.while"]["id"], "completed"]
    ]


def test_what_has_no_node_is_kept_as_code_with_what_it_reads_and_sets() -> None:
    found = converted(
        """
        import json
        from playwright.sync_api import sync_playwright

        SITE = "https://example.com"

        def words_of(text):
            return text.split()

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(SITE + "/orders")
            title = page.locator("h1").inner_text()
            table = page.locator("table")
            cells = [cell.inner_text() for cell in table.locator("td").all()]
            words = words_of(title)
            print(json.dumps(cells))
            page.get_by_role("button", name="Next").click()
            print(len(words))
        """
    )
    assert types(found) == [
        "web.goto",
        "web.get_text",
        "data.set_variable",
        "code.python",
        "data.set_variable",
        "web.click",
        "code.python",
    ]
    made = nodes(found)
    assert values(made[0]) == {"url": {"expr": "${SITE}/orders"}}
    code = made[3]
    # The code reads the variable it uses, and gives back only what the script reads later.
    assert code["config"] == {
        "inputs": [{"id": "title", "type": "string"}],
        "outputs": [{"id": "words", "type": "any"}],
    }
    assert code["inputs"] == {"title": {"var": "title"}}
    assert found.code[f"code/{code['id']}.py"] == textwrap.dedent(
        """\
        import json
        from playwright.sync_api import sync_playwright
        from typing import Any
        from alyvix import node, web


        def words_of(text):
            return text.split()


        @node
        def kept_code(ctx, title: str) -> {"words": Any}:
            print = lambda *values, sep=" ", **_: ctx.log(sep.join(map(str, values)))
            page = web.raw_page()
            table = page.locator('table')
            cells = [cell.inner_text() for cell in table.locator('td').all()]
            words = words_of(title)
            print(json.dumps(cells))
            return {"words": words}
        """
    )
    # The words are a value of a kind that only the code knows: what uses them is code too.
    last = made[6]
    assert last["config"] == {"inputs": [{"id": "words", "type": "any"}], "outputs": []}
    assert found.code[f"code/{last['id']}.py"].endswith(
        "@node\ndef kept_code(ctx, words):\n"
        '    print = lambda *values, sep=" ", **_: ctx.log(sep.join(map(str, values)))\n'
        "    print(len(words))\n"
    )
    assert [(note.kind, note.line, note.node) for note in found.notes] == [
        ("code", 16, code["id"]),
        ("code", 20, last["id"]),
    ]
    assert found.notes[0].message == "Lines 16 to 18 of the script have no node: kept as code."
    assert found.notes[1].message == "Line 20 of the script has no node: kept as code."


def test_nodes_that_would_not_pass_the_check_are_taken_back_and_kept_as_code() -> None:
    found = converted(
        in_function(
            """
            count = page.locator("li").count()
            page.get_by_label("Amount").fill(count)
            page.reload()
            """
        )
    )
    # A whole number cannot be the text of Fill: the statement stays as the script has it.
    assert types(found) == ["web.count", "data.set_variable", "code.python", "web.reload"]
    (code,) = found.code.values()
    assert "page.get_by_label('Amount').fill(count)" in code
    assert "def kept_code(ctx, count: int):" in code


def test_code_that_uses_something_the_test_case_does_not_have_asks_for_attention() -> None:
    found = converted(
        """
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context(storage_state="state.json")
            page = context.new_page()
            with page.expect_download() as download_info:
                page.get_by_text("Report").click()
            download = download_info.value
            download.save_as("report.txt")
            for row in page.locator("tr").all():
                if not row.is_visible():
                    return
        """
    )
    # The download node keeps the file: taking the object of the library is no step.
    assert types(found) == ["web.download", "code.python"]
    messages = [note.message for note in found.notes if note.kind == "attention"]
    assert messages == [
        "The option 'storage_state' of the browser context was not converted: set it in the "
        "settings of the test case, if the test needs it.",
        "The code kept from line 11 has a 'return': it ends this code, not the test. Look at "
        "it before the test case is used.",
        "The code kept from line 11 uses 'download', which the test case does not have at "
        "this point. Look at it before the test case is used.",
    ]


def test_the_fixture_of_the_browser_context_gives_the_settings_of_the_browser() -> None:
    found = converted(
        """
        import pytest
        from playwright.sync_api import Page

        @pytest.fixture(scope="session")
        def browser_context_args(browser_context_args, playwright):
            return {**browser_context_args, "locale": "en-GB", "storage_state": "state.json"}

        def test_home(page: Page) -> None:
            page.goto("https://example.com/")
        """
    )
    assert found.testcase["settings"]["browser"]["locale"] == "en-GB"
    assert [(note.kind, note.line) for note in found.notes] == [("attention", 7)]
    assert "'storage_state'" in found.notes[0].message


def test_what_the_module_does_around_the_steps_is_a_parameter_or_a_note() -> None:
    found = converted(
        """
        import logging
        import os
        from playwright.sync_api import sync_playwright

        logging.basicConfig(level=logging.INFO)
        SITE = os.getenv("SITE_URL", "https://example.com")

        def main():
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page()
                page.goto(SITE + "/orders")

        if __name__ == "__main__":
            main()
        print("done")
        """
    )
    # A value of the machine is a parameter, given to the variable before the steps.
    assert types(found) == ["data.set_variable", "web.goto"]
    assert found.testcase["parameters"] == [
        {"name": "site_url", "type": "string", "default": "https://example.com"}
    ]
    assert values(nodes(found)[1]) == {"url": {"expr": "${SITE}/orders"}}
    left_out = "of the script is outside the steps that drive the browser"
    assert [(note.kind, note.line) for note in found.notes] == [
        ("attention", 6),
        ("attention", 17),
    ]
    assert all(left_out in note.message for note in found.notes)


@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("print('hello')\n", "does not look like a script of the browser library"),
        ("def run(:\n", "Line 1 of the script is not valid Python"),
        (in_function("total = 1" + " + 1" * 5000 + "\n"), "nested too deeply"),
    ],
)
def test_a_file_that_is_not_a_script_of_the_library_is_refused(script: str, said: str) -> None:
    with pytest.raises(ConversionError, match=said):
        convert(script)


def test_the_mapping_table_names_only_nodes_and_inputs_that_exist() -> None:
    descriptors = spec.descriptors()
    tables = (
        mapping.LOCATOR_CALLS,
        mapping.PAGE_CALLS,
        mapping.KEYBOARD_CALLS,
        mapping.ELEMENT_ASSERTIONS,
        mapping.PAGE_ASSERTIONS,
    )
    for table in tables:
        for name, call in table.items():
            descriptor = descriptors[call.node]
            inputs = {pin["id"] for pin in descriptor["data_inputs"]}
            outputs = {pin["id"]: pin["type"] for pin in descriptor["data_outputs"]}
            assert {*call.inputs.values(), *call.fixed} <= inputs, name
            assert set(call.inputs) >= set(call.positional), name
            if call.output is not None:
                assert outputs[call.output] == call.result, name
    assert mapping.camel("get_by_role") == "getByRole"
    assert mapping.camel("and_") == "and"


def script_for(site: str) -> str:
    return textwrap.dedent(
        f"""
        from playwright.sync_api import sync_playwright, expect

        SITE = "{site}"

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page()
            page.goto(SITE + "/orders")
            page.get_by_placeholder("Order").fill("42")
            page.get_by_placeholder("Order").press("Enter")
            page.wait_for_url("**/orders/42")
            expect(page.get_by_role("heading")).to_have_text("Order 42")
            expect(page.get_by_role("listitem")).to_have_count(2)
            total = page.get_by_test_id("total").inner_text()
            words = page.locator("#words").inner_text().split()
            if len(words) == 3:
                print(f"total {{total}}")
            for item in page.get_by_role("listitem").all_inner_texts():
                print(item)
            browser.close()
        """
    )


def test_a_converted_script_runs_in_a_browser(site: str) -> None:
    found = converted(script_for(site))
    assert types(found).count("code.python") == 1
    case = testcase.new(found.testcase)
    for path, text in found.code.items():
        case.archive.insert(path, text.encode())
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert done.logs() == ["total 12.50", "pen", "ink"]


def test_the_command_writes_a_test_case_file_and_says_what_it_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_path / "orders.py"
    script.write_text(script_for("http://127.0.0.1:1"), encoding="utf-8")
    assert main(["convert", str(script)]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said == [
        "Wrote orders.alyvix: 13 nodes, 1 of them hold code of the script.",
        "  line 16 (kept as code): Lines 16 to 18 of the script have no node: kept as code.",
    ]
    case = testcase.load(tmp_path / "orders.alyvix")
    assert flow.check(case.logic, case.code) == []
    # A file that is there is not written over without being asked.
    assert main(["convert", str(script)]) == 2
    assert "already there" in capsys.readouterr().err
    assert main(["convert", str(script), "--force"]) == 0
    assert main(["convert", str(tmp_path / "missing.py")]) == 2
    (tmp_path / "notes.py").write_text("print('hello')\n", encoding="utf-8")
    assert main(["convert", str(tmp_path / "notes.py")]) == 2
    assert not (tmp_path / "notes.alyvix").exists()


def test_the_command_writes_the_notes_as_a_report_for_a_program(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_path / "orders.py"
    script.write_text(script_for("http://127.0.0.1:1"), encoding="utf-8")
    report = tmp_path / "orders.json"
    assert main(["convert", str(script), "--report", str(report)]) == 0
    written = json.loads(report.read_text(encoding="utf-8"))
    code = written["notes"][0]["node"]
    assert written == {
        "script": "orders.py",
        "counts": {"code": 1, "attention": 0, "info": 0},
        "notes": [
            {
                "kind": "code",
                "line": 16,
                "message": "Lines 16 to 18 of the script have no node: kept as code.",
                "node": code,
            }
        ],
    }
    # The printed notes stay as they are.
    assert "line 16 (kept as code)" in capsys.readouterr().out
    # A report that is there is not written over without being asked, and nothing is written.
    (tmp_path / "orders.alyvix").unlink()
    assert main(["convert", str(script), "--report", str(report)]) == 2
    assert "orders.json is already there" in capsys.readouterr().err
    assert not (tmp_path / "orders.alyvix").exists()
    assert main(["convert", str(script), "--report", str(report), "--force"]) == 0


def test_blocks_nested_many_times_are_converted_once_each() -> None:
    # Converting each statement twice would take 2 to the power of the depth conversions.
    depth = 18
    lines = [
        "from playwright.sync_api import sync_playwright",
        "with sync_playwright() as p:",
        "    browser = p.chromium.launch()",
        "    page = browser.new_page()",
    ]
    for level in range(depth):
        pad = "    " * (level + 1)
        lines += [f"{pad}kept = [n for n in range({level})]", f"{pad}if page.title() == 't':"]
    lines.append("    " * (depth + 1) + "page.reload()")
    found = convert("\n".join(lines) + "\n")
    assert flow.check(found.testcase, dict(found.code)) == []
    assert "web.reload" in json.dumps(found.testcase)
