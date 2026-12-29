# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The converter of TypeScript and JavaScript scripts of the browser library: the same nodes
as for the Python script that does the same, the tests and the steps of a test runner, a
journey, what stays code, and a converted script that runs in a browser."""

import textwrap
from pathlib import Path
from typing import Any

import pytest
from code_cases import run_code

from alyvix import flow, testcase
from alyvix._native import parse_script
from alyvix.cli import main
from alyvix.convert import mapping
from alyvix.convert import python as python_converter
from alyvix.convert.python import Conversion, ConversionError
from alyvix.convert.typescript import convert, snake

PAGES: dict[str, str | bytes] = {
    "/orders": """<title>Orders</title>
        <input placeholder="Order"
            onkeydown="if (event.key === 'Enter') location.href = '/orders/' + this.value">""",
    "/orders/42": """<title>Order 42</title><h1>Order 42</h1>
        <p id="words">three small words</p>
        <ul><li>pen</li><li>ink</li></ul>
        <span data-testid="total">12.50</span>""",
}

# As the code generator of the library writes a script, in the two languages.
GENERATED = """
import { firefox, expect } from 'playwright';

(async () => {
  const browser = await firefox.launch({ headless: false });
  const context = await browser.newContext({
    viewport: { width: 800, height: 600 },
    locale: 'it-IT'
  });
  const page = await context.newPage();
  await page.goto('https://example.com/');
  await page.getByRole('link', { name: 'More information' }).click();
  await page.getByLabel('User').fill('bob');
  await page.getByLabel('Password').fill(process.env.PORTAL_PASSWORD!);
  await page.getByRole('button', { name: /sign in/i }).click({ timeout: 5000 });
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible();
  await expect(page.locator('#total')).not.toHaveText('0');
  await expect(page).toHaveTitle(/Portal/);
  const page1Promise = page.waitForEvent('popup');
  await page.getByRole('link', { name: 'Help' }).click();
  const page1 = await page1Promise;
  await page1.getByText('Close').first().click();
  await page1.close();
  await page.locator('#rows').getByRole('row').filter({ hasText: 'Total' }).nth(1).hover();
  page.once('dialog', dialog => {
    console.log(`Dialog message: ${dialog.message()}`);
    dialog.dismiss().catch(() => {});
  });
  await page.getByRole('button', { name: 'Delete' }).click();
  await page.waitForTimeout(500);

  // ---------------------
  await context.close();
  await browser.close();
})();
"""
GENERATED_PYTHON = """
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


def converted(script: str, *, tsx: bool = False) -> Conversion:
    found = convert(textwrap.dedent(script), tsx=tsx)
    # A converted script is a test case that can run.
    assert flow.check(found.testcase, dict(found.code)) == []
    return found


def nodes(found: Conversion, graph: str = "main") -> list[dict[str, Any]]:
    made: list[dict[str, Any]] = found.testcase["graphs"][graph]["nodes"]
    return made[1:]


def types(found: Conversion, graph: str = "main") -> list[str]:
    return [node["type"] for node in nodes(found, graph)]


def values(node: dict[str, Any]) -> dict[str, Any]:
    """The values written in a node, by input."""
    return {pin: source.get("value", source) for pin, source in node.get("inputs", {}).items()}


def in_test(body: str) -> str:
    """A file of the test runner whose only test does `body` with a page."""
    head = "import { test, expect } from '@playwright/test';\n"
    lines = textwrap.indent(textwrap.dedent(body), "  ")
    return f"{head}test('one', async ({{ page, context }}) => {{\n{lines}\n}});\n"


def test_the_native_module_gives_the_syntax_tree_of_a_script() -> None:
    kind, name, named, start, end, line, children = parse_script("const a: number = 1;\n", False)
    assert (kind, name, named, start, end, line) == ("program", None, True, 0, 21, 1)
    assert [child[0] for child in children] == ["lexical_declaration"]
    # The tags of JSX are read only when asked for.
    tags = parse_script("const a = <b>c</b>;", True)
    assert "jsx_element" in str(tags)
    with pytest.raises(ValueError, match="nested too deeply"):
        parse_script("(" * 500 + "1" + ")" * 500, False)


def test_a_script_of_the_code_generator_gives_the_test_case_of_its_python_twin() -> None:
    found = converted(GENERATED)
    twin = python_converter.convert(GENERATED_PYTHON)
    assert found.testcase == twin.testcase
    assert types(found)[:3] == ["web.goto", "web.click", "web.fill"]
    assert found.testcase["parameters"] == [{"name": "portal_password", "type": "secret"}]
    assert found.testcase["settings"]["browser"]["engine"] == "firefox"
    assert found.code == {}
    assert found.notes == ()


def test_a_script_with_require_is_read_as_one_with_import() -> None:
    found = converted(
        """
        const { chromium } = require('playwright');

        (async () => {
          const browser = await chromium.launch();
          const page = await browser.newPage();
          await page.goto('https://example.com/');
          await page.locator('#go').click({ button: 'right' });
          await browser.close();
        })();
        """
    )
    assert types(found) == ["web.goto", "web.click"]
    assert values(nodes(found)[1])["button"] == "right"


def test_a_script_that_waits_at_its_top_level_with_the_test_runner_of_the_library() -> None:
    found = converted(
        """
        import { chromium, expect } from 'playwright/test';

        const browser = await chromium.launch();
        const page = await browser.newPage();
        await page.goto('https://example.com/');
        await expect(page).toHaveURL(/example/);
        await browser.close();
        """
    )
    assert types(found) == ["web.goto", "web.assert_page"]


def test_the_options_of_a_device_are_named_and_the_others_are_settings() -> None:
    found = converted(
        """
        const { chromium, devices } = require('playwright');

        (async () => {
          const browser = await chromium.launch();
          const context = await browser.newContext({ ...devices['iPhone 11'], locale: 'de-DE' });
          const page = await context.newPage();
          await page.goto('https://example.com/');
          await browser.close();
        })();
        """
    )
    assert types(found) == ["web.goto"]
    assert found.testcase["settings"]["browser"]["locale"] == "de-DE"
    assert [(note.kind, note.line) for note in found.notes] == [("attention", 6)]
    assert "'devices['iPhone 11']'" in found.notes[0].message


def test_a_line_of_the_module_without_a_python_form_is_named_to_the_user() -> None:
    found = converted(
        """
        import { test } from '@playwright/test';
        import { readFileSync } from 'fs';

        const users = JSON.parse(readFileSync('users.json', 'utf-8'));

        test('one', async ({ page }) => {
          await page.goto('https://example.com/');
        });
        """
    )
    assert types(found) == ["web.goto"]
    assert [(note.kind, note.line) for note in found.notes] == [("attention", 5)]
    assert "the code that uses users does not have it" in found.notes[0].message


def test_a_file_of_the_test_runner_becomes_tests_steps_and_settings() -> None:
    found = converted(
        """
        import { test, expect } from '@playwright/test';

        test.use({ viewport: { width: 1024, height: 700 }, locale: 'de-DE' });

        test.describe('shop', () => {
          test.beforeEach(async ({ page }) => {
            await page.goto('https://example.com/');
          });

          test('buys a thing', async ({ page }) => {
            await test.step('search', async () => {
              await page.getByPlaceholder('Search').fill('thing');
              await page.getByPlaceholder('Search').press('Enter');
            });
            await test.step('buy', async () => {
              await page.getByRole('button', { name: 'Buy' }).click();
              await expect(page.getByText('Thank you')).toBeVisible();
            });
          });

          test('looks at the cart', async ({ page }) => {
            await page.getByRole('link', { name: 'Cart' }).click();
          });

          test.skip('pays', async ({ page }) => {
            await page.getByRole('button', { name: 'Pay' }).click();
          });
        });
        """
    )
    # Each test of the test runner has a new browser, and what runs before each comes first.
    assert types(found) == [
        "web.goto",
        "web.fill",
        "web.press",
        "web.click",
        "web.assert_visible",
        "web.close_browser",
        "web.goto",
        "web.click",
    ]
    made = [node["id"] for node in nodes(found)]
    # A test is a group with its name; a step is a group that is measured, inside that one.
    step = {"parent": "g3", "measure": {"enabled": True}}
    assert found.testcase["graphs"]["main"]["groups"] == [
        {"id": "g1", "name": "search", "nodes": made[1:3], **step},
        {"id": "g2", "name": "buy", "nodes": made[3:5], **step},
        {"id": "g3", "name": "shop > buys a thing", "nodes": made[:1]},
        {"id": "g4", "name": "shop > looks at the cart", "nodes": made[6:]},
    ]
    browser = found.testcase["settings"]["browser"]
    assert (browser["viewport"], browser["locale"]) == ({"width": 1024, "height": 700}, "de-DE")
    assert [(note.kind, note.line) for note in found.notes] == [("info", 26)]
    assert "skips the test 'pays'" in found.notes[0].message


def test_a_step_in_a_step_is_a_group_in_its_group() -> None:
    found = converted(
        in_test(
            """
            await test.step('buy', async () => {
              await page.reload();
              await test.step('pay', async () => {
                await page.goBack();
              });
            });
            """
        )
    )
    assert types(found) == ["web.reload", "web.back"]
    groups = found.testcase["graphs"]["main"]["groups"]
    assert [(group["name"], group.get("parent"), len(group["nodes"])) for group in groups] == [
        ("pay", "g2", 1),
        ("buy", "g3", 1),
        ("one", None, 0),
    ]


def test_a_journey_becomes_measured_steps_parameters_and_the_exit_graph() -> None:
    found = converted(
        """
        import { journey, step, monitor, expect, before, after } from '@elastic/synthetics';

        journey('My Example Journey', ({ page, params }) => {
          monitor.use({ id: 'example', schedule: 10 });
          before(async () => {
            console.log('starting');
          });
          step('launch application', async () => {
            await page.goto(params.url);
          });
          step('assert title', async () => {
            await expect(page.locator('h1')).toHaveText('todos');
          });
          after(async () => {
            console.log('done');
          });
        });
        """
    )
    assert types(found) == ["util.log", "web.goto", "web.assert_text"]
    made = nodes(found)
    # What the monitor gave the journey, the run gives the test case.
    assert found.testcase["parameters"] == [{"name": "url", "type": "string"}]
    assert values(made[1]) == {"url": {"param": "url"}}
    assert found.testcase["graphs"]["main"]["groups"] == [
        {
            "id": "g1",
            "parent": "g3",
            "name": "launch application",
            "nodes": [made[1]["id"]],
            "measure": {"enabled": True},
        },
        {
            "id": "g2",
            "parent": "g3",
            "name": "assert title",
            "nodes": [made[2]["id"]],
            "measure": {"enabled": True},
        },
        {"id": "g3", "name": "My Example Journey", "nodes": [made[0]["id"]]},
    ]
    # What runs after the journey runs whatever happened.
    assert types(found, "exit") == ["util.log"]
    assert values(nodes(found, "exit")[0]) == {"message": "done"}
    assert [(note.kind, note.line) for note in found.notes] == [("info", 5)]
    assert "settings of the monitor" in found.notes[0].message


def test_values_branches_and_loops_become_nodes() -> None:
    found = converted(
        in_test(
            """
            const total: number = await page.locator('.row').count();
            let seen = 0;
            for (let i = 0; i < total; i++) {
              seen += 1;
            }
            if (total >= 2 && !(seen === 0)) {
              await page.reload();
            } else {
              await page.goBack();
            }
            for (const name of await page.locator('li').allTextContents()) {
              console.log(`row ${name}`);
            }
            """
        )
    )
    assert found.code == {}
    assert {"flow.for_range", "flow.for_each", "flow.if", "web.reload", "web.back"} <= set(
        types(found)
    )
    assert found.testcase["variables"][:2] == [
        {"name": "total", "type": "integer"},
        {"name": "seen", "type": "integer"},
    ]


def test_lines_without_a_node_are_written_again_in_python_and_run_as_code() -> None:
    found = converted(
        in_test(
            """
            const user = { name: 'bob' };
            const rows = await page.locator('li').allTextContents();
            await page.locator('li').nth(rows.length - 1).dblclick({ position: { x: 1, y: 2 } });
            const size = await page.evaluate(() => document.body.children.length);
            expect(size).toBeGreaterThan(1);
            expect(rows).not.toContain(user.name);
            try {
              await context.addCookies([{ name: 'a', value: 'b', url: 'https://example.com' }]);
            } catch (error) {
              console.log('no cookie', error);
            } finally {
              await page.reload();
            }
            """
        )
    )
    assert types(found)[:3] == ["data.set_variable", "web.get_texts", "data.set_variable"]
    # The page runs a function of the script as it was written.
    evaluate = next(node for node in nodes(found) if node["type"] == "web.evaluate")
    assert values(evaluate) == {"expression": "() => document.body.children.length"}
    kept = "\n".join(found.code.values())
    assert "page = web.raw_page()" in kept
    assert "page.locator('li').nth(len(rows) - 1).dblclick(position={'x': 1, 'y': 2})" in kept
    assert "assert size > 1" in kept
    assert "assert not user['name'] in rows" in kept
    assert "except Exception as error:" in kept
    assert "finally:" in kept
    assert "raise NotImplementedError" not in kept
    assert {note.kind for note in found.notes} == {"code"}
    assert all("written again in Python" in note.message for note in found.notes)


def test_lines_without_a_python_form_are_a_comment_in_a_node_that_fails() -> None:
    found = converted(
        """
        import { test } from '@playwright/test';
        import fs from 'fs';

        test('one', async ({ page }) => {
          const names = await page.locator('li').allTextContents();
          const short = names.filter(name => name.length < 4).map(name => name.trim());
          await page.locator('li').nth(short.length).hover();
          fs.writeFileSync('names.txt', names.join());
          await page.evaluate((count: number) => count + 1, 2);
          await Promise.all([page.waitForLoadState(), page.reload()]);
        });
        """
    )
    code = [node for node in nodes(found) if node["type"] == "code.python"]
    # Line 8 could be written in Python: it runs. The lines around it could not.
    files = [found.code[f"code/{node['id']}.py"] for node in code]
    assert len(files) == 3
    assert "raise NotImplementedError" in files[0]
    assert (
        "# Line 7 of the script, as it was:\n#\n"
        "#     const short = names.filter(name => name.length < 4).map(name => name.trim());"
    ) in files[0]
    assert code[0]["config"] == {
        "inputs": [{"id": "names", "type": "list<string>"}],
        "outputs": [{"id": "short", "type": "any"}],
    }
    assert "page.locator('li').nth(len(short)).hover()" in files[1]
    assert "raise NotImplementedError" not in files[1]
    assert "# Lines 9 to 11 of the script, as they were:" in files[2]
    assert "raise NotImplementedError" in files[2]
    notes = [(note.kind, note.line, note.node) for note in found.notes]
    assert notes == [
        ("attention", 7, code[0]["id"]),
        ("code", 8, code[1]["id"]),
        ("attention", 9, code[2]["id"]),
    ]
    assert found.notes[0].message.endswith("The code must give the variable short.")


@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("console.log('hello');\n", "does not look like a script of the browser library"),
        ("import { test } from '@playwright/test';\ntest('a', async ({ page }) => {\n", "Line"),
        (
            "import { test } from '@playwright/test';\nconst a = " + "(" * 500 + "1" + ")" * 500,
            "nested too deeply",
        ),
    ],
)
def test_a_file_that_is_not_a_script_of_the_library_is_refused(script: str, said: str) -> None:
    with pytest.raises(ConversionError, match=said):
        convert(script)


def test_a_file_with_tags_is_read_when_its_ending_says_so() -> None:
    script = in_test("const label = <b>Buy</b>;\nawait page.getByText('Buy').click();")
    found = converted(script, tsx=True)
    assert types(found) == ["code.python", "web.click"]


def test_the_names_of_the_two_interfaces_go_one_into_the_other() -> None:
    tables = (
        mapping.LOCATOR_CALLS,
        mapping.PAGE_CALLS,
        mapping.KEYBOARD_CALLS,
        mapping.ELEMENT_ASSERTIONS,
        mapping.PAGE_ASSERTIONS,
    )
    for table in tables:
        for name in table:
            assert snake(mapping.camel(name)) == name.removesuffix("_"), name
    assert snake("toHaveURL") == "to_have_url"
    assert snake("getByTestId") == "get_by_test_id"
    assert snake("setExtraHTTPHeaders") == "set_extra_http_headers"


def script_for(site: str) -> str:
    return textwrap.dedent(
        f"""
        import {{ chromium, expect }} from 'playwright';

        const SITE = '{site}';

        (async () => {{
          const browser = await chromium.launch();
          const page = await browser.newPage();
          await page.goto(SITE + '/orders');
          await page.getByPlaceholder('Order').fill('42');
          await page.getByPlaceholder('Order').press('Enter');
          await page.waitForURL('**/orders/42');
          await expect(page.getByRole('heading')).toHaveText('Order 42');
          await expect(page.getByRole('listitem')).toHaveCount(2);
          const total = await page.getByTestId('total').innerText();
          const words = await page.evaluate(
            () => document.querySelector('#words').textContent.split(' ').length
          );
          expect(words).toBe(3);
          console.log(`total ${{total}}`);
          for (const item of await page.getByRole('listitem').allInnerTexts()) {{
            console.log(item);
          }}
          try {{
            await page.getByText('nothing like this').click({{ timeout: 300 }});
          }} catch (error) {{
            console.log('no such text');
          }}
          await browser.close();
        }})();
        """
    )


def test_a_converted_script_runs_in_a_browser(site: str) -> None:
    found = converted(script_for(site))
    assert "raise NotImplementedError" not in "\n".join(found.code.values())
    case = testcase.new(found.testcase)
    for path, text in found.code.items():
        case.archive.insert(path, text.encode())
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert done.logs() == ["total 12.50", "pen", "ink", "no such text"]


def test_the_command_reads_the_language_from_the_ending_of_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_path / "orders.ts"
    script.write_text(script_for("http://127.0.0.1:1"), encoding="utf-8")
    assert main(["convert", str(script)]) == 0
    said = capsys.readouterr().out.splitlines()
    assert said[0].startswith("Wrote orders.alyvix: ")
    assert all("(kept as code)" in line for line in said[1:])
    case = testcase.load(tmp_path / "orders.alyvix")
    assert flow.check(case.logic, case.code) == []
    (tmp_path / "notes.mjs").write_text("console.log('hello');\n", encoding="utf-8")
    assert main(["convert", str(tmp_path / "notes.mjs")]) == 2
    assert "does not look like a script" in capsys.readouterr().err
    assert not (tmp_path / "notes.alyvix").exists()


def test_an_option_whose_key_is_no_name_is_never_written_into_the_code() -> None:
    planted = "timeout=1); import os; os.system('x'); print(y"
    found = converted(
        in_test(
            f"""
            await page.locator('li').click({{ '{planted.replace("'", "\\'")}': 1 }});
            """
        )
    )
    assert "os.system" not in "".join(
        line for text in found.code.values() for line in text.splitlines() if "#" not in line
    )
