# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The screenshot store of the native module."""

import os

import pytest
from specs import FIXTURES

from alyvix._native import Picture, Store, StoreError, StoreWriter


def test_pictures_written_from_python_are_rebuilt_bit_for_bit() -> None:
    width, height = 96, 64
    first = bytearray(os.urandom(width * height * 3))
    # The same picture with one changed tile: stored as a delta frame.
    second = bytearray(first)
    second[(10 * width + 40) * 3 : (10 * width + 50) * 3] = bytes(30)
    pictures = [
        Picture(width, height, bytes(first)),
        Picture(width, height, bytes(second)),
        Picture(32, 16, os.urandom(32 * 16 * 3)),
    ]

    writer = StoreWriter()
    assert [writer.push(picture) for picture in pictures] == [0, 1, 2]
    store = Store(writer.finish())
    assert len(store) == len(pictures)
    for index, picture in enumerate(pictures):
        rebuilt = store.rebuild(index)
        assert (rebuilt.width, rebuilt.height) == (picture.width, picture.height)
        assert rebuilt.pixels == picture.pixels


def test_the_session_fixture_opens() -> None:
    store = Store((FIXTURES / "imgstore" / "session.axs").read_bytes())
    assert len(store) == 50
    first = store.rebuild(0)
    assert (first.width, first.height) == (1280, 800)
    assert len(first.pixels) == 1280 * 800 * 3


def test_errors_of_the_store_have_a_kind() -> None:
    with pytest.raises(StoreError) as raised:
        Store(b"not a store")
    assert raised.value.kind == "invalid_store"

    with pytest.raises(StoreError) as raised:
        Store((FIXTURES / "imgstore" / "empty.axs").read_bytes()).rebuild(0)
    assert raised.value.kind == "no_such_frame"

    with pytest.raises(StoreError) as raised:
        Picture(2, 2, bytes(11))
    assert raised.value.kind == "invalid_picture"

    with pytest.raises(StoreError) as raised:
        Picture.from_png(b"not a png file")
    assert raised.value.kind == "invalid_picture"
