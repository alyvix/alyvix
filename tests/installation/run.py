# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The installation test: the wheel, installed alone in a new virtual environment, runs a test
case with one web node and one vision node through the `alyvix` command of that environment.

    python tests/installation/run.py [WHEEL_FOLDER] [--with-deps]

Without a folder, the wheel of this source tree is built first. The test

1. checks what the wheel holds: the package with its descriptors, schemas, language file and
   one native module, and nothing else (no examples of the specification, no tests);
2. installs the wheel in a new virtual environment, its dependencies from the package index;
3. asks the `alyvix` command of that environment for its version and installs the browser
   with it (`--with-deps` also installs the system packages of the browser, on Linux);
4. writes the test case of this folder with the package of the wheel (`make_case.py`) and runs
   it against `page.html`, served by this script on this machine.

Only the standard library is used here, so any Python 3.12 or newer can start it.
"""

import argparse
import re
import subprocess
import sys
import tempfile
import threading
import venv
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parent.parent
WHEEL_PATTERN = "alyvix_alpha-*.whl"
# The extension module, and any other compiled library that a wheel could bring.
LIBRARY_SUFFIXES = (".pyd", ".so", ".dll", ".dylib")
REQUIRED_ENTRIES = (
    "alyvix/__init__.py",
    "alyvix/web/timing.js",
    "alyvix/web/user_actions.js",
    "alyvix/web/inspector.js",
    "alyvix/spec/nodes/vision.json",
    "alyvix/spec/schemas/testcase.schema.json",
    "alyvix/ocr/tessdata/eng.traineddata",
    "alyvix/ocr/tessdata/deu.traineddata",
    "alyvix/ocr/tessdata/fra.traineddata",
    "alyvix/ocr/tessdata/ita.traineddata",
)
# What `alyvix run` prints for the test case: a line for each measure, the line its log
# node writes with the number that the vision node read, and the exit of the run.
EXPECTED_LINES = (
    r"ok +\d+ ms +Go to open",
    r"ok +\d+ ms +Vision object find",
    r"info +4521",
    r"installation: ok",
)


class Failed(Exception):
    """A step of the test did not give what it must."""


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        """The requests are not written to the output of the test."""


def check_contents(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    package, version = wheel.name.split("-")[:2]
    metadata = f"{package}-{version}.dist-info/"
    problems = [f"missing: {entry}" for entry in REQUIRED_ENTRIES if entry not in names]
    problems += [
        f"not part of the package: {name}"
        for name in names
        if not name.startswith(("alyvix/", metadata)) or name.startswith("alyvix/spec/fixtures/")
    ]
    libraries = [name for name in names if name.endswith(LIBRARY_SUFFIXES)]
    if len(libraries) != 1 or not re.fullmatch(r"alyvix/_native\.[\w.-]+", libraries[0]):
        problems.append(f"the native module must be the only library: {libraries}")
    if problems:
        raise Failed(f"{wheel.name}: " + "; ".join(problems))


def run_step(command: list[str], cwd: Path) -> str:
    """Run a command and give its standard output; a failure stops the test with it."""
    print("$ " + " ".join(command), flush=True)
    try:
        done = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, check=False, timeout=3600
        )
    except subprocess.TimeoutExpired as expired:
        raise Failed(f"no end after {expired.timeout} seconds") from expired
    if done.returncode != 0:
        raise Failed(
            f"exit code {done.returncode}\n--- output\n{done.stdout}\n--- errors\n{done.stderr}"
        )
    return done.stdout


def find_wheel(folder: Path) -> Path:
    wheels = sorted(folder.glob(WHEEL_PATTERN))
    if len(wheels) != 1:
        raise Failed(f"{folder} must hold one wheel of alyvix-alpha, it holds {len(wheels)}")
    return wheels[0]


def run_testcase(alyvix: Path, case: Path, work: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(HERE)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        output = run_step(
            [str(alyvix), "run", str(case), "-p", f"base_url={base_url}", "--output-dir", "."],
            work,
        )
    finally:
        server.shutdown()
        server.server_close()
    print(output, flush=True)
    printed = [line.strip() for line in output.splitlines()]
    missing = [
        line for line in EXPECTED_LINES if not any(re.fullmatch(line, seen) for seen in printed)
    ]
    if missing:
        raise Failed(f"the run did not print: {missing}")


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="The wheel, installed alone in a new virtual environment, runs a test case."
    )
    parser.add_argument("wheels", nargs="?", type=Path, help="Folder with the wheel to test.")
    parser.add_argument(
        "--with-deps",
        action="store_true",
        help="Also install the system packages that the browser needs (Linux).",
    )
    options = parser.parse_args(arguments)
    with tempfile.TemporaryDirectory(
        prefix="alyvix-installation-", ignore_cleanup_errors=True
    ) as temporary:
        work = Path(temporary)
        try:
            folder = options.wheels
            if folder is None:
                folder = work / "dist"
                build = [sys.executable, "-m", "pip", "wheel", str(REPOSITORY), "--no-deps"]
                run_step([*build, "-w", str(folder)], REPOSITORY)
            wheel = find_wheel(folder.resolve())
            check_contents(wheel)

            venv.create(work / "venv", with_pip=True)
            scripts = work / "venv" / ("Scripts" if sys.platform == "win32" else "bin")
            suffix = ".exe" if sys.platform == "win32" else ""
            python, alyvix = scripts / f"python{suffix}", scripts / f"alyvix{suffix}"
            run_step([str(python), "-m", "pip", "install", "--quiet", str(wheel)], work)

            expected = f"alyvix {wheel.name.split('-')[1]}"
            for command in ([str(alyvix)], [str(python), "-m", "alyvix"]):
                version = run_step([*command, "--version"], work).strip()
                if version != expected:
                    raise Failed(f"the version is {version!r}, not {expected!r}")
            deps = ["--with-deps"] if options.with_deps else []
            run_step([str(alyvix), "browsers", "install", *deps], work)

            case = work / "installation.alyvix"
            run_step([str(python), str(HERE / "make_case.py"), str(case)], work)
            run_testcase(alyvix, case, work)
        except Failed as failure:
            print(f"Installation test failed: {failure}", file=sys.stderr)
            return 1
    print("Installation test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
