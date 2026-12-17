# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""`alyvix report push` and `alyvix run --server` against a fake Alyvix Server on this machine:
every answer of the upload route, the checks made before anything is sent, and the token, which
never shows in any output."""

import base64
import contextlib
import json
import logging
import socket
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import trustme
from flows import START, document, graph
from specs import FIXTURES

from alyvix import report, testcase
from alyvix.cli import main, upload

REPORT = FIXTURES / "archives" / "portal_login_timeout.report.alyvix"
TOKEN = "axp_" + "0123456789abcdef" * 4
RUN_ID = "0193a0b2-7c4d-7e8f-9a0b-1c2d3e4f5a6b"
REQUEST_ID = "3f0c9a1e5b7d4c2a9e8f6b1d0c3a5e7f"


@dataclass
class Fake:
    """A fake server: what it answers, and what it was sent."""

    status: int = 201
    body: Any = field(default_factory=lambda: {"run_id": RUN_ID})
    headers: dict[str, str] = field(default_factory=dict)
    # Set: the server answers only after it, or after 10 seconds.
    hold: threading.Event | None = None
    received: list[tuple[str, dict[str, str], bytes]] = field(default_factory=list)
    url: str = ""


def _serve(fake: Fake, tls: ssl.SSLContext | None = None) -> Iterator[Fake]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            sent = self.rfile.read(size)
            fake.received.append((self.path, {k.lower(): v for k, v in self.headers.items()}, sent))
            if fake.hold is not None:
                fake.hold.wait(10)
            content = fake.body if isinstance(fake.body, bytes) else json.dumps(fake.body).encode()
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            for name, value in fake.headers.items():
                self.send_header(name, value)
            # A caller that gave up waiting has closed the connection: the answer goes
            # nowhere, and the error would be printed into the output of a later test.
            with contextlib.suppress(OSError):
                self.end_headers()
                self.wfile.write(content)

        def log_message(self, format: str, *args: Any) -> None:
            """The requests are not written to the output of the tests."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    if tls is not None:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    fake.url = f"{'http' if tls is None else 'https'}://127.0.0.1:{server.server_port}"
    yield fake
    if fake.hold is not None:
        fake.hold.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def fake() -> Iterator[Fake]:
    yield from _serve(Fake())


@pytest.fixture
def other() -> Iterator[Fake]:
    """A second server, the target of a redirect."""
    yield from _serve(Fake())


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(upload.TOKEN_VARIABLE, TOKEN)


def push(fake: Fake, *more: str, file: Path = REPORT) -> int:
    return main(["report", "push", str(file), "--server", fake.url, "--tenant", "acme", *more])


def error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message, "request_id": REQUEST_ID}


def test_a_report_is_sent_as_a_stream_with_the_token_and_the_run_is_stored(
    fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    assert push(fake) == 0
    assert capsys.readouterr() == (
        f"The run {RUN_ID} is stored on the server, in the tenant 'acme'.\n",
        "",
    )
    [(path, headers, body)] = fake.received
    assert path == "/alpha/v1/acme/runs"
    assert headers["content-type"] == "application/vnd.alyvix.report+zip"
    assert headers["authorization"] == f"Bearer {TOKEN}"
    assert body == REPORT.read_bytes()
    assert headers["content-length"] == str(len(body))


def test_the_same_report_again_is_a_run_the_server_has_already(
    fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.status = 200
    assert push(fake) == 0
    assert capsys.readouterr().out == (
        f"The server has the run {RUN_ID} already, in the tenant 'acme': nothing changed.\n"
    )


def test_the_path_of_the_address_and_the_name_of_the_tenant_make_the_route(
    fake: Fake,
) -> None:
    command = ["report", "push", str(REPORT), "--server", f"{fake.url}/alyvix/", "--tenant"]
    assert main([*command, "team a/b"]) == 0
    assert fake.received[0][0] == "/alyvix/alpha/v1/team%20a%2Fb/runs"


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (
            409,
            error("run_exists", "A run with this id is stored already."),
            "Another tenant of the server has a run with the id of this report, so it cannot be "
            "stored in the tenant 'acme'. Send the report to the tenant of that run.",
        ),
        (
            413,
            error("too_large", "The body is too large."),
            "The report is over the limit of the server for one report. Record fewer "
            "screenshots or artifacts (video, network log, trace) in the settings of the test "
            "case, then run it again.",
        ),
        (
            422,
            error("report_invalid", "The file is not a report:\x1b[31m cut."),
            "The server cannot use this report file: The file is not a report:?[31m cut.",
        ),
        (
            422,
            error("testcase_unknown", "The tenant has no such test case."),
            "The tenant 'acme' has no test case with the id of this report. Save the test case "
            "to the server first, from Studio, then send the report again.",
        ),
        (
            401,
            error("unauthorized", "The token is not valid."),
            "The server did not accept the token of ALYVIX_SERVER_TOKEN: it is not valid, or it "
            "has expired. Set it to one personal access token of the server, with the role "
            '"uploader" or "editor" of the tenant \'acme\'.',
        ),
        (
            403,
            error("forbidden", "Not allowed."),
            "The token of ALYVIX_SERVER_TOKEN does not allow uploads to the tenant 'acme'. Set it "
            'to one personal access token of the server, with the role "uploader" or "editor" of '
            "this tenant.",
        ),
        (
            404,
            error("not_found", "Nothing here."),
            "The server at {url} has no address for uploads. Check --server: it is the address "
            "of the Alyvix Server, without /alpha/v1.",
        ),
        (
            500,
            error("internal_error", "Something went wrong."),
            "The server could not store the report because of a problem on its side (status "
            "500). Send the report again later; when it fails again, give the request id to the "
            "administrator of the server.",
        ),
        (
            429,
            error("slow_down", "Too many requests."),
            "The server refused the report (status 429, slow_down). Too many requests.",
        ),
    ],
)
def test_every_refusal_of_the_server_is_a_sentence_with_its_request_id(
    fake: Fake,
    capsys: pytest.CaptureFixture[str],
    status: int,
    body: dict[str, str],
    message: str,
) -> None:
    fake.status, fake.body = status, body
    assert push(fake) == 3
    assert capsys.readouterr() == (
        "",
        f"{message.format(url=fake.url)} (request id: {REQUEST_ID})\n",
    )


def test_an_answer_that_is_not_of_an_alyvix_server_is_not_taken_as_a_stored_run(
    fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.status, fake.body = 200, b"<html>" + b"x" * 100_000
    fake.headers = {"x-request-id": "from-the-header"}
    assert push(fake) == 3
    assert capsys.readouterr().err == (
        "The answer of the server cannot be read, so it is not known whether it has the run. "
        "Check that --server is the address of an Alyvix Server. (request id: from-the-header)\n"
    )


def test_a_redirect_is_not_followed_so_the_token_stays_with_the_address_given(
    fake: Fake, other: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.status, fake.body = 307, b""
    fake.headers = {"Location": f"{other.url}/alpha/v1/acme/runs"}
    assert push(fake) == 3
    assert capsys.readouterr().err == (
        f"The server at {fake.url} answered with a redirect to {other.url}/alpha/v1/acme/runs. "
        "It is not followed, so that the token goes only to the address that was given: give "
        "the address of the Alyvix Server itself with --server.\n"
    )
    assert len(fake.received) == 1
    assert other.received == []


def test_a_server_that_does_not_answer_ends_the_upload(
    fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(upload, "ANSWER_TIMEOUT_S", 0.5)
    fake.hold = threading.Event()
    assert push(fake) == 3
    assert capsys.readouterr().err == (
        "The server did not answer within 0.5 seconds. It may still store the run: send the "
        "report again later, and the server says whether it has the run already.\n"
    )


def test_no_server_at_the_address(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    fake.url = "http://127.0.0.1:9"
    assert push(fake) == 3
    assert capsys.readouterr().err == (
        "No connection to the server at http://127.0.0.1:9. Check the address and that the "
        "server is running.\n"
    )


@pytest.mark.parametrize(
    ("address", "message"),
    [
        (
            "http://alyvix.example.com",
            "The address of --server must start with https://: over http:// the token and the "
            "report would travel unencrypted. http:// is taken only for this machine "
            "(localhost, 127.0.0.1, ::1).",
        ),
        (
            "alyvix.example.com",
            "The address of --server starts with https://, for example https://alyvix.example.com.",
        ),
        (
            "https://user:pass@alyvix.example.com",
            "The address of --server is only the scheme, the name of the server, its port and "
            "its path: no user name, no password, no query. The token comes from "
            "ALYVIX_SERVER_TOKEN.",
        ),
        (
            "https://alyvix.example.com:99999",
            "The address of --server has a name or a port that cannot be used.",
        ),
    ],
)
def test_an_address_that_cannot_be_used_is_refused_before_anything_is_sent(
    capsys: pytest.CaptureFixture[str], address: str, message: str
) -> None:
    command = ["report", "push", str(REPORT), "--server", address, "--tenant", "acme"]
    assert main(command) == 3
    assert capsys.readouterr().err == f"{message}\n"


@pytest.mark.parametrize("address", ["http://localhost:1", "http://[::1]:1", "http://127.0.0.2:1"])
def test_plain_http_is_taken_for_this_machine(address: str) -> None:
    assert upload.server(address, "acme", None).tls is None


def test_without_a_token_nothing_is_sent(
    fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(upload.TOKEN_VARIABLE)
    assert push(fake) == 3
    assert capsys.readouterr().err == (
        "Set the environment variable ALYVIX_SERVER_TOKEN to one personal access token of the "
        'server, with the role "uploader" or "editor" of the tenant. The token is never given '
        "on the command line, where other users of the machine could see it.\n"
    )
    monkeypatch.setenv(upload.TOKEN_VARIABLE, f"{TOKEN}\n")
    assert push(fake) == 3
    assert capsys.readouterr().err.startswith(
        "The environment variable ALYVIX_SERVER_TOKEN has characters that a token does not have"
    )
    assert fake.received == []


def test_a_file_over_the_limit_of_the_server_is_not_sent(
    fake: Fake, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    large = tmp_path / "large.report.alyvix"
    with large.open("wb") as stream:
        stream.truncate(report.MAX_BYTES + 1)
    assert push(fake, file=large) == 3
    assert capsys.readouterr().err == (
        "The report file is over 64 MiB, the limit of the server for one report, so it was not "
        "sent. Record fewer screenshots or artifacts (video, network log, trace) in the settings "
        "of the test case, then run it again.\n"
    )
    assert push(fake, file=tmp_path / "missing.report.alyvix") == 3
    assert capsys.readouterr().err == "The report file does not exist.\n"
    assert fake.received == []


def test_a_private_authority_is_trusted_with_ca_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    authority = trustme.CA()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    authority.issue_cert("127.0.0.1").configure_cert(context)
    for fake in _serve(Fake(), context):
        assert push(fake) == 3
        assert capsys.readouterr().err == (
            f"The certificate of the server at {fake.url} is not trusted on this machine, or it "
            "is not made for this name. When the server has a certificate of a private "
            "authority, give the certificate of that authority with --ca-file.\n"
        )
        not_pem = tmp_path / "not.pem"
        not_pem.write_text("not a certificate", encoding="utf-8")
        assert push(fake, "--ca-file", str(not_pem)) == 3
        assert capsys.readouterr().err == (
            "The file of --ca-file holds no certificate that can be used: it must be the "
            "certificate of the authority, in PEM format.\n"
        )
        pem = tmp_path / "authority.pem"
        authority.cert_pem.write_to_path(str(pem))
        assert push(fake, "--ca-file", str(pem)) == 0
        assert capsys.readouterr().out.startswith(f"The run {RUN_ID} is stored")
        assert len(fake.received) == 1


def _relay(source: socket.socket, sink: socket.socket) -> None:
    """Carry what `source` sends to `sink`, then tell `sink` that no more comes. The socket
    stays open: the other direction may still carry an answer, and a socket that is closed
    while it is read can lose what was on its way."""
    with contextlib.suppress(OSError):
        while block := source.recv(65536):
            sink.sendall(block)
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)


def _proxy_to(port: int, asked: list[bytes], status: bytes) -> socket.socket:
    """A proxy on this machine that takes one connection: it notes what it was asked in clear
    and, when `status` is 200, carries the connection to the server on `port`."""
    listener = socket.create_server(("127.0.0.1", 0))

    def carry() -> None:
        client, _ = listener.accept()
        head = b""
        while b"\r\n\r\n" not in head:
            head += client.recv(4096)
        asked.append(head)
        client.sendall(b"HTTP/1.1 " + status + b"\r\n\r\n")
        if not status.startswith(b"200"):
            client.close()
            return
        with client, socket.create_connection(("127.0.0.1", port)) as server:
            there = threading.Thread(target=_relay, args=(client, server), daemon=True)
            there.start()
            _relay(server, client)
            # The caller closes its side once it has the answer.
            there.join(10)

    threading.Thread(target=carry, daemon=True).start()
    return listener


def test_a_server_is_reached_through_the_proxy_of_the_machine_which_never_sees_the_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    authority = trustme.CA()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    authority.issue_cert("alyvix.test").configure_cert(context)
    pem = tmp_path / "authority.pem"
    authority.cert_pem.write_to_path(str(pem))
    address = ["--server", "https://alyvix.test:8443", "--tenant", "acme", "--ca-file", str(pem)]
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    for fake in _serve(Fake(), context):
        port = int(fake.url.rsplit(":", 1)[1])
        asked: list[bytes] = []
        with _proxy_to(port, asked, b"200 Connection established") as proxy:
            monkeypatch.setenv(
                "HTTPS_PROXY", f"http://ada:s%20cret@127.0.0.1:{proxy.getsockname()[1]}"
            )
            assert main(["report", "push", str(REPORT), *address]) == 0
        assert capsys.readouterr().out.startswith(f"The run {RUN_ID} is stored")
        (head,) = asked
        assert head.startswith(b"CONNECT alyvix.test:8443 HTTP/1.")
        assert b"Proxy-Authorization: Basic " + base64.b64encode(b"ada:s cret") in head
        assert TOKEN.encode() not in head
        assert fake.received[0][1]["authorization"] == f"Bearer {TOKEN}"

        # A proxy that refuses is named, with the way around it.
        refused: list[bytes] = []
        with _proxy_to(port, refused, b"403 Forbidden") as proxy:
            at = f"127.0.0.1:{proxy.getsockname()[1]}"
            monkeypatch.setenv("HTTPS_PROXY", f"http://{at}")
            assert main(["report", "push", str(REPORT), *address]) == 3
        assert capsys.readouterr().err == (
            f"No connection to the server at https://alyvix.test:8443 through the proxy {at}, "
            "which this machine uses for https (the environment variable HTTPS_PROXY, or the "
            "settings of the system). Check the proxy and the address; to reach the server "
            "without the proxy, add the name of the server to the environment variable "
            "NO_PROXY.\n"
        )
        assert len(fake.received) == 1

    # The server is reached directly when NO_PROXY names it, and this machine always is.
    monkeypatch.setenv("NO_PROXY", "alyvix.test")
    assert upload.server("https://alyvix.test:8443", "acme", None).proxy is None
    monkeypatch.delenv("NO_PROXY")
    assert upload.server("https://alyvix.test:8443", "acme", None).proxy is not None
    assert upload.server("https://127.0.0.1:8443", "acme", None).proxy is None
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    with pytest.raises(upload.UploadFailed, match="cannot be used"):
        upload.server("https://alyvix.test:8443", "acme", None)


def saved(tmp_path: Path) -> str:
    path = tmp_path / "example.alyvix"
    testcase.save(testcase.new(document(graph([START]))), path)
    return str(path)


def test_a_run_with_a_server_sends_its_report_and_ends_with_its_state(
    fake: Fake, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["run", saved(tmp_path), "--server", fake.url, "--tenant", "acme"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == f"The run {RUN_ID} is stored on the server, in the tenant 'acme'."
    report = Path(out[-2].removeprefix("Report: "))
    assert fake.received[0][2] == report.read_bytes()


def test_a_run_whose_upload_fails_keeps_its_report_and_says_how_to_send_it(
    fake: Fake, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.status, fake.body = 422, error("testcase_unknown", "No such test case.")
    pem = tmp_path / "authority.pem"
    command = ["run", saved(tmp_path), "--server", fake.url, "--tenant", "acme"]
    assert main([*command, "--ca-file", str(pem)]) == 3
    captured = capsys.readouterr()
    report = Path(captured.out.splitlines()[-1].removeprefix("Report: "))
    assert report.is_file()
    assert captured.err == (
        "The tenant 'acme' has no test case with the id of this report. Save the test case to "
        f"the server first, from Studio, then send the report again. (request id: {REQUEST_ID})\n"
        f'The report file is kept. To send it later: alyvix report push "{report}" --server '
        f'{fake.url} --tenant "acme" --ca-file "{pem}"\n'
    )


def test_a_run_whose_server_cannot_be_used_does_not_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(upload.TOKEN_VARIABLE)
    command = ["run", saved(tmp_path), "--server", "https://alyvix.example.com", "--tenant", "a"]
    assert main(command) == 3
    assert capsys.readouterr().err.startswith("Set the environment variable ALYVIX_SERVER_TOKEN")
    assert list(tmp_path.glob("*.report.alyvix")) == []


@pytest.mark.parametrize(
    "more",
    [
        ["--server", "https://alyvix.example.com"],
        ["--tenant", "acme"],
        ["--ca-file", "authority.pem"],
    ],
)
def test_server_and_tenant_go_together(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], more: list[str]
) -> None:
    with pytest.raises(SystemExit) as ended:
        main(["run", saved(tmp_path), *more])
    assert ended.value.code == 2
    assert "go" in capsys.readouterr().err
    assert list(tmp_path.glob("*.report.alyvix")) == []


def test_the_token_shows_in_no_output_also_with_verbose(
    fake: Fake, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    address = fake.url
    for status, body in [(201, {"run_id": RUN_ID}), (401, error("unauthorized", TOKEN))]:
        fake.status, fake.body = status, body
        push(fake, "--verbose")
    fake.url = "http://127.0.0.1:9"
    push(fake, "--verbose")
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err + caplog.text
    assert "No connection to the server" in captured.err
    # The same in a process of its own, where --verbose sends the technical log to the
    # standard error.
    for server in (address, "http://127.0.0.1:9"):
        command = ["report", "push", str(REPORT), "--server", server, "--tenant", "acme"]
        done = subprocess.run(
            [sys.executable, "-m", "alyvix", *command, "--verbose"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert done.returncode == 3
        assert TOKEN not in done.stdout + done.stderr
    assert "ConnectionRefusedError" in done.stderr
    assert len(fake.received) == 3
