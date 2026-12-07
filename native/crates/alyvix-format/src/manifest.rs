// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! `manifest.json`, as `alyvix/spec/schemas/manifest.schema.json` describes it.

use std::collections::BTreeSet;

use serde::de::{DeserializeOwned, Error as _};
use serde::{Deserialize, Deserializer, Serialize};
use uuid::Uuid;

use crate::error::{Error, Result};
use crate::hash::Sha256Digest;

/// The newest format this crate reads and the one it writes.
pub const FORMAT_VERSION: u32 = 1;

/// What a node needs from the host that runs it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Capability {
    Browser,
    Desktop,
    Network,
    Filesystem,
}

/// `manifest.json` of a test case archive.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TestcaseManifest {
    pub format: u32,
    /// Created once; a copy of the file keeps it.
    #[serde(deserialize_with = "canonical_uuid")]
    pub testcase_id: Uuid,
    pub logic_sha256: Sha256Digest,
    pub content_sha256: Sha256Digest,
    pub required_capabilities: BTreeSet<Capability>,
}

/// `manifest.json` of a report archive. The hashes are those of the test case inside it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReportManifest {
    pub format: u32,
    #[serde(deserialize_with = "canonical_uuid")]
    pub run_id: Uuid,
    #[serde(deserialize_with = "canonical_uuid")]
    pub testcase_id: Uuid,
    pub logic_sha256: Sha256Digest,
    pub content_sha256: Sha256Digest,
}

/// The schema knows one way to write an identifier; the other ways the parser takes are refused.
fn canonical_uuid<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> std::result::Result<Uuid, D::Error> {
    let text = String::deserialize(deserializer)?;
    Uuid::try_parse(&text)
        .ok()
        .filter(|id| id.as_hyphenated().to_string() == text)
        .ok_or_else(|| D::Error::custom("an identifier is a lowercase UUID with hyphens"))
}

/// Only the member every version of a manifest has.
#[derive(Deserialize)]
struct FormatOnly {
    format: u32,
}

/// Read a manifest. The format number is looked at first, so that a file of a newer format
/// gives the message that names the version, not a complaint about a member this version does
/// not know.
pub(crate) fn parse<M: DeserializeOwned>(path: &str, data: &[u8]) -> Result<M> {
    let invalid = |err: serde_json::Error| Error::InvalidEntry {
        path: path.to_owned(),
        message: err.to_string(),
    };
    let format = serde_json::from_slice::<FormatOnly>(data)
        .map_err(invalid)?
        .format;
    if format > FORMAT_VERSION {
        return Err(Error::NewerFormat {
            found: format,
            supported: FORMAT_VERSION,
        });
    }
    if format == 0 {
        return Err(Error::InvalidEntry {
            path: path.to_owned(),
            message: "the format number starts from 1".to_owned(),
        });
    }
    serde_json::from_slice(data).map_err(invalid)
}

/// A manifest as it is written into an archive: indented, with a line end.
pub(crate) fn to_bytes<M: Serialize>(path: &str, manifest: &M) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec_pretty(manifest).map_err(|err| Error::InvalidEntry {
        path: path.to_owned(),
        message: err.to_string(),
    })?;
    bytes.push(b'\n');
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    const ZEROS: &str = "0000000000000000000000000000000000000000000000000000000000000000";

    const MANIFEST_PATH: &str = "manifest.json";
    const ID: &str = "019ae5c2-7b3a-7c1e-9f4d-3a5b6c7d8e01";

    /// `tail` is what follows the hashes: the capabilities and anything after them.
    fn testcase_manifest(format: &str, id: &str, tail: &str) -> Result<TestcaseManifest> {
        let text = format!(
            "{{\"format\": {format}, \"testcase_id\": \"{id}\", \"logic_sha256\": \"{ZEROS}\", \
             \"content_sha256\": \"{ZEROS}\", {tail}}}"
        );
        parse(MANIFEST_PATH, text.as_bytes())
    }

    const CAPABILITIES: &str = "\"required_capabilities\": [\"network\", \"browser\"]";

    #[test]
    fn a_manifest_is_read_and_written_back() {
        let manifest = testcase_manifest("1", ID, CAPABILITIES).unwrap();
        assert_eq!(manifest.testcase_id.to_string(), ID);
        let capabilities: Vec<_> = manifest.required_capabilities.iter().copied().collect();
        assert_eq!(capabilities, [Capability::Browser, Capability::Network]);
        let written = to_bytes(MANIFEST_PATH, &manifest).unwrap();
        assert!(written.ends_with(b"]\n}\n"));
        assert_eq!(
            parse::<TestcaseManifest>(MANIFEST_PATH, &written).unwrap(),
            manifest
        );
    }

    #[test]
    fn a_newer_format_is_refused_with_its_number() {
        // The unknown member would be an error by itself: the format number is read before.
        let tail = format!("{CAPABILITIES}, \"added_in_format_2\": true");
        let err = testcase_manifest("2", ID, &tail).unwrap_err();
        assert!(
            matches!(
                err,
                Error::NewerFormat {
                    found: 2,
                    supported: 1
                }
            ),
            "{err}"
        );
        assert!(err.to_string().contains("format 2"));
    }

    #[test]
    fn a_manifest_that_breaks_the_schema_is_refused() {
        let unknown_member = format!("{CAPABILITIES}, \"name\": \"not a member\"");
        for (format, id, tail) in [
            ("0", ID, CAPABILITIES),
            ("1", "019AE5C2-7B3A-7C1E-9F4D-3A5B6C7D8E01", CAPABILITIES),
            ("1", "019ae5c27b3a7c1e9f4d3a5b6c7d8e01", CAPABILITIES),
            ("1", ID, unknown_member.as_str()),
            ("1", ID, "\"required_capabilities\": [\"teleport\"]"),
            ("1", ID, "\"required_capabilities\": \"browser\""),
        ] {
            let err = testcase_manifest(format, id, tail).unwrap_err();
            assert!(
                matches!(err, Error::InvalidEntry { .. }),
                "{format} {id} {tail}: {err}"
            );
        }
    }
}
