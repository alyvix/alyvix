// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

use thiserror::Error;

/// Why a store was refused or a picture could not be stored.
#[derive(Debug, Error)]
#[non_exhaustive]
pub enum Error {
    /// The bytes break a rule of `alyvix/spec/imgstore.md`. The text names the rule.
    #[error("the screenshot store is not valid: {0}")]
    InvalidStore(&'static str),

    #[error("the screenshot store has no frame {0}")]
    NoSuchFrame(usize),

    #[error("frame {frame} of the screenshot store is damaged: {reason}")]
    DamagedFrame { frame: usize, reason: String },

    #[error("the picture cannot be stored: {0}")]
    InvalidPicture(&'static str),

    #[error("the picture could not be encoded: {0}")]
    Encoding(String),

    /// The bytes just written did not give back the picture. This is a defect of the codec.
    #[error("the stored picture is not equal to the picture that was given")]
    SelfCheckFailed,
}

pub type Result<T> = std::result::Result<T, Error>;
