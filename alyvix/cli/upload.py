# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sending a report file to an Alyvix Server, for `alyvix report push` and `alyvix run
--server`.

The token comes only from the environment variable `ALYVIX_SERVER_TOKEN`: an argument would be
seen in the list of processes. It is never printed and never logged. Redirects are not
followed, so the token goes only to the address that was given. The answers of the server are
read as untrusted input: a bounded size, a checked shape, no control characters.

A server that is not this machine is reached through the proxy that the environment
(`HTTPS_PROXY`, `NO_PROXY`) or the system gives for https, when there is one. The proxy only
carries the encrypted connection: it sees the name of the server, never the token.
"""

import argparse
import base64
import http.client
import ipaddress
import json
import logging
import os
import socket
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Final
from urllib.parse import quote, unquote, urlsplit
from urllib.request import getproxies, proxy_bypass
from uuid import UUID

# The name of the variable, not a token.
TOKEN_VARIABLE: Final = "ALYVIX_SERVER_TOKEN"  # noqa: S105
# The limit of the server for the report of one run.
MAX_BYTES: Final = 64 * 1024 * 1024
CONNECT_TIMEOUT_S: Final = 10.0
# The server reads and stores the whole report before it answers.
ANSWER_TIMEOUT_S: Final = 120.0

_LOG: Final = logging.getLogger(__name__)
_MEDIA_TYPE: Final = "application/vnd.alyvix.report+zip"
_BLOCK_BYTES: Final = 64 * 1024
_ANSWER_MAX_BYTES: Final = 64 * 1024
_TEXT_MAX: Final = 500
_CREDENTIAL_KIND: Final = (
    'one personal access token of the server, with the role "uploader" or "editor"'
)


class UploadFailed(Exception):
    """The server does not have the run. The text is the message for the user."""


@dataclass(frozen=True)
class Proxy:
    """The proxy that carries the connection to a server."""

    host: str
    port: int
    # `Proxy-Authorization`, when the address of the proxy has a user name.
    headers: dict[str, str] = field(repr=False)


@dataclass(frozen=True)
class Server:
    """Where a report goes, checked before anything is sent."""

    address: str
    host: str
    port: int | None
    path: str
    tenant: str
    # None for plain HTTP, which is taken only for this machine.
    tls: ssl.SSLContext | None
    proxy: Proxy | None
    token: str = field(repr=False)


def add_options(parser: argparse.ArgumentParser, *, required: bool) -> None:
    """`--server`, `--tenant` and `--ca-file`."""
    parser.add_argument(
        "--server",
        metavar="URL",
        required=required,
        help="The address of the Alyvix Server, https://... (http:// only for this machine). "
        f"The token comes from the environment variable {TOKEN_VARIABLE}.",
    )
    parser.add_argument(
        "--tenant", metavar="NAME", required=required, help="The tenant that gets the run."
    )
    parser.add_argument(
        "--ca-file",
        type=Path,
        metavar="FILE",
        help="The certificate of the authority of a private server (PEM), trusted beside the "
        "authorities of the system.",
    )


def server(address: str, tenant: str, ca_file: Path | None) -> Server:
    """The checked target of an upload, with the token of the environment."""
    parts = urlsplit(address)
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http") or not parts.hostname:
        raise UploadFailed(
            "The address of --server starts with https://, for example https://alyvix.example.com."
        )
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise UploadFailed(
            "The address of --server is only the scheme, the name of the server, its port and "
            f"its path: no user name, no password, no query. The token comes from {TOKEN_VARIABLE}."
        )
    try:
        port = parts.port
        host = parts.hostname.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        raise UploadFailed(
            "The address of --server has a name or a port that cannot be used."
        ) from None
    if scheme == "http" and not _loopback(host):
        raise UploadFailed(
            "The address of --server must start with https://: over http:// the token and the "
            "report would travel unencrypted. http:// is taken only for this machine "
            "(localhost, 127.0.0.1, ::1)."
        )
    if not tenant or not tenant.isprintable():
        raise UploadFailed("The name of --tenant is empty or has characters that cannot be used.")
    return Server(
        address=address,
        host=host,
        port=port,
        path=quote(parts.path.rstrip("/"), safe="/%"),
        tenant=tenant,
        tls=_tls(ca_file) if scheme == "https" else None,
        proxy=None if scheme == "http" else _proxy(host),
        token=_token(),
    )


def push(file: Path, target: Server) -> str:
    """Send the report file. The message for the user when the server has the run."""
    try:
        stream = file.open("rb")
    except FileNotFoundError:
        raise UploadFailed("The report file does not exist.") from None
    except OSError:
        raise UploadFailed("The report file could not be read.") from None
    with stream:
        size = os.fstat(stream.fileno()).st_size
        if size > MAX_BYTES:
            raise UploadFailed(
                "The report file is over 64 MiB, the limit of the server for one report, so "
                "it was not sent. Record fewer screenshots or artifacts (video, network log, "
                "trace) in the settings of the test case, then run it again."
            )
        status, location, request_id, body = _send(stream, size, target)
    return _outcome(status, location, request_id, body, target)


def _token() -> str:
    token = os.environ.get(TOKEN_VARIABLE, "")
    if not token:
        raise UploadFailed(
            f"Set the environment variable {TOKEN_VARIABLE} to {_CREDENTIAL_KIND} of the tenant. "
            "The token is never given on the command line, where other users of the machine "
            "could see it."
        )
    # A character outside this range would make the header fail with the token in the error.
    if not all("!" <= character <= "~" for character in token):
        raise UploadFailed(
            f"The environment variable {TOKEN_VARIABLE} has characters that a token does not "
            f"have (spaces, line breaks, characters that are not ASCII). It must hold "
            f"{_CREDENTIAL_KIND}, as the server showed it."
        )
    return token


def _tls(ca_file: Path | None) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if ca_file is None:
        return context
    try:
        context.load_verify_locations(cafile=ca_file)
    except ssl.SSLError:
        raise UploadFailed(
            "The file of --ca-file holds no certificate that can be used: it must be the "
            "certificate of the authority, in PEM format."
        ) from None
    except OSError:
        raise UploadFailed("The file of --ca-file could not be read.") from None
    return context


def _proxy(host: str) -> Proxy | None:
    """The proxy of the machine for an https server; None when the server is reached directly."""
    if _loopback(host) or proxy_bypass(host):
        return None
    address = getproxies().get("https", "")
    if not address:
        return None
    parts = urlsplit(address if "://" in address else f"http://{address}")
    try:
        name, port = parts.hostname, parts.port
    except ValueError:
        name = None
    if parts.scheme != "http" or not name:
        raise UploadFailed(
            "The proxy of this machine for https (the environment variable HTTPS_PROXY, or the "
            "settings of the system) cannot be used: its address must be like "
            "http://proxy.example.com:3128. To reach the server without a proxy, add the name "
            "of the server to the environment variable NO_PROXY."
        )
    headers: dict[str, str] = {}
    if parts.username is not None:
        credentials = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        encoded = base64.b64encode(credentials.encode("utf-8")).decode("ascii")
        headers["Proxy-Authorization"] = f"Basic {encoded}"
    return Proxy(name, port or 80, headers)


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _send(stream: BinaryIO, size: int, target: Server) -> tuple[int, str, str, bytes]:
    """Status, `Location`, request id and at most `_ANSWER_MAX_BYTES` of the body."""
    proxy = target.proxy
    connection = (
        http.client.HTTPSConnection(
            target.host if proxy is None else proxy.host,
            target.port if proxy is None else proxy.port,
            timeout=CONNECT_TIMEOUT_S,
            context=target.tls,
            blocksize=_BLOCK_BYTES,
        )
        if target.tls is not None
        else http.client.HTTPConnection(
            target.host, target.port, timeout=CONNECT_TIMEOUT_S, blocksize=_BLOCK_BYTES
        )
    )
    if proxy is not None:
        # The proxy opens the way; the encrypted connection is then made with the server.
        connection.set_tunnel(target.host, target.port, headers=proxy.headers)
    try:
        _connect(connection, target)
        connection.sock.settimeout(ANSWER_TIMEOUT_S)
        try:
            connection.request(
                "POST",
                f"{target.path}/alpha/v1/{quote(target.tenant, safe='')}/runs",
                body=stream,
                headers={
                    "Content-Type": _MEDIA_TYPE,
                    "Content-Length": str(size),
                    "Accept": "application/json",
                    "Authorization": f"Bearer {target.token}",
                },
            )
            response = connection.getresponse()
            body = response.read(_ANSWER_MAX_BYTES + 1)
        except TimeoutError:
            _LOG.info("no answer from %s", target.address, exc_info=True)
            raise UploadFailed(
                f"The server did not answer within {ANSWER_TIMEOUT_S:g} seconds. It may still "
                "store the run: send the report again later, and the server says whether it has "
                "the run already."
            ) from None
        except (OSError, http.client.HTTPException):
            _LOG.info("the connection to %s was lost", target.address, exc_info=True)
            raise UploadFailed(
                "The connection to the server was lost before its answer. Send the report again."
            ) from None
    finally:
        connection.close()
    return (
        response.status,
        response.getheader("Location", ""),
        response.getheader("x-request-id", ""),
        body,
    )


def _connect(connection: http.client.HTTPConnection, target: Server) -> None:
    try:
        connection.connect()
    except TimeoutError:
        _LOG.info("no connection to %s", target.address, exc_info=True)
        raise UploadFailed(
            f"The server at {target.address} did not answer within {CONNECT_TIMEOUT_S:g} "
            "seconds. Check the address and that the server is running."
        ) from None
    except ssl.SSLCertVerificationError:
        _LOG.info("the certificate of %s was refused", target.address, exc_info=True)
        raise UploadFailed(
            f"The certificate of the server at {target.address} is not trusted on this machine, "
            "or it is not made for this name. When the server has a certificate of a private "
            "authority, give the certificate of that authority with --ca-file."
        ) from None
    except ssl.SSLError:
        _LOG.info("no secure connection to %s", target.address, exc_info=True)
        raise UploadFailed(
            f"A secure connection to the server at {target.address} could not be made. Check "
            "that the address is the one of the Alyvix Server."
        ) from None
    except socket.gaierror:
        _LOG.info("the name of %s was not found", target.address, exc_info=True)
        raise UploadFailed(
            f"The name of the server {target.host} was not found. Check the address of --server."
        ) from None
    except OSError:
        _LOG.info("no connection to %s", target.address, exc_info=True)
        if target.proxy is not None:
            raise UploadFailed(
                f"No connection to the server at {target.address} through the proxy "
                f"{target.proxy.host}:{target.proxy.port}, which this machine uses for https "
                "(the environment variable HTTPS_PROXY, or the settings of the system). Check "
                "the proxy and the address; to reach the server without the proxy, add the "
                "name of the server to the environment variable NO_PROXY."
            ) from None
        raise UploadFailed(
            f"No connection to the server at {target.address}. Check the address and that the "
            "server is running."
        ) from None


def _outcome(status: int, location: str, header_id: str, body: bytes, target: Server) -> str:
    """The message for a run that the server has, or UploadFailed with the reason."""
    document = _document(body)
    request_id = _text(document.get("request_id")) or _text(header_id)
    code = _text(document.get("code"))
    message = _text(document.get("message"))
    tenant = target.tenant
    if status in (200, 201):
        run_id = _run_id(document.get("run_id"))
        if run_id is None:
            raise UploadFailed(
                _with_id(
                    "The answer of the server cannot be read, so it is not known whether it has "
                    "the run. Check that --server is the address of an Alyvix Server.",
                    request_id,
                )
            )
        if status == 201:
            return f"The run {run_id} is stored on the server, in the tenant '{tenant}'."
        return (
            f"The server has the run {run_id} already, in the tenant '{tenant}': nothing changed."
        )
    if status == 401:
        reason = (
            f"The server did not accept the token of {TOKEN_VARIABLE}: it is not valid, or it "
            f"has expired. Set it to {_CREDENTIAL_KIND} of the tenant '{tenant}'."
        )
    elif status == 403:
        reason = (
            f"The token of {TOKEN_VARIABLE} does not allow uploads to the tenant '{tenant}'. "
            f"Set it to {_CREDENTIAL_KIND} of this tenant."
        )
    elif status == 404:
        reason = (
            f"The server at {target.address} has no address for uploads. Check --server: it is "
            "the address of the Alyvix Server, without /alpha/v1."
        )
    elif code == "run_exists":
        reason = (
            "Another tenant of the server has a run with the id of this report, so it cannot be "
            f"stored in the tenant '{tenant}'. Send the report to the tenant of that run."
        )
    elif status == 413:
        reason = (
            "The report is over the limit of the server for one report. Record fewer "
            "screenshots or artifacts (video, network log, trace) in the settings of the test "
            "case, then run it again."
        )
    elif code == "testcase_unknown":
        reason = (
            f"The tenant '{tenant}' has no test case with the id of this report. Save the test "
            "case to the server first, from Studio, then send the report again."
        )
    elif code == "report_invalid":
        reason = f"The server cannot use this report file: {message or 'it cannot be read.'}"
    elif 300 <= status < 400:
        target_of = f" to {_text(location)}" if location else ""
        reason = (
            f"The server at {target.address} answered with a redirect{target_of}. It is not "
            "followed, so that the token goes only to the address that was given: give the "
            "address of the Alyvix Server itself with --server."
        )
    elif status >= 500:
        reason = (
            f"The server could not store the report because of a problem on its side (status "
            f"{status}). Send the report again later; when it fails again, give the request id "
            "to the administrator of the server."
        )
    else:
        about = f", {code}" if code else ""
        said = f" {message}" if message else ""
        reason = f"The server refused the report (status {status}{about}).{said}"
    raise UploadFailed(_with_id(reason, request_id))


def _with_id(reason: str, request_id: str) -> str:
    return f"{reason} (request id: {request_id})" if request_id else reason


def _document(body: bytes) -> dict[str, object]:
    """The JSON object of an answer; empty when the answer is something else."""
    if len(body) > _ANSWER_MAX_BYTES:
        return {}
    try:
        document = json.loads(body)
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}


def _text(value: object) -> str:
    """A text of the server, bounded and without the characters that could control the
    terminal; empty for anything that is not a text."""
    if not isinstance(value, str):
        return ""
    return "".join(c if c.isprintable() else "?" for c in value[:_TEXT_MAX]).strip()


def _run_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value))
    except ValueError:
        return None
