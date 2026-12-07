# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The table of a module of node implementations."""

from collections.abc import Callable

from alyvix.flow import Implementation


class Registry(dict[str, Implementation]):
    """Implementations by node type id, filled with the `node` decorator."""

    def node(self, type_id: str) -> Callable[[Implementation], Implementation]:
        def add(run: Implementation) -> Implementation:
            if type_id in self:
                raise ValueError(f"the node type {type_id} has two implementations")
            self[type_id] = run
            return run

        return add
