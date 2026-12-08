# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""Implementations of the node types, by the id of their descriptor."""

from alyvix.flow import Implementation
from alyvix.nodes import code, data, flow, numbers, perf, text, util, vision, web


def builtin() -> dict[str, Implementation]:
    """The implementations that come with the package."""
    return {
        **code.NODES,
        **flow.NODES,
        **data.NODES,
        **numbers.NODES,
        **text.NODES,
        **util.NODES,
        **perf.NODES,
        **web.NODES,
        **vision.NODES,
    }
