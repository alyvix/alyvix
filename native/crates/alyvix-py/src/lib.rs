// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The single extension module of the Python package: `alyvix._native`.
//!
//! It gives Python the archive reader and writer (`alyvix-format`), the screenshot store
//! (`alyvix-imgstore`), the vision (`alyvix-vision`) and the syntax tree of a TypeScript or
//! JavaScript script (`syntax`). The long calls release the GIL. An
//! error of a crate becomes `ArchiveError`, `StoreError` or `VisionError` with a `kind`: a
//! stable name that a caller can test, while the message is written for people (for the
//! vision: for the technical log).

#![forbid(unsafe_code)]

mod archive;
mod store;
mod syntax;
mod vision;

use pyo3::intern;
use pyo3::prelude::*;

/// Give `error` its `kind` attribute.
fn with_kind(py: Python<'_>, error: PyErr, kind: &'static str) -> PyErr {
    match error.value(py).setattr(intern!(py, "kind"), kind) {
        Ok(()) => error,
        Err(failure) => failure,
    }
}

/// Native part of the Alyvix runtime.
#[pymodule]
mod _native {
    use pyo3::prelude::*;

    #[pymodule_export]
    use crate::archive::{Archive, ArchiveError};
    #[pymodule_export]
    use crate::store::{Picture, Store, StoreError, StoreWriter};
    #[pymodule_export]
    use crate::syntax::parse_script;
    #[pymodule_export]
    use crate::vision::{
        ImageSearch, Language, RectangleSearch, Region, Screenshot, Template, VisionError, Word,
        auto_contour, find_object, read_words,
    };

    /// The newest archive format this version reads, and the one it writes.
    #[pymodule_export]
    const FORMAT_VERSION: u32 = alyvix_format::FORMAT_VERSION;

    /// Version of the native module, which is the version of the whole package.
    #[pyfunction]
    fn version() -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    /// A new identifier of the kind the format uses (a run, a test case): a UUID version 7,
    /// lowercase with hyphens.
    #[pyfunction]
    fn new_id() -> String {
        uuid::Uuid::now_v7().to_string()
    }
}
