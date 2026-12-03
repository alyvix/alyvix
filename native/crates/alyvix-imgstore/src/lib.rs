// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Codec of the screenshot store (`.axs`): exact key frames and delta frames.
//!
//! The crate is also used by the Alyvix server, so it has no Python dependency.

#![forbid(unsafe_code)]
