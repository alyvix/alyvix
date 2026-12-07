# SPDX-FileCopyrightText: 2026 Alan Pipitone
# SPDX-License-Identifier: GPL-3.0-or-later

"""The browser: the session of a run, its actions and their failures. This is the only
package that imports the browser library."""

from alyvix.web.errors import WebFailure, WebTimeout
from alyvix.web.session import DEFAULT_TIMEOUT_MS, BrowserSettings, Timing, WebSession

__all__ = [
    "DEFAULT_TIMEOUT_MS",
    "BrowserSettings",
    "Timing",
    "WebFailure",
    "WebSession",
    "WebTimeout",
]
