# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Failures of a vision step. Their messages are written for the user: what the native engine
says goes to the log of the program."""

from alyvix.flow import NodeFailure, NodeTimeout


class VisionFailure(NodeFailure):
    """A picture could not be searched, or the search cannot be made as it is asked."""


class VisionNotFound(NodeTimeout):
    """What a vision step looks for was not on the page within its time."""
