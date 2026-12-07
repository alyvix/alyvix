# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The example stores of `alyvix/spec/fixtures/imgstore` have the byte layout of
`alyvix/spec/imgstore.md`.

The stores are built here with the standard library only, from the text of the specification. This
is not a codec: it writes one fixed example, so that the real codec has bytes to be compared with
that it did not produce itself.
"""

import hashlib
import struct
import zlib
from pathlib import Path

from specs import FIXTURES

STORES = FIXTURES / "imgstore"
MAGIC = b"AXS1"
KEY_FRAME, DELTA_FRAME = 0, 1
CODEC_PNG = 1
NO_BASE = 0xFFFFFFFF
RED, GREEN, BLUE = b"\xff\x00\x00", b"\x00\xff\x00", b"\x00\x00\xff"


def stored_zlib(data: bytes) -> bytes:
    """A zlib stream with one block that is not compressed.

    Written by hand and not with `zlib.compress`: two versions of a deflate library may compress
    the same data to different bytes, and the example must be the same bytes everywhere.
    """
    assert len(data) <= 0xFFFF, "one stored block holds at most 65535 bytes"
    block = b"\x01" + struct.pack("<HH", len(data), len(data) ^ 0xFFFF) + data
    return b"\x78\x01" + block + struct.pack(">I", zlib.adler32(data))


def png(width: int, height: int, pixels: bytes) -> bytes:
    """A PNG file of 8-bit RGB pixels: one IDAT chunk, no filter, no compression."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    stride = width * 3
    rows = b"".join(b"\x00" + pixels[y * stride : (y + 1) * stride] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", stored_zlib(rows))
        + chunk(b"IEND", b"")
    )


def png_pixels(data: bytes) -> tuple[int, int, bytes]:
    """Read back a PNG written by `png`."""
    width, height = struct.unpack(">II", data[16:24])
    length = struct.unpack(">I", data[33:37])[0]
    assert data[37:41] == b"IDAT"
    rows = zlib.decompress(data[41 : 41 + length])
    stride = width * 3 + 1
    assert all(rows[y * stride] == 0 for y in range(height)), "only filter 0 is written here"
    return width, height, b"".join(rows[y * stride + 1 : (y + 1) * stride] for y in range(height))


def table_entry(
    kind: int, base: int, width: int, height: int, offset: int, length: int, pixels: bytes
) -> bytes:
    entry = struct.pack("<BBHIIIQQ", kind, CODEC_PNG, 0, base, width, height, offset, length)
    return entry + hashlib.sha256(pixels).digest()


def two_frames_store() -> bytes:
    width, height = 64, 32
    frame0 = b"".join(RED * 32 + BLUE * 32 for _ in range(height))
    frame1 = b"".join(RED * 32 + GREEN * 32 for _ in range(height))
    key_payload = png(width, height, frame0)
    patch = png(32, 32, GREEN * 32 * 32)
    delta_payload = struct.pack("<I", 1) + struct.pack("<IIIIQ", 32, 0, 32, 32, len(patch)) + patch

    first_payload = 12 + 64 * 2
    table = table_entry(
        KEY_FRAME, NO_BASE, width, height, first_payload, len(key_payload), frame0
    ) + table_entry(
        DELTA_FRAME, 0, width, height, first_payload + len(key_payload), len(delta_payload), frame1
    )
    return MAGIC + struct.pack("<HHI", 1, 0, 2) + table + key_payload + delta_payload


def test_empty_store_is_the_header() -> None:
    assert (STORES / "empty.axs").read_bytes() == MAGIC + struct.pack("<HHI", 1, 0, 0)


def test_example_store_has_the_documented_bytes() -> None:
    assert (STORES / "two_frames.axs").read_bytes() == two_frames_store()


def test_example_store_rebuilds_to_the_documented_pictures() -> None:
    data = Path(STORES / "two_frames.axs").read_bytes()
    assert data[:4] == MAGIC
    version, reserved, count = struct.unpack("<HHI", data[4:12])
    assert (version, reserved, count) == (1, 0, 2)

    rebuilt: list[bytes] = []
    expected_offset = 12 + 64 * count
    for index in range(count):
        entry = data[12 + 64 * index : 12 + 64 * (index + 1)]
        kind, codec, zero, base, width, height, offset, length = struct.unpack(
            "<BBHIIIQQ", entry[:32]
        )
        assert (codec, zero, width, height) == (CODEC_PNG, 0, 64, 32)
        assert offset == expected_offset, "payloads follow each other with no gap"
        expected_offset += length
        payload = data[offset : offset + length]

        if kind == KEY_FRAME:
            assert base == NO_BASE
            pixels = png_pixels(payload)[2]
        else:
            assert base < index
            canvas = bytearray(rebuilt[base])
            (patch_count,) = struct.unpack("<I", payload[:4])
            cursor = 4 + 24 * patch_count
            for patch in range(patch_count):
                x, y, patch_width, patch_height, patch_length = struct.unpack(
                    "<IIIIQ", payload[4 + 24 * patch : 28 + 24 * patch]
                )
                assert x % 32 == 0 and y % 32 == 0
                decoded = png_pixels(payload[cursor : cursor + patch_length])
                assert decoded[:2] == (patch_width, patch_height)
                for row in range(patch_height):
                    start = ((y + row) * width + x) * 3
                    canvas[start : start + patch_width * 3] = decoded[2][
                        row * patch_width * 3 : (row + 1) * patch_width * 3
                    ]
                cursor += patch_length
            assert cursor == length
            pixels = bytes(canvas)

        assert hashlib.sha256(pixels).digest() == entry[32:], f"pixel hash of frame {index}"
        rebuilt.append(pixels)

    assert expected_offset == len(data), "the file ends with the last payload"
    assert rebuilt[0][:3] == RED and rebuilt[0][-3:] == BLUE
    assert rebuilt[1][:3] == RED and rebuilt[1][-3:] == GREEN
