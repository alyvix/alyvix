// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! `Archive`: a test case or report archive in memory, from `alyvix-format`.

use std::collections::BTreeSet;

use alyvix_format::{Error, FORMAT_VERSION, Kind, Limits, ReportManifest, TestcaseManifest};
use pyo3::create_exception;
use pyo3::exceptions::{PyException, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use uuid::Uuid;

use crate::with_kind;

create_exception!(
    alyvix._native,
    ArchiveError,
    PyException,
    "An archive was refused, or its manifest does not match its content. `kind` says why."
);

fn archive_error(py: Python<'_>, error: Error) -> PyErr {
    let kind = match &error {
        Error::Alyvix4File => "alyvix4_file",
        Error::NotAnArchive(_) => "not_an_archive",
        Error::Unsupported(_) => "unsupported",
        Error::LimitExceeded(_) => "limit_exceeded",
        Error::PathNotAllowed(_) => "path_not_allowed",
        Error::DuplicateEntry(_) => "duplicate_entry",
        Error::SpecialFile(_) => "special_file",
        Error::Damaged { .. } => "damaged",
        Error::MissingEntry(_) => "missing_entry",
        Error::InvalidEntry { .. } => "invalid_entry",
        Error::NewerFormat { .. } => "newer_format",
        Error::HashMismatch { .. } => "hash_mismatch",
        Error::ManifestMismatch(_) => "manifest_mismatch",
        Error::NotAReport => "not_a_report",
        _ => "other",
    };
    with_kind(py, ArchiveError::new_err(error.to_string()), kind)
}

/// The entries of a test case or report archive, in memory. Reading checks the whole file;
/// the hashes are compared with the content only by `verify`.
#[pyclass(module = "alyvix._native")]
pub struct Archive(alyvix_format::Archive);

#[pymethods]
impl Archive {
    /// The largest archive file that `read` accepts, in bytes.
    #[classattr]
    #[pyo3(name = "MAX_BYTES")]
    fn max_bytes() -> u64 {
        Limits::default().max_archive_bytes
    }

    /// Read an archive file. Anything that is not exactly an Alyvix archive of a format this
    /// version knows is refused.
    #[staticmethod]
    fn read(py: Python<'_>, data: &[u8]) -> PyResult<Self> {
        py.detach(|| alyvix_format::Archive::read(data, &Limits::default()))
            .map(Self)
            .map_err(|error| archive_error(py, error))
    }

    /// A test case with a manifest and no other entry. Its identifier is new: a UUID
    /// version 7, created here once for the life of the test case.
    #[staticmethod]
    fn new_testcase(py: Python<'_>) -> PyResult<Self> {
        let mut archive = alyvix_format::Archive::new(Kind::Testcase);
        let result = archive.hashes().and_then(|hashes| {
            archive.set_testcase_manifest(&TestcaseManifest {
                format: FORMAT_VERSION,
                testcase_id: Uuid::now_v7(),
                logic_sha256: hashes.logic,
                content_sha256: hashes.content,
                required_capabilities: BTreeSet::new(),
            })
        });
        result
            .map(|()| Self(archive))
            .map_err(|error| archive_error(py, error))
    }

    /// A report of the run `run_id` of `testcase`: a copy of every entry of the test case
    /// under `testcase/`, and a manifest with the identifier and the hashes of the test case.
    /// The other required entries (`run.json`, `spans.jsonl`) are added before writing.
    #[staticmethod]
    fn new_report(py: Python<'_>, testcase: &Self, run_id: &str) -> PyResult<Self> {
        let run_id = Uuid::try_parse(run_id)
            .map_err(|_| PyValueError::new_err("the run identifier is not a UUID"))?;
        if testcase.0.kind() != Kind::Testcase {
            return Err(with_kind(
                py,
                ArchiveError::new_err("this archive is a report, not a test case"),
                "not_a_testcase",
            ));
        }
        let mut report = alyvix_format::Archive::new(Kind::Report);
        let result = testcase
            .0
            .paths()
            .filter_map(|path| Some((path, testcase.0.get(path)?)))
            .try_for_each(|(path, data)| report.insert(&format!("testcase/{path}"), data.to_vec()))
            .and_then(|()| testcase.0.testcase_manifest())
            .and_then(|manifest| {
                report.set_report_manifest(&ReportManifest {
                    format: FORMAT_VERSION,
                    run_id,
                    testcase_id: manifest.testcase_id,
                    logic_sha256: manifest.logic_sha256,
                    content_sha256: manifest.content_sha256,
                })
            });
        result
            .map(|()| Self(report))
            .map_err(|error| archive_error(py, error))
    }

    /// `"testcase"` or `"report"`.
    #[getter]
    fn kind(&self) -> &'static str {
        match self.0.kind() {
            Kind::Testcase => "testcase",
            Kind::Report => "report",
        }
    }

    /// The paths of the entries, sorted. `mimetype` is not one of them: it is the kind.
    fn paths(&self) -> Vec<&str> {
        self.0.paths().collect()
    }

    fn get<'py>(&self, py: Python<'py>, path: &str) -> Option<Bound<'py, PyBytes>> {
        self.0.get(path).map(|data| PyBytes::new(py, data))
    }

    /// Add or replace an entry. The path must be one the format knows for this kind.
    fn insert(&mut self, py: Python<'_>, path: &str, data: &[u8]) -> PyResult<()> {
        self.0
            .insert(path, data.to_vec())
            .map_err(|error| archive_error(py, error))
    }

    fn remove(&mut self, path: &str) {
        self.0.remove(path);
    }

    /// Check that the hashes of the manifest are those of the content.
    fn verify(&self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| self.0.verify())
            .map_err(|error| archive_error(py, error))
    }

    /// Write the hashes of the content into the manifest, before saving.
    fn seal(&mut self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| self.0.seal())
            .map_err(|error| archive_error(py, error))
    }

    /// The bytes of the archive file. The same content always gives the same bytes.
    fn to_bytes<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyBytes>> {
        py.detach(|| self.0.to_bytes())
            .map(|bytes| PyBytes::new(py, &bytes))
            .map_err(|error| archive_error(py, error))
    }
}
