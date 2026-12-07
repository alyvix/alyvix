// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Archives that must be refused. They are built with the container writer, which accepts any
//! name, or by changing single bytes of a valid archive.

use uuid::Uuid;

use crate::container::{self, Entry};
use crate::{Archive, Detected, Error, Kind, Limits, ReportManifest, Result, Sha256Digest, detect};

const ZEROS: &str = "0000000000000000000000000000000000000000000000000000000000000000";
const TESTCASE_ID: &str = "019ae5c2-7b3a-7c1e-9f4d-3a5b6c7d8e01";
const TESTCASE_MEDIA_TYPE: &[u8] = b"application/vnd.alyvix.testcase+zip";
const CODE: &str = "code/n1.py";

fn manifest(format: u32) -> Vec<u8> {
    format!(
        "{{\"format\": {format}, \"testcase_id\": \"{TESTCASE_ID}\", \"logic_sha256\": \
         \"{ZEROS}\", \"content_sha256\": \"{ZEROS}\", \"required_capabilities\": []}}"
    )
    .into_bytes()
}

/// A ZIP file with these entries, in this order, whatever their names are.
fn zip(entries: &[(&str, &[u8], bool)]) -> Vec<u8> {
    let entries: Vec<Entry> = entries
        .iter()
        .map(|&(name, data, compress)| Entry {
            name,
            data,
            compress,
        })
        .collect();
    container::write(&entries).unwrap()
}

/// A test case archive: the `mimetype` entry, a manifest, then `more`.
fn testcase_with(more: &[(&str, &[u8])]) -> Vec<u8> {
    let manifest = manifest(1);
    let mut entries = vec![
        ("mimetype", TESTCASE_MEDIA_TYPE, false),
        ("manifest.json", manifest.as_slice(), true),
    ];
    entries.extend(more.iter().map(|&(name, data)| (name, data, true)));
    zip(&entries)
}

fn valid() -> Vec<u8> {
    testcase_with(&[
        (CODE, b"total = 1 + 2\n"),
        ("testcase.json", b"{\"format\": 1}"),
    ])
}

fn read(bytes: &[u8]) -> Result<Archive> {
    Archive::read(bytes, &Limits::default())
}

/// Where the central header of an entry starts.
fn central_header(bytes: &[u8], name: &str) -> usize {
    (0..bytes.len())
        .find(|&at| {
            bytes[at..].starts_with(b"PK\x01\x02")
                && bytes[at + 46..].starts_with(name.as_bytes())
                && usize::from(bytes[at + 28]) == name.len()
        })
        .unwrap()
}

fn local_header(bytes: &[u8], name: &str) -> usize {
    let at = central_header(bytes, name) + 42;
    u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]]) as usize
}

#[test]
fn a_valid_archive_is_read_and_written_back_with_the_same_bytes() {
    let bytes = valid();
    assert_eq!(detect(&bytes[..100]), Detected::Archive(Kind::Testcase));
    let archive = read(&bytes).unwrap();
    assert_eq!(archive.kind(), Kind::Testcase);
    assert_eq!(
        archive.paths().collect::<Vec<_>>(),
        ["code/n1.py", "manifest.json", "testcase.json"]
    );
    assert_eq!(archive.get(CODE), Some(b"total = 1 + 2\n".as_slice()));
    assert_eq!(archive.to_bytes().unwrap(), bytes);
}

#[test]
fn names_that_leave_the_archive_or_are_not_known_are_refused() {
    for name in [
        "../evil.py",
        "code/../../evil.py",
        "/etc/passwd",
        "C:/evil.py",
        "code\\evil.py",
        "assets/files/folder/file",
        "notes.txt",
        "LAYOUT.JSON",
    ] {
        let bytes = testcase_with(&[(name, b"x"), ("testcase.json", b"{}")]);
        assert!(
            matches!(read(&bytes), Err(Error::PathNotAllowed(found)) if found == name),
            "{name}"
        );
    }
}

#[test]
fn a_name_in_an_old_code_page_is_refused() {
    let mut bytes = testcase_with(&[("assets/files/caff\u{e9}", b"x"), ("testcase.json", b"{}")]);
    assert!(read(&bytes).is_ok());
    // Without the UTF-8 flag every program reads the name in its own code page.
    let at = central_header(&bytes, "assets/files/caff\u{e9}");
    bytes[at + 9] &= !0x08;
    assert!(matches!(read(&bytes), Err(Error::PathNotAllowed(_))));
}

#[test]
fn links_folders_and_special_files_are_refused() {
    let with_attributes = |host: u8, attributes: u32| {
        let mut bytes = valid();
        let at = central_header(&bytes, CODE);
        bytes[at + 5] = host;
        bytes[at + 38..at + 42].copy_from_slice(&attributes.to_le_bytes());
        read(&bytes)
    };
    const UNIX: u8 = 3;
    assert!(with_attributes(UNIX, 0o100_644 << 16).is_ok());
    for (host, attributes) in [
        (UNIX, 0o120_777 << 16), // symbolic link
        (UNIX, 0o040_755 << 16), // folder
        (UNIX, 0o010_644 << 16), // named pipe
        (0, 0x10),               // folder, as DOS and Windows mark it
    ] {
        let result = with_attributes(host, attributes);
        assert!(
            matches!(result, Err(Error::SpecialFile(name)) if name == CODE),
            "{attributes:o}"
        );
    }
    // A folder as most ZIP programs write it: an empty entry whose name ends with a slash.
    let folder = testcase_with(&[("code/", b""), ("testcase.json", b"{}")]);
    assert!(matches!(read(&folder), Err(Error::SpecialFile(name)) if name == "code/"));
}

#[test]
fn sizes_over_the_limits_are_refused() {
    let zeros = vec![0; 1024 * 1024];
    let bytes = testcase_with(&[("assets/files/zeros.bin", &zeros), ("testcase.json", b"{}")]);
    assert!(bytes.len() < 4096, "a megabyte of zeros is a small file");
    assert!(read(&bytes).is_ok());

    let limits = |change: fn(&mut Limits)| {
        let mut limits = Limits::default();
        change(&mut limits);
        Archive::read(&bytes, &limits)
    };
    for result in [
        limits(|l| l.max_archive_bytes = 1000),
        limits(|l| l.max_entries = 3),
        limits(|l| l.max_entry_bytes = 1024 * 1024 - 1),
        limits(|l| l.max_total_bytes = 1024 * 1024),
    ] {
        assert!(matches!(result, Err(Error::LimitExceeded(_))), "{result:?}");
    }
}

#[test]
fn an_entry_that_unpacks_to_more_than_it_declares_is_refused() {
    let zeros = vec![0; 1024 * 1024];
    let name = "assets/files/zeros.bin";
    let mut bytes = testcase_with(&[(name, &zeros), ("testcase.json", b"{}")]);
    let (central, local) = (central_header(&bytes, name), local_header(&bytes, name));
    bytes[central + 24..central + 28].copy_from_slice(&10u32.to_le_bytes());
    bytes[local + 22..local + 26].copy_from_slice(&10u32.to_le_bytes());
    // The declared sizes pass these limits; the megabyte that really comes out would not.
    let limits = Limits {
        max_entry_bytes: 1000,
        max_total_bytes: 2000,
        ..Limits::default()
    };
    let result = Archive::read(&bytes, &limits);
    assert!(
        matches!(&result, Err(Error::Damaged { path, .. }) if path == name),
        "{result:?}"
    );
}

#[test]
fn entries_that_share_bytes_are_refused() {
    let mut bytes = valid();
    let shared = local_header(&bytes, CODE) as u32;
    let at = central_header(&bytes, "testcase.json");
    bytes[at + 42..at + 46].copy_from_slice(&shared.to_le_bytes());
    assert!(matches!(read(&bytes), Err(Error::NotAnArchive(_))));
}

#[test]
fn the_two_headers_of_an_entry_must_agree() {
    let mut bytes = valid();
    let name_start = local_header(&bytes, CODE) + 30;
    bytes[name_start + 5] = b'x';
    assert!(matches!(read(&bytes), Err(Error::Damaged { path, .. }) if path == CODE));
}

#[test]
fn a_wrong_checksum_is_refused() {
    let mut bytes = valid();
    let at = central_header(&bytes, CODE);
    bytes[at + 16] ^= 1;
    assert!(matches!(read(&bytes), Err(Error::Damaged { path, .. }) if path == CODE));
}

#[test]
fn a_name_that_is_there_twice_is_refused() {
    for (first, second) in [(CODE, CODE), ("code/N1.py", CODE)] {
        let bytes = testcase_with(&[(first, b"a"), (second, b"b"), ("testcase.json", b"{}")]);
        assert!(
            matches!(read(&bytes), Err(Error::DuplicateEntry(_))),
            "{first}"
        );
    }
}

#[test]
fn encryption_other_compressions_and_zip64_are_refused() {
    let changed = |change: fn(&mut Vec<u8>)| {
        let mut bytes = valid();
        change(&mut bytes);
        read(&bytes)
    };
    for result in [
        changed(|bytes| {
            let at = central_header(bytes, CODE);
            bytes[at + 8] |= 1; // encrypted
        }),
        changed(|bytes| {
            let at = central_header(bytes, CODE);
            bytes[at + 10] = 12; // bzip2
        }),
        changed(|bytes| {
            let end = bytes.len() - 22;
            bytes[end + 8..end + 12].fill(0xff); // the entry counts that mean "see ZIP64"
        }),
    ] {
        assert!(matches!(result, Err(Error::Unsupported(_))), "{result:?}");
    }
}

#[test]
fn the_first_entry_must_be_the_stored_mimetype() {
    let manifest = manifest(1);
    let rest: [(&str, &[u8], bool); 2] = [
        ("manifest.json", &manifest, true),
        ("testcase.json", b"{}", true),
    ];
    let with_first = |first: (&'static str, &'static [u8], bool)| {
        let mut entries = vec![first];
        entries.extend(rest);
        read(&zip(&entries))
    };
    assert!(with_first(("mimetype", TESTCASE_MEDIA_TYPE, false)).is_ok());
    for result in [
        with_first(("mimetype", TESTCASE_MEDIA_TYPE, true)),
        with_first(("mimetype", b"application/zip", false)),
        with_first(("mimetype", b"application/vnd.alyvix.testcase+zip\n", false)),
        with_first(("layout.json", b"{}", false)),
        read(&zip(&[
            rest[0],
            ("mimetype", TESTCASE_MEDIA_TYPE, false),
            rest[1],
        ])),
        read(&zip(&[])),
        read(b"not a ZIP file"),
        read(b""),
    ] {
        assert!(matches!(result, Err(Error::NotAnArchive(_))), "{result:?}");
    }
}

#[test]
fn an_alyvix_4_file_is_named_as_such() {
    let old = b"\xEF\xBB\xBF \r\n{\"maps\": {}, \"objects\": {}, \"script\": {}}";
    assert_eq!(detect(old), Detected::Alyvix4);
    assert!(matches!(read(old), Err(Error::Alyvix4File)));
}

#[test]
fn a_newer_format_is_named_before_the_entries_it_added() {
    let manifest = manifest(2);
    let bytes = zip(&[
        ("mimetype", TESTCASE_MEDIA_TYPE, false),
        ("manifest.json", &manifest, true),
        ("added/in_format_2.bin", b"x", true),
    ]);
    let found = read(&bytes);
    assert!(
        matches!(
            found,
            Err(Error::NewerFormat {
                found: 2,
                supported: 1
            })
        ),
        "{found:?}"
    );
}

#[test]
fn the_required_entries_must_be_there() {
    let missing = |bytes: Vec<u8>| match read(&bytes) {
        Err(Error::MissingEntry(path)) => path,
        other => panic!("{other:?}"),
    };
    assert_eq!(missing(testcase_with(&[(CODE, b"x")])), "testcase.json");
    let no_manifest = zip(&[
        ("mimetype", TESTCASE_MEDIA_TYPE, false),
        ("testcase.json", b"{}", true),
    ]);
    assert_eq!(missing(no_manifest), "manifest.json");
}

#[test]
fn a_cut_or_changed_file_gives_an_error_and_never_a_crash() {
    let bytes = valid();
    for length in 0..bytes.len() {
        assert!(read(&bytes[..length]).is_err(), "cut at {length}");
    }
    for at in 0..bytes.len() {
        for mask in [0x01, 0x80, 0xff] {
            let mut changed = bytes.clone();
            changed[at] ^= mask;
            // Some bytes mean nothing to the reader (the date, for example): the result may
            // be an archive. What matters is that the call returns.
            let _ = read(&changed);
        }
    }
}

#[test]
fn only_the_entries_of_the_kind_can_be_added() {
    let mut archive = Archive::new(Kind::Testcase);
    assert!(archive.insert("code/n1.py", Vec::new()).is_ok());
    for path in ["mimetype", "run.json", "../x.py", "testcase/testcase.json"] {
        assert!(
            matches!(
                archive.insert(path, Vec::new()),
                Err(Error::PathNotAllowed(_))
            ),
            "{path}"
        );
    }
    assert!(matches!(archive.report_manifest(), Err(Error::NotAReport)));
    // Not complete yet: it cannot be written.
    assert!(matches!(archive.to_bytes(), Err(Error::MissingEntry(_))));
}

#[test]
fn a_report_is_sealed_and_verified_with_the_test_case_inside_it() {
    let mut report = Archive::new(Kind::Report);
    for (path, data) in [
        ("run.json", b"{}".as_slice()),
        ("spans.jsonl", b""),
        ("testcase/manifest.json", &manifest(1)),
        ("testcase/testcase.json", b"{\"format\": 1}"),
        ("testcase/code/n1.py", b"total = 1\n"),
    ] {
        report.insert(path, data.to_vec()).unwrap();
    }
    report
        .set_report_manifest(&ReportManifest {
            format: 1,
            run_id: Uuid::try_parse("019ae5c9-11d0-7a44-8c3e-5b6c7d8e9f10").unwrap(),
            testcase_id: Uuid::nil(),
            logic_sha256: Sha256Digest([0; 32]),
            content_sha256: Sha256Digest([0; 32]),
        })
        .unwrap();
    assert!(matches!(
        report.verify(),
        Err(Error::HashMismatch {
            name: "logic_sha256",
            ..
        })
    ));

    report.seal().unwrap();
    report.verify().unwrap();
    let manifest = report.report_manifest().unwrap();
    assert_eq!(manifest.testcase_id.to_string(), TESTCASE_ID);
    assert_eq!(manifest.logic_sha256, report.hashes().unwrap().logic);
    // The report's own files are not part of the hashes of the test case.
    let sealed = report.hashes().unwrap();
    report
        .insert("run.json", b"{\"exit\": \"failed\"}".to_vec())
        .unwrap();
    assert_eq!(report.hashes().unwrap(), sealed);

    let bytes = report.to_bytes().unwrap();
    assert_eq!(detect(&bytes[..100]), Detected::Archive(Kind::Report));
    assert_eq!(read(&bytes).unwrap(), report);

    report
        .insert("testcase/code/n1.py", b"total = 2\n".to_vec())
        .unwrap();
    assert!(matches!(report.verify(), Err(Error::HashMismatch { .. })));
    report.seal().unwrap();
    let mut other = report.report_manifest().unwrap();
    other.testcase_id = Uuid::nil();
    report.set_report_manifest(&other).unwrap();
    assert!(matches!(
        report.verify(),
        Err(Error::ManifestMismatch("testcase_id"))
    ));
}
