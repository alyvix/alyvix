// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! Which entry names an archive may hold. The list is closed: a name that is not described
//! here is refused, so a path that leaves the archive folder can never be accepted.

use crate::Kind;

pub(crate) const MIMETYPE: &str = "mimetype";
pub(crate) const MANIFEST: &str = "manifest.json";
/// Where a report keeps the copy of its test case.
pub(crate) const REPORT_TESTCASE: &str = "testcase/";

/// The entries a reader must find, apart from `mimetype`.
pub(crate) fn required(kind: Kind) -> &'static [&'static str] {
    match kind {
        Kind::Testcase => &[MANIFEST, "testcase.json"],
        Kind::Report => &[
            MANIFEST,
            "run.json",
            "spans.jsonl",
            "testcase/manifest.json",
            "testcase/testcase.json",
        ],
    }
}

pub(crate) fn is_allowed(kind: Kind, path: &str) -> bool {
    if path == MIMETYPE {
        return true;
    }
    match kind {
        Kind::Testcase => is_testcase_path(path),
        Kind::Report => {
            matches!(
                path,
                "manifest.json"
                    | "run.json"
                    | "spans.jsonl"
                    | "flow.jsonl"
                    | "values.jsonl"
                    | "log.jsonl"
                    | "screenshots/run.axs"
                    | "artifacts/video.webm"
                    | "artifacts/network.har"
                    | "artifacts/diagnostic.zip"
            ) || is_later_video(path)
                || path
                    .strip_prefix(REPORT_TESTCASE)
                    .is_some_and(is_testcase_path)
        }
    }
}

/// The video of a page that opened after the first one: `artifacts/video-<n>.webm`, with `n`
/// from 2 to 99 and no zero in front.
fn is_later_video(path: &str) -> bool {
    path.strip_prefix("artifacts/video-")
        .and_then(|rest| rest.strip_suffix(".webm"))
        .is_some_and(|number| {
            // Only digits: the parser of a number would also take a sign.
            number.len() <= 2
                && number.bytes().all(|byte| byte.is_ascii_digit())
                && !number.starts_with('0')
                && number.parse::<u8>().is_ok_and(|n| n >= 2)
        })
}

fn is_testcase_path(path: &str) -> bool {
    if matches!(
        path,
        "manifest.json"
            | "testcase.json"
            | "layout.json"
            | "requirements.txt"
            | "code/pytest.ini"
            | "assets/screenshots/index.json"
    ) {
        return true;
    }
    let in_folder = |folder: &str, extension: &str| {
        path.strip_prefix(folder).is_some_and(|name| {
            is_file_name(name) && name.len() > extension.len() && name.ends_with(extension)
        })
    };
    in_folder("code/lib/", ".py")
        || in_folder("code/", ".py")
        || in_folder("assets/screenshots/", ".axs")
        || in_folder("assets/templates/", ".png")
        || in_folder("assets/files/", "")
}

/// One path segment that is a valid file name on Windows, Linux and macOS.
fn is_file_name(name: &str) -> bool {
    const FORBIDDEN: &[char] = &['/', '\\', ':', '*', '?', '"', '<', '>', '|'];
    const DEVICES: &[&str] = &["con", "prn", "aux", "nul"];

    if name.is_empty() || name.len() > 255 {
        return false;
    }
    if name.contains(|c: char| c.is_control() || FORBIDDEN.contains(&c)) {
        return false;
    }
    // Windows drops a dot or a space at the end, so two names would become one file. This also
    // refuses "." and "..".
    if name.starts_with(' ') || name.ends_with([' ', '.']) {
        return false;
    }
    let stem = name.split('.').next().unwrap_or(name).to_ascii_lowercase();
    let numbered_device = |prefix: &str| {
        stem.strip_prefix(prefix)
            .is_some_and(|rest| rest.len() == 1 && rest.as_bytes()[0].is_ascii_digit())
    };
    !(DEVICES.contains(&stem.as_str()) || numbered_device("com") || numbered_device("lpt"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_entries_of_the_format_are_allowed() {
        for path in [
            "mimetype",
            "manifest.json",
            "testcase.json",
            "layout.json",
            "requirements.txt",
            "code/n7.py",
            "code/lib/helpers.py",
            "code/pytest.ini",
            "assets/screenshots/index.json",
            "assets/screenshots/definition.axs",
            "assets/templates/logo.png",
            "assets/files/invoice 2026 (copy).pdf",
            "assets/files/più dati.csv",
        ] {
            assert!(is_allowed(Kind::Testcase, path), "{path}");
            if path != MIMETYPE {
                assert!(
                    is_allowed(Kind::Report, &format!("testcase/{path}")),
                    "{path}"
                );
            }
        }
        for path in [
            "run.json",
            "spans.jsonl",
            "flow.jsonl",
            "screenshots/run.axs",
            "artifacts/video.webm",
            "artifacts/video-2.webm",
            "artifacts/video-99.webm",
        ] {
            assert!(is_allowed(Kind::Report, path), "{path}");
            assert!(!is_allowed(Kind::Testcase, path), "{path}");
        }
    }

    #[test]
    fn every_other_name_is_refused() {
        for path in [
            "",
            "/testcase.json",
            "../testcase.json",
            "code/../manifest.json",
            "code/../../etc/passwd.py",
            "code/./n1.py",
            "code//n1.py",
            "code/",
            "code/.py",
            "code/n1.txt",
            "code/lib/pkg/module.py",
            "code/lib/pytest.ini",
            "code/pyproject.toml",
            "code/setup.cfg",
            "code\\n1.py",
            "C:/testcase.json",
            "assets/files/a:b",
            "assets/files/name.",
            "assets/files/name ",
            "assets/files/..",
            "assets/files/nul",
            "assets/files/NUL.txt",
            "assets/files/com1.log",
            "assets/files/line\nbreak",
            "assets/templates/picture.jpg",
            "assets/other/file",
            "testcase/mimetype",
            "TESTCASE.JSON",
            "unknown.json",
        ] {
            assert!(!is_allowed(Kind::Testcase, path), "{path:?}");
        }
        assert!(!is_allowed(Kind::Report, "testcase/run.json"));
        assert!(!is_allowed(Kind::Report, "testcase/testcase/testcase.json"));
        assert!(!is_allowed(Kind::Report, "artifacts/other.bin"));
        for path in [
            "artifacts/video-1.webm",
            "artifacts/video-02.webm",
            "artifacts/video-100.webm",
            "artifacts/video-+2.webm",
            "artifacts/video-.webm",
            "artifacts/video-2.mp4",
            "artifacts/video-2/../x.webm",
        ] {
            assert!(!is_allowed(Kind::Report, path), "{path}");
        }
    }
}
