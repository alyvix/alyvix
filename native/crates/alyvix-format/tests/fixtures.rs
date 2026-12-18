// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The fixtures of `alyvix/spec/fixtures` as archives: their manifests hold the true hashes, and the
//! archive written from each folder is, byte for byte, the file kept in `fixtures/archives`.
//!
//! After a wanted change of a fixture or of the writer, run the tests once with the
//! environment variable `ALYVIX_UPDATE_FIXTURES=1`: the manifests and the archive files are
//! written again. Look at the difference before committing it.
//!
//! `fixtures/golden.json` says what every reader of the format must find in the archives. The
//! Python tests write it from the Python readers, so the crate is compared with them here.

use std::fs;
use std::path::{Path, PathBuf};

use alyvix_format::{Archive, Detected, Kind, Limits, ReportManifest, TestcaseManifest, detect};
use serde_json::Value;

const GOLDEN_OUT_OF_DATE: &str = "golden.json and the crate disagree; after a wanted change, \
    write it again with `ALYVIX_UPDATE_FIXTURES=1 python -m pytest tests/test_spec_golden.py`";

/// Kind, folder with the content, archive file.
const FIXTURES: &[(Kind, &str, &str)] = &[
    (
        Kind::Testcase,
        "testcases/minimal",
        "archives/minimal.alyvix",
    ),
    (
        Kind::Testcase,
        "testcases/portal_login",
        "archives/portal_login.alyvix",
    ),
    (
        Kind::Report,
        "reports/portal_login_timeout",
        "archives/portal_login_timeout.report.alyvix",
    ),
];

fn fixtures() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../alyvix/spec/fixtures")
}

fn files_below(folder: &Path, prefix: &str, found: &mut Vec<(String, Vec<u8>)>) {
    for entry in fs::read_dir(folder).unwrap() {
        let entry = entry.unwrap();
        let path = format!("{prefix}{}", entry.file_name().to_str().unwrap());
        if entry.file_type().unwrap().is_dir() {
            files_below(&entry.path(), &format!("{path}/"), found);
        } else {
            found.push((path, fs::read(entry.path()).unwrap()));
        }
    }
}

/// The archive that a fixture folder describes.
fn load(kind: Kind, folder: &str) -> Archive {
    let mut files = Vec::new();
    files_below(&fixtures().join(folder), "", &mut files);
    let mut archive = Archive::new(kind);
    for (path, data) in files {
        if path == "mimetype" {
            assert_eq!(data, kind.media_type().as_bytes(), "{folder}");
        } else {
            archive
                .insert(&path, data)
                .unwrap_or_else(|err| panic!("{folder}: {err}"));
        }
    }
    archive
}

#[test]
fn every_fixture_has_true_hashes_and_gives_the_same_bytes_again() {
    let update = std::env::var_os("ALYVIX_UPDATE_FIXTURES").is_some();
    for &(kind, folder, file) in FIXTURES {
        let mut archive = load(kind, folder);
        let file = fixtures().join(file);
        if update {
            archive.seal().unwrap();
            for path in ["manifest.json", "testcase/manifest.json"] {
                if let Some(manifest) = archive.get(path) {
                    fs::write(fixtures().join(folder).join(path), manifest).unwrap();
                }
            }
            fs::write(&file, archive.to_bytes().unwrap()).unwrap();
        }
        archive
            .verify()
            .unwrap_or_else(|err| panic!("{folder}: {err}"));

        let bytes = archive.to_bytes().unwrap();
        assert_eq!(detect(&bytes[..100]), Detected::Archive(kind), "{folder}");
        let read = Archive::read(&bytes, &Limits::default()).unwrap();
        assert_eq!(read, archive, "{folder}");
        assert_eq!(read.to_bytes().unwrap(), bytes, "{folder}");
        assert!(
            fs::read(&file).unwrap() == bytes,
            "{folder}: the writer no longer gives the bytes of {}",
            file.display()
        );
    }
}

#[test]
fn every_archive_gives_what_the_golden_file_says() {
    let golden: Value =
        serde_json::from_slice(&fs::read(fixtures().join("golden.json")).unwrap()).unwrap();
    let archives = golden["archives"].as_object().unwrap();
    assert!(!archives.is_empty(), "golden.json names no archive");
    for (name, expected) in archives {
        let bytes = fs::read(fixtures().join("archives").join(name)).unwrap();
        let archive =
            Archive::read(&bytes, &Limits::default()).unwrap_or_else(|err| panic!("{name}: {err}"));
        let kind = match archive.kind() {
            Kind::Testcase => "testcase",
            Kind::Report => "report",
        };
        assert_eq!(expected["kind"], kind, "{name}: {GOLDEN_OUT_OF_DATE}");
        assert_eq!(
            expected["entries"],
            Value::from(archive.paths().collect::<Vec<_>>()),
            "{name}: {GOLDEN_OUT_OF_DATE}"
        );

        let manifest: TestcaseManifest =
            serde_json::from_value(expected["testcase_manifest"].clone()).unwrap();
        assert_eq!(
            archive.testcase_manifest().unwrap(),
            manifest,
            "{name}: {GOLDEN_OUT_OF_DATE}"
        );
        let hashes = archive.hashes().unwrap();
        assert_eq!(
            (hashes.logic, hashes.content),
            (manifest.logic_sha256, manifest.content_sha256),
            "{name}: {GOLDEN_OUT_OF_DATE}"
        );

        let report = expected
            .get("report_manifest")
            .map(|value| serde_json::from_value::<ReportManifest>(value.clone()).unwrap());
        assert_eq!(
            archive.report_manifest().ok(),
            report,
            "{name}: {GOLDEN_OUT_OF_DATE}"
        );
    }
}

#[test]
fn the_report_fixture_holds_the_test_case_it_ran() {
    let testcase = load(Kind::Testcase, "testcases/portal_login");
    let report = load(Kind::Report, "reports/portal_login_timeout");
    let copied: Vec<&str> = report
        .paths()
        .filter_map(|path| path.strip_prefix("testcase/"))
        .collect();
    assert_eq!(copied, testcase.paths().collect::<Vec<_>>());
    for path in copied {
        assert!(
            report.get(&format!("testcase/{path}")) == testcase.get(path),
            "{path}"
        );
    }
}
