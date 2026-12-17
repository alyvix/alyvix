# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix browsers install`: the browser binaries. `alyvix browsers installed`: whether
they are there, with exit code 0 when they are and 1 when they are not; nothing is downloaded
or started. `alyvix browsers check`: whether the browser of the test cases starts here, and
with its sandbox. Exit code 0 when it starts with its sandbox, 3 when it starts only without
it, 1 when it does not start."""

import argparse
import sys
from typing import Any, Final

from alyvix.cli.options import add_verbose
from alyvix.web import BrowserSettings, WebFailure, WebSession, browsers

# The exit code of a browser that starts only without its sandbox.
_NO_SANDBOX: Final = 3


def register(commands: "argparse._SubParsersAction[Any]") -> None:
    parser = commands.add_parser("browsers", help="The browsers that the test cases use.")
    actions = parser.add_subparsers(dest="action", required=True)
    install = actions.add_parser("install", help="Download the browser binaries.")
    install.add_argument(
        "engines",
        nargs="*",
        metavar="BROWSER",
        help="chromium (the default), firefox or webkit.",
    )
    install.add_argument(
        "--with-deps",
        action="store_true",
        help="Also install the system packages that the browsers need (Linux).",
    )
    add_verbose(install)
    install.set_defaults(handler=lambda arguments: _install(install, arguments))
    installed = actions.add_parser(
        "installed",
        help="Say whether the browser binaries are there, without a download: exit code 0 "
        "when they are, 1 when they are not.",
    )
    installed.add_argument(
        "engines",
        nargs="*",
        metavar="BROWSER",
        help="chromium (the default), firefox or webkit.",
    )
    add_verbose(installed)
    installed.set_defaults(handler=lambda arguments: _installed(installed, arguments))
    check = actions.add_parser(
        "check",
        help="Start the browser of the test cases as a run does, and say whether it starts "
        "with its sandbox.",
    )
    add_verbose(check)
    check.set_defaults(handler=_check)


def _engines(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> list[str]:
    engines: list[str] = arguments.engines or ["chromium"]
    unknown = [engine for engine in engines if engine not in browsers.ENGINES]
    if unknown:
        parser.error(f"unknown browser: {', '.join(unknown)}")
    return engines


def _installed(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> int:
    engines = _engines(parser, arguments)
    if browsers.installed(engines):
        print("The browser binaries are installed.")
        return 0
    print(
        f"The browser binaries are not installed. Install them with: alyvix browsers install "
        f"{' '.join(engines)}",
        file=sys.stderr,
    )
    return 1


def _install(parser: argparse.ArgumentParser, arguments: argparse.Namespace) -> int:
    engines = _engines(parser, arguments)
    if browsers.install(engines, with_deps=arguments.with_deps):
        return 0
    print("The browsers could not be installed.", file=sys.stderr)
    return 1


def _check(_: argparse.Namespace) -> int:
    session = WebSession(BrowserSettings())
    try:
        session.start()
    except WebFailure as failure:
        print(f"The browser does not start: {failure.message}", file=sys.stderr)
        return 1
    finally:
        session.close()
    if session.sandboxed:
        print("The browser starts with its sandbox.")
        return 0
    print("The browser starts only without its sandbox.", file=sys.stderr)
    return _NO_SANDBOX
