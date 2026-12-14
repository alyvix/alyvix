# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The extra Python packages of the code nodes: the lines of `requirements.txt`, the command
that installs them, and a run that finds them or is refused.

The installer is the real one. It takes the packages from a folder of this test, not from
the package index, so the tests need no network.
"""

import hashlib
import json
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


def build(shelf: Path, version: str, answer: int, module: str = MODULE, needs: str = "") -> str:
    """A built package with one module, as the package index would give it; `needs` is a
    package that it depends on. The SHA-256 of its file."""
    about = f"{module}-{version}.dist-info"
    built = shelf / f"{module}-{version}-py3-none-any.whl"
    requires = f"Requires-Dist: {needs}\n" if needs else ""
    with ZipFile(built, "w") as wheel:
        wheel.writestr(f"{module}.py", f"ANSWER = {answer}\n")
        wheel.writestr(
            f"{about}/METADATA",
            f"Metadata-Version: 2.1\nName: {module}\nVersion: {version}\n{requires}",
        )
        wheel.writestr(
            f"{about}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        wheel.writestr(f"{about}/RECORD", "")
    return hashlib.sha256(built.read_bytes()).hexdigest()


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The folder that the installer takes the packages from, with two versions of one
    package. The data folder of Alyvix is one of this test."""
    made = tmp_path / "shelf"
    made.mkdir()
    build(made, "1.0", 42)
    build(made, "2.0", 43)
    monkeypatch.setenv("ALYVIX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ALYVIX_PACKAGES_DIR", raising=False)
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


def test_the_folder_of_a_set_is_its_own(shelf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = packages.folder(["a==1", "b==2"])
    assert one == packages.folder(["a==1", "b==2"])
    assert one != packages.folder(["a==1", "b==3"])
    assert one.parent == shelf.parent / "data" / "packages"
    # A runner names the folder of the packages; a relative folder is not used.
    monkeypatch.setenv("ALYVIX_PACKAGES_DIR", str(shelf.parent / "runner"))
    assert packages.folder(["a==1", "b==2"]) == shelf.parent / "runner" / one.name
    monkeypatch.setenv("ALYVIX_PACKAGES_DIR", "runner")
    assert packages.folder(["a==1", "b==2"]) == one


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
    assert packages.install(testcase.pinned(newer.requirements)[0]) is packages.Installed.YES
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


def test_with_hashes_only_a_file_with_its_hash_and_only_the_listed_packages_are_installed(
    shelf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # The new version depends on another package of the shelf.
    digest = build(shelf, "3.0", 44, needs="alyvix-test-dep")
    build(shelf, "1.0", 1, module="alyvix_test_dep")
    root = tmp_path / "runner-packages"
    monkeypatch.setenv("ALYVIX_PACKAGES_DIR", str(root))
    case = case_with(f"{MODULE}==3.0\n")
    path, hashes = tmp_path / "extra.alyvix", tmp_path / "hashes.json"
    testcase.save(case, path)

    def install(given: object) -> int:
        hashes.write_text(json.dumps(given))
        return main(["packages", "install", str(path), "--hashes", str(hashes)])

    named = f"{MODULE.replace('_', '-')}==3.0"
    # A file of another hash is refused, and nothing is left of the work.
    assert install({named: ["0" * 64, "1" * 64]}) == 3
    assert capfd.readouterr().err.endswith(
        "A package file has none of the SHA-256 values that were given: nothing was installed.\n"
    )
    assert list(root.iterdir()) == []

    # A file of the hashes without the package, or that is not of hashes, installs nothing.
    assert install({"other==1.0": [digest]}) == 2
    assert "no SHA-256 for: alyvix-test-extra==3.0" in capfd.readouterr().err
    for wrong in ([digest.upper()], digest, [], [digest] * 257):
        assert install({named: wrong}) == 2
    assert install([digest]) == 2
    assert list(root.iterdir()) == []

    # With one of its hashes the package is installed, without the package it depends on: the
    # first hash is the one of a file for another system.
    assert install({named: ["0" * 64, digest], "unused==1.0": ["1" * 64]}) == 0
    folder = packages.folder(testcase.pinned(case.requirements)[0])
    assert list(root.iterdir()) == [folder]
    assert (folder / f"{MODULE}.py").is_file()
    assert not (folder / "alyvix_test_dep.py").exists()
    assert run_code(case).logs() == ["44"]


def test_without_a_test_case_the_packages_of_the_hashes_are_installed_where_a_run_finds_them(
    shelf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    digest = build(shelf, "3.0", 44)
    dep = build(shelf, "1.0", 1, module="alyvix_test_dep")
    root = tmp_path / "runner-packages"
    monkeypatch.setenv("ALYVIX_PACKAGES_DIR", str(root))
    hashes = tmp_path / "hashes.json"

    def install(given: object) -> int:
        hashes.write_text(json.dumps(given))
        return main(["packages", "install", "--hashes", str(hashes)])

    # Without a test case file and without hashes there is nothing to install.
    assert main(["packages", "install"]) == 2
    assert "Give a test case file, the file of the hashes, or both." in capfd.readouterr().err
    assert install({}) == 0
    assert capfd.readouterr().out == "The file of the hashes names no packages.\n"
    # A name that is not one package with one exact version, and a name that is not written
    # as the package index writes it, install nothing.
    assert install({"alyvix-test-extra>=3": [digest]}) == 2
    assert "see line 1" in capfd.readouterr().err
    assert install({"Alyvix_Test_Extra==3.0": [digest]}) == 2
    assert "no SHA-256 for: alyvix-test-extra==3.0" in capfd.readouterr().err
    assert install({"alyvix-test-extra==3.0": ["0" * 64]}) == 3
    assert not root.exists() or list(root.iterdir()) == []

    # The names are the keys, in any order: the folder is the one of a test case that asks
    # for the same packages, and its run uses them.
    assert install({"alyvix-test-extra==3.0": [digest], "alyvix-test-dep==1.0": [dep]}) == 0
    case = case_with(f"{MODULE}==3.0\nalyvix_test_dep==1.0\n")
    folder = packages.folder(testcase.pinned(case.requirements)[0])
    assert list(root.iterdir()) == [folder]
    assert (folder / "alyvix_test_dep.py").is_file()
    assert run_code(case).logs() == ["44"]


def test_an_installer_that_does_not_end_in_time_leaves_no_folder(
    shelf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(packages, "_INSTALL_TIMEOUT_S", 0.01)
    path = tmp_path / "slow.alyvix"
    testcase.save(case_with(f"{MODULE}==1.0\n"), path)
    assert main(["packages", "install", str(path)]) == 4
    assert capfd.readouterr().err.endswith(
        "The installer did not end in time: nothing was installed.\n"
    )
    assert list((shelf.parent / "data" / "packages").iterdir()) == []


def test_a_pip_file_where_the_command_is_called_is_not_the_installer(
    shelf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build(shelf, "3.0", 44)
    case = case_with(f"{MODULE}==3.0\n")
    path = tmp_path / "extra.alyvix"
    testcase.save(case, path)
    (tmp_path / "pip.py").write_text("raise SystemExit(7)\n")
    monkeypatch.chdir(tmp_path)
    assert main(["packages", "install", str(path)]) == 0
    assert run_code(case).logs() == ["44"]


def test_a_set_installed_without_hashes_is_installed_again_when_hashes_are_given(
    shelf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    digest = build(shelf, "3.0", 44)
    root = tmp_path / "runner-packages"
    monkeypatch.setenv("ALYVIX_PACKAGES_DIR", str(root))
    case = case_with(f"{MODULE}==3.0\n")
    path, hashes = tmp_path / "extra.alyvix", tmp_path / "hashes.json"
    testcase.save(case, path)
    named = f"{MODULE.replace('_', '-')}==3.0"

    def install(given: object) -> int:
        hashes.write_text(json.dumps(given))
        return main(["packages", "install", str(path), "--hashes", str(hashes)])

    assert main(["packages", "install", str(path)]) == 0
    folder = packages.folder(testcase.pinned(case.requirements)[0])
    proof = folder / "alyvix-hashes.sha256"
    assert not proof.exists()
    # Nobody checked the files of the set that is there: wrong hashes are still refused, and
    # the set stays as it was.
    assert install({named: ["0" * 64]}) == 3
    assert list(root.iterdir()) == [folder]
    assert not proof.exists()
    assert install({named: [digest]}) == 0
    assert list(root.iterdir()) == [folder]
    assert proof.is_file()
    # The same hashes again have nothing to do; other hashes are checked again.
    capfd.readouterr()
    assert install({named: [digest]}) == 0
    assert "Successfully installed" not in capfd.readouterr().out
    assert install({named: ["1" * 64]}) == 3
    assert run_code(case).logs() == ["44"]
