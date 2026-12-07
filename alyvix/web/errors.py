# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Failures of a step in the browser. Their messages are written for the user: what the
browser library says goes to the log of the program."""

from alyvix.flow import NodeFailure, NodeTimeout


class WebFailure(NodeFailure):
    """The browser could not do a step."""


class WebTimeout(NodeTimeout):
    """A step in the browser did not finish in its time."""
