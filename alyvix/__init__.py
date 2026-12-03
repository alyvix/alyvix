# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Alyvix: web monitoring and automation with performance measures."""

from alyvix._native import version as _native_version

# One version for the whole package: it is compiled into the native module.
__version__: str = _native_version()

__all__ = ["__version__"]
