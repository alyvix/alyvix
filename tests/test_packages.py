# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The extra Python packages of the code nodes: the lines of `requirements.txt`, the command
that installs them, and a run that finds them or is refused.

The installer is the real one. It takes the packages from a folder of this test, not from
the package index, so the tests need no network.
"""

import sys
from collections.abc import Iterator
from pathlib import Path
from zipfile import ZipFile

import pytest
from code_cases import code_case, python, run_code

from alyvix import flow, packages, testcase
from alyvix.cli import main
from alyvix.session import Run, RunOptions, RunRefused, new_run_id

MODULE = "alyvix_test_extra"
CODE = f"""
import {MODULE}

from alyvix import node

@node
def run(ctx):
    ctx.log(str({MODULE}.ANSWER))
"""


def build(shelf: Path, version: str, answer: int) -> None:
    """A built package with one module, as the package index would give it."""
    about = f"{MODULE}-{version}.dist-info"
    with ZipFile(shelf / f"{MODULE}-{version}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{MODULE}.py", f"ANSWER = {answer}\n")
        wheel.writestr(
            f"{about}/METADATA", f"Metadata-Version: 2.1\nName: {MODULE}\nVersion: {version}\n"
        )
        wheel.writestr(
            f"{about}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        wheel.writestr(f"{about}/RECORD", "")


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The folder that the installer takes the packages from, with two versions of one
    package. The data folder of Alyvix is one of this test."""
    made = tmp_path / "shelf"
    made.mkdir()
    build(made, "1.0", 42)
    build(made, "2.0", 43)
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(made))
    # The settings of the installer on this machine stay out of the test.
    monkeypatch.setenv("PIP_CONFIG_FILE", str(tmp_path / "no-settings.ini"))
    yield made
    sys.modules.pop(MODULE, None)


def case_with(requirements: str) -> testcase.Testcase:
    case = code_case([python("n1")], {"code/n1.py": CODE})
    case.archive.insert(testcase.REQUIREMENTS_ENTRY, requirements.encode())
    return case


def refusal(case: testcase.Testcase) -> str:
    with pytest.raises(RunRefused) as refused:
        Run(case, RunOptions(testcase_name="case"), new_run_id())
    return refused.value.code


def test_a_line_names_one_package_with_one_exact_version() -> None:
    text = "\n".join(
        [
            "# what the code of the test case needs",
            "Requests == 2.32.3   # the HTTP client",
            "",
            "zope.interface==7.0",
            "typing_extensions==4.12.2",
            "requests==2.32.3",  # line 6: named again
            "numpy>=2",  # line 7: a range
            "numpy==2.*",  # line 8: more than one version
            "--index-url https://example.org/simple",  # line 9: an option
            "-r other.txt",
            "https://example.org/thing-1.0-py3-none-any.whl",
            "./thing",
            "thing[extra]==1.0",
            "thing==1.0 ; python_version < '3.12'",
            "thing==1.0 --hash=sha256:00",
        ]
    )
    assert testcase.pinned(text) == (
        ["requests==2.32.3", "typing-extensions==4.12.2", "zope-interface==7.0"],
        list(range(6, 16)),
    )
    assert testcase.pinned("") == ([], [])


def test_a_line_that_cannot_be_used_is_a_problem_and_the_test_case_does_not_run() -> None:
    case = case_with(f"{MODULE}==1.0\n{MODULE}>=1.0\n")
    problems = flow.check(case.logic, case.code, case.templates, case.requirements)
    assert [(problem.code, problem.message[:6]) for problem in problems] == [
        ("requirements_invalid", "Line 2")
    ]
    assert refusal(case) == "testcase_invalid"


def test_the_folder_of_a_set_is_its_own(shelf: Path) -> None:
    one = packages.folder(["a==1", "b==2"])
    assert one == packages.folder(["a==1", "b==2"])
    assert one != packages.folder(["a==1", "b==3"])
    assert one.parent == shelf.parent / "data" / "packages"


def test_a_run_is_refused_until_the_packages_are_installed_then_its_code_uses_them(
    shelf: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    case = case_with(f"{MODULE}==1.0\n")
    assert refusal(case) == "packages_missing"
    path = tmp_path / "extra.alyvix"
    testcase.save(case, path)

    assert main(["packages", "install", str(path)]) == 0
    printed = capfd.readouterr().out
    assert printed.startswith(f"Packages: {MODULE.replace('_', '-')}==1.0\n")
    assert printed.endswith("The packages are installed.\n")
    # The folder has the name of the set, and nothing is left of the work on it.
    folder = packages.folder(testcase.pinned(case.requirements)[0])
    assert list((shelf.parent / "data" / "packages").iterdir()) == [folder]

    ran = run_code(case)
    assert ran.outcome.exit == "ok"
    assert ran.logs() == ["42"]
    # The folder is on the import path only while the code of a node runs.
    assert str(folder) not in sys.path

    # Another version is another set. Its module would be the old one, which is still
    # loaded: the run is refused, not given the wrong package.
    newer = case_with(f"{MODULE}==2.0\n")
    assert refusal(newer) == "packages_missing"
    assert packages.install(testcase.pinned(newer.requirements)[0])
    assert refusal(newer) == "packages_changed"
    # A process that has not loaded the old module takes the new set.
    del sys.modules[MODULE]
    assert run_code(newer).logs() == ["43"]


def test_packages_that_cannot_be_installed_leave_no_folder(
    shelf: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "unknown.alyvix"
    testcase.save(case_with("alyvix-test-not-on-the-shelf==1.0\n"), path)
    assert main(["packages", "install", str(path)]) == 1
    assert capfd.readouterr().err.endswith("The packages could not be installed.\n")
    assert list((shelf.parent / "data" / "packages").iterdir()) == []


def test_the_command_installs_nothing_for_a_list_it_cannot_use(
    shelf: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "wrong.alyvix"
    testcase.save(case_with(f"{MODULE}==1.0\n--find-links https://example.org\n"), path)
    assert main(["packages", "install", str(path)]) == 2
    assert "see line 2" in capfd.readouterr().err
    testcase.save(code_case([], {}), path)
    assert main(["packages", "install", str(path)]) == 0
    assert capfd.readouterr().out == "The test case asks for no packages.\n"
    assert not (shelf.parent / "data").exists()
