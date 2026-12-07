// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Reader and writer of the `.alyvix` test case archive and of the report archive.
//!
//! The rules are in `alyvix/spec/archive.md`. In short: [`Archive::read`] refuses everything that is
//! not exactly an Alyvix archive, [`Archive::to_bytes`] gives the same bytes for the same
//! content, and [`Archive::hashes`] gives the two hashes that identify a test case.
//!
//! The crate does no file or network access: it works on bytes in memory. It is also used by
//! the Alyvix server, so it has no Python dependency.

#![forbid(unsafe_code)]

mod container;
mod error;
mod hash;
mod manifest;
mod paths;
#[cfg(test)]
mod tests;

use std::collections::BTreeMap;

pub use error::{Error, Result};
pub use hash::{Hashes, Sha256Digest};
pub use manifest::{Capability, FORMAT_VERSION, ReportManifest, TestcaseManifest};
use paths::{MANIFEST, MIMETYPE, REPORT_TESTCASE};

/// The two kinds of archive. The `mimetype` entry says which one a file is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Testcase,
    Report,
}

impl Kind {
    /// The content of the `mimetype` entry.
    pub const fn media_type(self) -> &'static str {
        match self {
            Kind::Testcase => "application/vnd.alyvix.testcase+zip",
            Kind::Report => "application/vnd.alyvix.report+zip",
        }
    }

    /// Where the entries of the test case are: at the top, or in the copy a report keeps.
    const fn testcase_prefix(self) -> &'static str {
        match self {
            Kind::Testcase => "",
            Kind::Report => REPORT_TESTCASE,
        }
    }
}

/// What a file is, from its first bytes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Detected {
    Archive(Kind),
    /// A test case of Alyvix 4: one JSON document.
    Alyvix4,
    Unknown,
}

/// Tell what a file is from its first 100 bytes, without reading the rest.
///
/// [`Archive::read`] checks the whole file; this answer is only a quick look.
pub fn detect(head: &[u8]) -> Detected {
    let text = head.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(head);
    if text.iter().find(|byte| !byte.is_ascii_whitespace()) == Some(&b'{') {
        return Detected::Alyvix4;
    }
    // The first local header of the ZIP file: stored, named "mimetype". The name is at byte 30
    // and the content follows the name and the extra field, whose size is at byte 28.
    let is_stored_mimetype = head.starts_with(b"PK\x03\x04")
        && head.get(8..10) == Some(&[0, 0])
        && head.get(26..28) == Some(&[8, 0])
        && head.get(30..38) == Some(MIMETYPE.as_bytes());
    let content = head
        .get(28..30)
        .map(|size| 38 + usize::from(u16::from_le_bytes([size[0], size[1]])))
        .and_then(|start| head.get(start..));
    match content {
        Some(content) if is_stored_mimetype => [Kind::Testcase, Kind::Report]
            .into_iter()
            .find(|kind| content.starts_with(kind.media_type().as_bytes()))
            .map_or(Detected::Unknown, Detected::Archive),
        _ => Detected::Unknown,
    }
}

/// How large an archive may be. Everything is checked before memory is used for it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Limits {
    /// Size of the archive file itself.
    pub max_archive_bytes: u64,
    pub max_entries: usize,
    /// Unpacked size of one entry.
    pub max_entry_bytes: u64,
    /// Unpacked size of all entries together.
    pub max_total_bytes: u64,
}

impl Default for Limits {
    fn default() -> Self {
        const MIB: u64 = 1024 * 1024;
        Self {
            max_archive_bytes: 256 * MIB,
            max_entries: 4096,
            max_entry_bytes: 256 * MIB,
            max_total_bytes: 512 * MIB,
        }
    }
}

/// The content of a test case archive or of a report archive, in memory.
///
/// The `mimetype` entry is not among the entries: it is the [`Kind`].
// shortcut: the whole archive is in memory, up to the limits; give entries as streams when
// reports with long videos make this too heavy.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Archive {
    kind: Kind,
    entries: BTreeMap<String, Vec<u8>>,
}

impl Archive {
    /// An archive with no entry. It can be written only when it has its required entries.
    pub fn new(kind: Kind) -> Self {
        Self {
            kind,
            entries: BTreeMap::new(),
        }
    }

    /// Read an archive file. The bytes are not trusted: anything that is not exactly an Alyvix
    /// archive of a format this version knows is refused.
    ///
    /// The hashes of the manifest are not compared with the content here: see [`Self::verify`].
    pub fn read(bytes: &[u8], limits: &Limits) -> Result<Self> {
        const FIRST_ENTRY: &str =
            "the first entry must be \"mimetype\", not compressed, with an Alyvix media type";
        let kind = match detect(bytes) {
            Detected::Archive(kind) => kind,
            Detected::Alyvix4 => return Err(Error::Alyvix4File),
            Detected::Unknown => return Err(Error::NotAnArchive(FIRST_ENTRY)),
        };
        let mut unpacked = container::read(bytes, limits)?.into_iter();
        let media_type = kind.media_type().as_bytes();
        if !unpacked
            .next()
            .is_some_and(|first| first.name == MIMETYPE && first.stored && first.data == media_type)
        {
            return Err(Error::NotAnArchive(FIRST_ENTRY));
        }
        let archive = Self {
            kind,
            entries: unpacked.map(|entry| (entry.name, entry.data)).collect(),
        };
        archive.check()?;
        Ok(archive)
    }

    /// Write the archive. The same content always gives the same bytes.
    pub fn to_bytes(&self) -> Result<Vec<u8>> {
        self.check()?;
        let entry = |name, data, compress| container::Entry {
            name,
            data,
            compress,
        };
        let mut entries = vec![entry(MIMETYPE, self.kind.media_type().as_bytes(), false)];
        entries.extend(self.get(MANIFEST).map(|data| entry(MANIFEST, data, true)));
        entries.extend(
            self.entries
                .iter()
                .filter(|(path, _)| path.as_str() != MANIFEST)
                .map(|(path, data)| entry(path, data, !is_already_packed(path))),
        );
        container::write(&entries)
    }

    pub fn kind(&self) -> Kind {
        self.kind
    }

    /// The paths of the entries, sorted.
    pub fn paths(&self) -> impl Iterator<Item = &str> {
        self.entries.keys().map(String::as_str)
    }

    pub fn get(&self, path: &str) -> Option<&[u8]> {
        self.entries.get(path).map(Vec::as_slice)
    }

    /// Add or replace an entry. The path must be one the format knows for this kind of archive.
    pub fn insert(&mut self, path: &str, data: Vec<u8>) -> Result<()> {
        if path == MIMETYPE || !paths::is_allowed(self.kind, path) {
            return Err(Error::PathNotAllowed(path.to_owned()));
        }
        self.entries.insert(path.to_owned(), data);
        Ok(())
    }

    pub fn remove(&mut self, path: &str) -> Option<Vec<u8>> {
        self.entries.remove(path)
    }

    /// The manifest of the test case: of the archive itself, or of the copy inside a report.
    pub fn testcase_manifest(&self) -> Result<TestcaseManifest> {
        let path = format!("{}{MANIFEST}", self.kind.testcase_prefix());
        manifest::parse(&path, self.required(&path)?)
    }

    pub fn set_testcase_manifest(&mut self, manifest: &TestcaseManifest) -> Result<()> {
        let path = format!("{}{MANIFEST}", self.kind.testcase_prefix());
        let data = manifest::to_bytes(&path, manifest)?;
        self.entries.insert(path, data);
        Ok(())
    }

    /// The manifest of a report archive.
    pub fn report_manifest(&self) -> Result<ReportManifest> {
        self.expect_report()?;
        manifest::parse(MANIFEST, self.required(MANIFEST)?)
    }

    pub fn set_report_manifest(&mut self, manifest: &ReportManifest) -> Result<()> {
        self.expect_report()?;
        let data = manifest::to_bytes(MANIFEST, manifest)?;
        self.entries.insert(MANIFEST.to_owned(), data);
        Ok(())
    }

    /// The two hashes of the test case, computed from the content.
    pub fn hashes(&self) -> Result<Hashes> {
        let prefix = self.kind.testcase_prefix();
        // The paths inside the test case keep the order of the full paths.
        hash::hashes(
            self.entries
                .iter()
                .filter_map(|(path, data)| Some((path.strip_prefix(prefix)?, data.as_slice()))),
        )
    }

    /// Check that the manifest tells the truth about the content: the hashes are those of
    /// [`Self::hashes`], and in a report the two manifests name the same test case.
    pub fn verify(&self) -> Result<()> {
        let computed = self.hashes()?;
        let testcase = self.testcase_manifest()?;
        let same_hash = |name, stored: Sha256Digest, computed: Sha256Digest| {
            if stored == computed {
                Ok(())
            } else {
                Err(Error::HashMismatch {
                    name,
                    stored: stored.to_string(),
                    computed: computed.to_string(),
                })
            }
        };
        same_hash("logic_sha256", testcase.logic_sha256, computed.logic)?;
        same_hash("content_sha256", testcase.content_sha256, computed.content)?;
        if self.kind == Kind::Report {
            let report = self.report_manifest()?;
            for (name, same) in [
                ("testcase_id", report.testcase_id == testcase.testcase_id),
                ("logic_sha256", report.logic_sha256 == testcase.logic_sha256),
                (
                    "content_sha256",
                    report.content_sha256 == testcase.content_sha256,
                ),
            ] {
                if !same {
                    return Err(Error::ManifestMismatch(name));
                }
            }
        }
        Ok(())
    }

    /// Write the hashes of the content into the manifest. To call before saving a changed
    /// archive. In a report, the manifest of the report takes the identifier and the hashes of
    /// its test case.
    pub fn seal(&mut self) -> Result<()> {
        let hashes = self.hashes()?;
        let mut testcase = self.testcase_manifest()?;
        testcase.logic_sha256 = hashes.logic;
        testcase.content_sha256 = hashes.content;
        self.set_testcase_manifest(&testcase)?;
        if self.kind == Kind::Report {
            let mut report = self.report_manifest()?;
            report.testcase_id = testcase.testcase_id;
            report.logic_sha256 = hashes.logic;
            report.content_sha256 = hashes.content;
            self.set_report_manifest(&report)?;
        }
        Ok(())
    }

    /// What must hold for an archive that is read and for one that is written.
    fn check(&self) -> Result<()> {
        // The manifests first: for a file of a newer format the user must read which version
        // is needed, not the name of an entry this version does not know.
        if self.kind == Kind::Report {
            self.report_manifest()?;
        }
        self.testcase_manifest()?;
        if let Some(path) = self
            .paths()
            .find(|path| !paths::is_allowed(self.kind, path))
        {
            return Err(Error::PathNotAllowed(path.to_owned()));
        }
        paths::required(self.kind)
            .iter()
            .try_for_each(|path| self.required(path).map(drop))
    }

    fn required(&self, path: &str) -> Result<&[u8]> {
        self.get(path)
            .ok_or_else(|| Error::MissingEntry(path.to_owned()))
    }

    fn expect_report(&self) -> Result<()> {
        match self.kind {
            Kind::Report => Ok(()),
            Kind::Testcase => Err(Error::NotAReport),
        }
    }
}

/// Entries that are compressed already are stored as they are.
fn is_already_packed(path: &str) -> bool {
    [".axs", ".png", ".webm", ".zip"]
        .iter()
        .any(|extension| path.ends_with(extension))
}
