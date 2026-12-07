# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Alyvix: web monitoring and automation with performance measures."""

import logging
from collections.abc import Callable

from alyvix._native import version as _native_version

# The technical log of the package goes only where the program that uses it sends it: without
# this, Python prints warnings and errors on the standard error, in front of the user.
logging.getLogger(__name__).addHandler(logging.NullHandler())

# One version for the whole package: it is compiled into the native module.
__version__: str = _native_version()


def node[F: Callable[..., object]](function: F) -> F:
    """Marks the function that a `code.python` node calls. The runtime and the editor find it
    by reading the file, so the mark changes nothing when the code runs."""
    return function


__all__ = ["__version__", "node"]
