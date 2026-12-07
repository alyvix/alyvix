# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fixtures of the web tests: a small server on this machine, and the browser of a run.

A test module that uses `site` names its pages in `PAGES` (path to the HTML of the body, or
to the bytes of a file to download) and may name in `DELAYS` the seconds the server waits
before an answer. `/echo` answers with what it was sent, `/echo?auth=1` after HTTP credentials.
"""

import json
import ssl
import threading
import time
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import trustme

from alyvix.web import BrowserSettings, WebSession


class _Handler(BaseHTTPRequestHandler):
    pages: Mapping[str, str | bytes] = {}
    delays: Mapping[str, float] = {}

    def do_GET(self) -> None:
        if self.path.startswith("/echo"):
            self._echo()
            return
        body = self.pages.get(self.path)
        if body is None:
            self.send_error(404)
            return
        time.sleep(self.delays.get(self.path, 0))
        if isinstance(body, bytes):
            name = self.path.rsplit("/", 1)[-1]
            self._answer(200, body, "application/octet-stream", attachment=name)
            return
        content = f"<!DOCTYPE html><html><body>{body}</body></html>".encode()
        self._answer(200, content, "text/html; charset=utf-8")

    def do_POST(self) -> None:
        self._echo()

    def _echo(self) -> None:
        """What the request was, as JSON; `?status=` sets the status of the answer, `?auth=1`
        asks for HTTP credentials first."""
        query = parse_qs(urlsplit(self.path).query)
        if "auth" in query and "Authorization" not in self.headers:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="test"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        time.sleep(float(query.get("delay", ["0"])[0]))
        size = int(self.headers.get("Content-Length") or 0)
        sent = {
            "method": self.command,
            "body": self.rfile.read(size).decode(),
            "headers": {key.lower(): value for key, value in self.headers.items()},
        }
        self._answer(
            int(query.get("status", ["200"])[0]),
            json.dumps(sent).encode(),
            "application/json",
            cookie="visit=1",
        )

    def _answer(
        self,
        status: int,
        content: bytes,
        kind: str,
        *,
        attachment: str = "",
        cookie: str = "",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args: Any) -> None:
        """The requests are not written to the output of the tests."""


@pytest.fixture(scope="module")
def site(request: pytest.FixtureRequest) -> Iterator[str]:
    """The address of a server with the pages of the test module."""
    yield from _serve(request, None)


@pytest.fixture(scope="module")
def secure_site(request: pytest.FixtureRequest) -> Iterator[str]:
    """The same pages over HTTPS, with a certificate of an authority that nobody trusts."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    trustme.CA().issue_cert("127.0.0.1").configure_cert(context)
    yield from _serve(request, context)


def _serve(request: pytest.FixtureRequest, tls: ssl.SSLContext | None) -> Iterator[str]:
    handler = type(
        "Handler",
        (_Handler,),
        {
            "pages": getattr(request.module, "PAGES", {}),
            "delays": getattr(request.module, "DELAYS", {}),
        },
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    if tls is not None:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"{'http' if tls is None else 'https'}://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def logs() -> list[tuple[str, str]]:
    return []


@pytest.fixture
def session(logs: list[tuple[str, str]]) -> Iterator[WebSession]:
    """A headless browser that writes the lines of its run log into `logs`."""
    made = WebSession(BrowserSettings(), log=lambda level, message: logs.append((level, message)))
    yield made
    made.close()
