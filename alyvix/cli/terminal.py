# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Texts of files and of pages, before they are printed."""


def printable(text: str, *, keep: str = "") -> str:
    """A text without the characters that could control the terminal. The characters of `keep`
    stay: the line ends of a text that may have more than one line."""
    return "".join(
        character if character.isprintable() or character in keep else "?" for character in text
    )
