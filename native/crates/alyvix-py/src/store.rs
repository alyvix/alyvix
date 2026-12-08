// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! `Picture`, `StoreWriter` and `Store`: the screenshot store of `alyvix-imgstore`.

use alyvix_imgstore::{Codec, Error};
use pyo3::create_exception;
use pyo3::exceptions::PyException;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::with_kind;

create_exception!(
    alyvix._native,
    StoreError,
    PyException,
    "A screenshot store was refused, or a picture could not be stored. `kind` says why."
);

fn store_error(py: Python<'_>, error: Error) -> PyErr {
    let (kind, message) = match &error {
        Error::InvalidStore(_) => ("invalid_store", error.to_string()),
        Error::NoSuchFrame(_) => ("no_such_frame", error.to_string()),
        Error::DamagedFrame { frame, .. } => (
            "damaged_frame",
            format!("frame {frame} of the screenshot store is damaged"),
        ),
        Error::InvalidPicture(_) => ("invalid_picture", error.to_string()),
        Error::Encoding(_) => ("encoding", "the picture could not be encoded".to_owned()),
        Error::SelfCheckFailed => ("self_check_failed", error.to_string()),
        _ => ("other", error.to_string()),
    };
    let raised = with_kind(py, StoreError::new_err(message), kind);
    // The reasons of a damaged frame and of an encoding failure may come from an image library:
    // they stay out of the message and go into a note, for the technical log.
    if matches!(error, Error::DamagedFrame { .. } | Error::Encoding(_)) {
        if let Err(failure) = raised.add_note(py, error.to_string()) {
            return failure;
        }
    }
    raised
}

/// A picture as RGB pixels: three bytes for each pixel, rows from top to bottom.
#[pyclass(module = "alyvix._native", frozen)]
pub struct Picture(pub(crate) alyvix_imgstore::Picture);

#[pymethods]
impl Picture {
    /// `pixels` holds `width * height * 3` bytes.
    #[new]
    fn new(py: Python<'_>, width: u32, height: u32, pixels: &[u8]) -> PyResult<Self> {
        alyvix_imgstore::Picture::new(width, height, pixels.to_vec())
            .map(Self)
            .map_err(|error| store_error(py, error))
    }

    /// A picture from a PNG file of any colour type and bit depth, such as a screenshot of a
    /// browser. The alpha channel is dropped.
    #[staticmethod]
    fn from_png(py: Python<'_>, data: &[u8]) -> PyResult<Self> {
        py.detach(|| alyvix_imgstore::Picture::from_png(data))
            .map(Self)
            .map_err(|error| store_error(py, error))
    }

    #[getter]
    fn width(&self) -> u32 {
        self.0.width()
    }

    #[getter]
    fn height(&self) -> u32 {
        self.0.height()
    }

    /// A copy of the pixels.
    #[getter]
    fn pixels<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, self.0.pixels())
    }
}

/// Builds a store, lossless WebP, from pictures given one after the other.
#[pyclass(module = "alyvix._native")]
pub struct StoreWriter(alyvix_imgstore::StoreWriter);

fn new_writer(py: Python<'_>) -> PyResult<alyvix_imgstore::StoreWriter> {
    alyvix_imgstore::StoreWriter::new(Codec::WebpLossless).map_err(|error| store_error(py, error))
}

#[pymethods]
impl StoreWriter {
    #[new]
    fn new(py: Python<'_>) -> PyResult<Self> {
        new_writer(py).map(Self)
    }

    /// Add a picture, stored exactly. Returns the index of its frame.
    fn push(&mut self, py: Python<'_>, picture: &Bound<'_, Picture>) -> PyResult<usize> {
        let picture = &picture.get().0;
        py.detach(|| self.0.push(picture))
            .map_err(|error| store_error(py, error))
    }

    /// The bytes of the store. The writer is empty again afterwards.
    fn finish<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        let writer = std::mem::replace(&mut self.0, new_writer(py)?);
        py.detach(|| writer.finish())
            .map(|bytes| PyBytes::new(py, &bytes))
            .map_err(|error| store_error(py, error))
    }
}

/// A store that was read and whose frame table follows the rules. The pictures are decoded
/// only when they are asked for.
#[pyclass(module = "alyvix._native", frozen)]
pub struct Store {
    data: Py<PyBytes>,
    frames: usize,
}

#[pymethods]
impl Store {
    /// Check the header and the frame table. The bytes are not trusted.
    #[new]
    fn new(data: Bound<'_, PyBytes>) -> PyResult<Self> {
        let frames = alyvix_imgstore::Store::open(data.as_bytes())
            .map_err(|error| store_error(data.py(), error))?
            .frames()
            .len();
        Ok(Self {
            data: data.unbind(),
            frames,
        })
    }

    /// The number of frames.
    fn __len__(&self) -> usize {
        self.frames
    }

    /// Rebuild one picture. A lossless frame is checked against its pixel hash, so what comes
    /// back is exactly what was stored.
    fn rebuild(&self, py: Python<'_>, index: usize) -> PyResult<Picture> {
        let bytes = self.data.as_bytes(py);
        // The table was checked when the store was opened; reading it again is cheap next to
        // decoding a picture.
        py.detach(|| alyvix_imgstore::Store::open(bytes)?.rebuild(index))
            .map(Picture)
            .map_err(|error| store_error(py, error))
    }
}
