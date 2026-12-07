# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Alyvix: web monitoring and automation with performance measures."""

import logging

from alyvix._native import version as _native_version

# The technical log of the package goes only where the program that uses it sends it: without
# this, Python prints warnings and errors on the standard error, in front of the user.
logging.getLogger(__name__).addHandler(logging.NullHandler())

# One version for the whole package: it is compiled into the native module.
__version__: str = _native_version()

__all__ = ["__version__"]
