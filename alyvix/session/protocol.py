# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The messages of the session protocol on a byte stream: a `Content-Length` header, an empty
line, a JSON body (alyvix/spec/session-protocol.md, "Transport").
"""

import json
from collections.abc import Mapping
from typing import IO, Any, Final

PROTOCOL_VERSION: Final = 1
# A message holds at most a whole test case with its code files.
MAX_MESSAGE_BYTES: Final = 64 * 1024 * 1024
_MAX_HEADER_BYTES: Final = 256
_LENGTH: Final = b"content-length:"

# The JSON-RPC codes of the protocol.
PARSE_ERROR: Final = -32700
INVALID_REQUEST: Final = -32600
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
RUNTIME_ERROR: Final = -32000


class FramingError(Exception):
    """The stream does not hold a message where one must start. Nothing more can be read
    from it: where the next message starts is not known."""


def read_message(stream: IO[bytes]) -> bytes | None:
    """The body of the next message; None when the stream ended before a new message."""
    length: int | None = None
    while True:
        line = stream.readline(_MAX_HEADER_BYTES + 1)
        if not line:
            if length is None:
                return None
            raise FramingError("the stream ended inside a header")
        if not line.endswith(b"\n") or len(line) > _MAX_HEADER_BYTES:
            raise FramingError("a header line is too long")
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(_LENGTH):
            digits = line[len(_LENGTH) :].strip()
            if not digits.isdigit() or int(digits) > MAX_MESSAGE_BYTES:
                raise FramingError("the length of a message is not a number, or is too large")
            length = int(digits)
    if length is None:
        raise FramingError("a message has no Content-Length header")
    body = stream.read(length)
    if len(body) != length:
        raise FramingError("the stream ended inside a message")
    return body


def write_message(stream: IO[bytes], message: Mapping[str, Any]) -> None:
    body = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    stream.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    stream.flush()
