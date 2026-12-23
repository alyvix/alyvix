# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""A test file for pytest as the script of a node: pytest runs it with the plug-in of the
browser library, and each test is a span with the spans of its actions inside."""

import importlib.util
from pathlib import Path

import pytest
from code_cases import CodeRun, code_case, run_code
from flows import node

from alyvix import report, testcase
from alyvix.cli import main

PAGES: dict[str, str | bytes] = {
    "/form": """<title>Form</title>
        <label>User <input id="user"></label>
        <button onclick="out.textContent = 'hello ' + user.value">Go</button>
        <p id="out"></p>""",
}

# As the code generator of the library writes a test for pytest.
GENERATED = """
import re
from playwright.sync_api import Page, expect


def test_example(page: Page) -> None:
    page.goto("{site}/form")
    page.get_by_label("User").fill("anna")
    page.get_by_role("button", name="Go").click()
    expect(page.locator("#out")).to_have_text("hello anna")
"""

SEVERAL = """
import pytest
from playwright.sync_api import Page, expect


@pytest.fixture
def form(page: Page) -> Page:
    page.goto("{site}/form")
    return page


@pytest.mark.parametrize("name", ["anna", "bob"])
def test_greets(form: Page, name: str) -> None:
    form.get_by_label("User").fill(name)
    form.get_by_role("button", name="Go").click()
    expect(form.locator("#out")).to_have_text("hello " + name)


def test_fails(form: Page) -> None:
    expect(form.locator("#out")).to_have_text("never", timeout=300)


@pytest.mark.skip(reason="not ready")
def test_skipped(form: Page) -> None:
    form.get_by_label("User").fill("nobody")


def test_after_the_failure(form: Page) -> None:
    assert form.title() == "Form"
"""

CONFTEST = """
import pytest


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "viewport": {"width": 500, "height": 400}}
"""

SIZED = """
import sizes


def test_the_page_has_the_size_of_the_fixture(page) -> None:
    assert page.viewport_size == sizes.EXPECTED
"""


MARKED = """
import pytest


@pytest.mark.slow
def test_slow(page) -> None:
    page.goto("{site}/form")


def test_quick(page) -> None:
    page.goto("{site}/form")
"""

# The marker is declared, the slow tests are left out, and options that the run owns are
# asked for in vain.
SETTINGS = """[pytest]
markers =
    slow: tests that take long
addopts = -m "not slow" --strict-markers --browser webkit --video on --capture=no
"""


def file_run(source: str, site: str, **files: str) -> CodeRun:
    code = {"code/n1.py": source.format(site=site), **files}
    return run_code(code_case([node("n1", "code.script")], code))


def test_a_generated_test_file_gives_one_span_per_test_and_per_action(site: str) -> None:
    done = file_run(GENERATED, site)
    assert done.outcome.exit == "ok", done.outcome.error_message
    test = "test_example[chromium]"
    assert done.details() == [
        (test, "ok", "Script 1"),
        (f"goto {site.partition('://')[2]}/form", "ok", test),
        ('fill "User"', "ok", test),
        ('click "Go"', "ok", test),
        ('assert text "#out"', "ok", test),
    ]


def test_each_test_has_its_status_and_a_failed_one_does_not_stop_the_next(
    site: str, tmp_path: Path
) -> None:
    code = {"code/n1.py": SEVERAL.format(site=site)}
    done = run_code(code_case([node("n1", "code.script")], code), report_dir=tmp_path)
    assert done.outcome.error_code == "tests_failed"
    assert done.outcome.error_message == "1 of 5 tests failed: test_fails[chromium]."
    statuses = {name: status for name, status, parent in done.details() if parent == "Script 1"}
    assert statuses == {
        "test_greets[chromium-anna]": "ok",
        "test_greets[chromium-bob]": "ok",
        "test_fails[chromium]": "failed",
        "test_skipped[chromium]": "not_executed",
        "test_after_the_failure[chromium]": "ok",
    }
    failed = done.span("test_fails[chromium]")
    assert failed["error_code"] == "test_failed"
    assert "never" in failed["error_message"]
    # What the fixture of the file does is inside the test that asked for it.
    inside = [name for name, _, parent in done.details() if parent == "test_greets[chromium-bob]"]
    assert inside[0].startswith("goto ")
    assert inside[1:] == ['fill "User"', 'click "Go"', 'assert text "#out"']
    assert "The test test_skipped[chromium] was skipped: not ready" in done.logs()
    # The picture of the page of the failed test, taken before pytest closed the page.
    assert "on_failure" in done.span("Script 1")["screenshots"]
    # pytest gives each test a page of its own: the run failed, so it keeps their videos.
    assert done.outcome.report_path is not None
    found = report.read(done.outcome.report_path)
    videos = [video["file"] for video in found.run["videos"]]
    assert videos == ["video.webm", "video-2.webm", "video-3.webm", "video-4.webm"]
    starts = [video["start_us"] for video in found.run["videos"]]
    assert starts == sorted(starts)


def test_the_conftest_of_the_test_case_changes_the_fixtures_of_the_library(site: str) -> None:
    done = file_run(
        SIZED,
        site,
        **{
            "code/lib/conftest.py": CONFTEST,
            "code/lib/sizes.py": "EXPECTED = {'width': 500, 'height': 400}\n",
        },
    )
    assert done.outcome.exit == "ok", done.outcome.error_message


def test_the_settings_of_pytest_of_the_test_case_select_the_tests(site: str) -> None:
    done = file_run(MARKED, site, **{"code/pytest.ini": SETTINGS})
    assert done.outcome.exit == "ok", done.outcome.error_message
    # The engine of the run, once; the deselected test is not in the report.
    tests = [name for name, _, parent in done.details() if parent == "Script 1"]
    assert tests == ["test_quick[chromium]"]
    assert (
        "The test test_slow[chromium] did not run: it is deselected by -m or -k in "
        "code/pytest.ini, or by the conftest."
    ) in done.logs()


def test_settings_of_pytest_that_it_does_not_accept_fail_the_node(site: str) -> None:
    for settings, named in (
        ("[pytest]\naddopts = -n 2\n", "unrecognized arguments: -n"),
        ("[pytest]\naddopts = --import-mode=nothing\n", "argument --import-mode: invalid choice"),
        ("[pytest\nx\n", ": code/pytest.ini:1: "),
    ):
        done = file_run(GENERATED, site, **{"code/pytest.ini": settings})
        assert done.outcome.error_code == "tests_invalid"
        message = done.outcome.error_message or ""
        assert message.startswith("pytest does not accept the settings of code/pytest.ini: ")
        assert named in message
        assert message.endswith(". Take that option out of the file, or correct it.")
        # No folder of this machine.
        assert ":\\" not in message
        assert "alyvix-tests-" not in message
    done = file_run(GENERATED, site, **{"code/pytest.ini": "[pytest]\naddopts = -k other\n"})
    assert (done.outcome.error_code, done.outcome.error_message) == (
        "tests_missing",
        "Every test of the file is deselected: look at -m and -k in code/pytest.ini.",
    )


def test_a_file_that_pytest_cannot_read_says_why(site: str) -> None:
    done = file_run("import nothing_like_this\n\ndef test_one() -> None:\n    pass\n", site)
    assert done.outcome.error_code == "tests_invalid"
    assert "nothing_like_this" in (done.outcome.error_message or "")


def test_without_the_extra_the_node_names_it(site: str, monkeypatch: pytest.MonkeyPatch) -> None:
    find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *rest: None if name == "pytest_playwright" else find_spec(name, *rest),
    )
    done = file_run(GENERATED, site)
    assert done.outcome.error_code == "pytest_missing"
    assert "alyvix-alpha[pytest]" in (done.outcome.error_message or "")


def test_the_command_keeps_a_test_file_as_it_is_and_the_test_case_runs_it(
    site: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = tmp_path / "test_form.py"
    script.write_text(GENERATED.format(site=site), encoding="utf-8", newline="\n")
    assert main(["convert", str(script), "--as-script"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Wrote test_form.alyvix: one node that runs the script as it is."
    ]
    case = testcase.load(tmp_path / "test_form.alyvix")
    assert case.code == {"code/n2.py": GENERATED.format(site=site)}
    done = run_code(case)
    assert done.outcome.exit == "ok", done.outcome.error_message
    assert [name for name, _, _ in done.details()][:2] == [
        "test_example[chromium]",
        f"goto {site.partition('://')[2]}/form",
    ]
    # Only Python runs as it is.
    other = tmp_path / "form.spec.ts"
    other.write_text("import { test } from '@playwright/test';\n", encoding="utf-8")
    assert main(["convert", str(other), "--as-script"]) == 2
    assert "Only a Python script can run as it is" in capsys.readouterr().err


def test_a_test_that_skips_itself_keeps_its_span_with_the_reason(site: str) -> None:
    source = (
        "import pytest\n\n\n"
        "def test_later(page) -> None:\n"
        "    page.goto('{site}/form')\n"
        "    pytest.skip('no data today')\n"
    )
    done = file_run(source, site)
    assert done.outcome.exit == "ok", done.outcome.error_message
    span = done.span("test_later[chromium]")
    assert (span["status"], span["attributes"]["skipped"]) == ("ok", "no data today")
    assert "The test test_later[chromium] skipped itself: no data today" in done.logs()
