// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

use thiserror::Error;

/// Why an archive was refused. The messages are written for the user of the file.
#[derive(Debug, Error)]
#[non_exhaustive]
pub enum Error {
    #[error(
        "this file is a test case of Alyvix 3, which this version of Alyvix cannot open: the file still runs with Alyvix 3"
    )]
    Alyvix3File,

    #[error("this file is not an Alyvix archive: {0}")]
    NotAnArchive(&'static str),

    #[error("the archive uses a ZIP feature that Alyvix does not accept: {0}")]
    Unsupported(&'static str),

    #[error("the archive is over a limit: {0}")]
    LimitExceeded(&'static str),

    #[error("the entry name {0:?} is not allowed in this kind of archive")]
    PathNotAllowed(String),

    #[error("the entry {0:?} is in the archive more than once")]
    DuplicateEntry(String),

    #[error("the entry {0:?} is a link, a folder or a special file")]
    SpecialFile(String),

    #[error("the entry {path:?} is damaged: {reason}")]
    Damaged { path: String, reason: &'static str },

    #[error("the entry {0:?} is missing")]
    MissingEntry(String),

    #[error("the entry {path:?} cannot be read: {message}")]
    InvalidEntry { path: String, message: String },

    #[error(
        "the archive has format {found} and this program reads up to format {supported}: \
         a newer version of Alyvix is needed"
    )]
    NewerFormat { found: u32, supported: u32 },

    #[error("{name} in the manifest is {stored}, but the content gives {computed}")]
    HashMismatch {
        name: &'static str,
        stored: String,
        computed: String,
    },

    #[error("the manifest of the report and the manifest of its test case differ in {0}")]
    ManifestMismatch(&'static str),

    #[error("this archive is a test case, not a report")]
    NotAReport,
}

pub type Result<T> = std::result::Result<T, Error>;
