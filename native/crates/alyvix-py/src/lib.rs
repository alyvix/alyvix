// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The single extension module of the Python package: `alyvix._native`.

use pyo3::prelude::*;

/// Native part of the Alyvix runtime.
#[pymodule]
mod _native {
    use super::*;

    /// Version of the native module, which is the version of the whole package.
    #[pyfunction]
    fn version() -> &'static str {
        env!("CARGO_PKG_VERSION")
    }
}
